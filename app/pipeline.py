"""The pipeline: Sheet → signals → database → LLM verdict → Sheet.

Run it with:  python -m app.pipeline --trigger manual
"""

from __future__ import annotations

import argparse
import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from app import db
from app.changes import detect_changes
from app.config import settings
from app.judge import LLMError, judge
from app.sheets import PICKUP_STATUSES, SheetLike, SheetRow, new_row_id, open_sheet
from app.signals import SIGNAL_IDS, web
from app.signals import browser as bsig
from app.signals.base import SignalResult, guarded, http_client
from app.util import clip, company_key, normalize_domain, normalize_url

log = logging.getLogger("pipeline")

# A collector takes (name, website) and returns (resolved_website, [SignalResult]).
Collector = Callable[[str, str | None], Awaitable[tuple[str | None, list[SignalResult]]]]


async def _homepage_http(client: httpx.AsyncClient, url: str) -> SignalResult:
    """Fallback used only when the browser is switched off (USE_BROWSER=0)."""
    r = await client.get(url)
    r.raise_for_status()
    import re

    title = re.search(r"<title[^>]*>(.*?)</title>", r.text, re.S | re.I)
    desc = re.search(r'<meta[^>]+name="description"[^>]+content="([^"]*)"', r.text, re.I)
    text = re.sub(r"<[^>]+>", " ", r.text)
    return SignalResult("homepage", "http", True, str(r.url), data={
        "title": clip(title.group(1) if title else "", 160), "description": clip(desc.group(1) if desc else "", 400),
        "text_excerpt": clip(text, 1500), "vertical_hints": bsig.vertical_hints(text), "links": {},
        "note": "plain HTTP fallback; JavaScript not executed"})


def make_collector(browser: bsig.Browser | None, client: httpx.AsyncClient) -> Collector:
    t = settings.page_timeout_ms / 1000 + 15

    async def collect(name: str, website: str | None) -> tuple[str | None, list[SignalResult]]:
        knowledge = await guarded("knowledge", "http", lambda: web.knowledge(client, name, website), 30)
        if not website:
            website = normalize_url((knowledge.data or {}).get("official_website")) if knowledge.ok else None
        if not website:
            website = await web.resolve_website(client, name)
        domain = normalize_domain(website)

        tasks: list[Awaitable[SignalResult]] = [
            guarded("news", "http", lambda: web.news(client, name), 25),
            guarded("hn", "http", lambda: web.hacker_news(client, name, domain), 20),
        ]
        if website and browser:
            tasks.insert(0, guarded("homepage", "browser", lambda: bsig.homepage(browser, website), t))
        elif website:
            tasks.insert(0, guarded("homepage", "http", lambda: _homepage_http(client, website), 25))
        results = list(await asyncio.gather(*tasks))
        if not website:
            results.insert(0, SignalResult("homepage", "browser", False, None, error="website not found"))

        home = next(r for r in results if r.source == "homepage")
        links = (home.data or {}).get("links", {}) if home.ok else {}
        follow: list[Awaitable[SignalResult]] = [
            guarded("github", "http", lambda: web.github(client, links.get("github"), settings.github_token), 20)
        ]
        if website and browser:
            follow.append(guarded("careers", "browser",
                                  lambda: bsig.careers(browser, client, website, links.get("careers")), t + 10))
        else:
            follow.append(asyncio.sleep(0, SignalResult("careers", "browser", False, None,
                                                        error="skipped: needs the browser and a website")))
        results += list(await asyncio.gather(*follow))
        return website, [knowledge] + results

    return collect


@dataclass
class RunStats:
    processed: int = 0
    succeeded: int = 0
    failed: int = 0
    llm_calls: int = 0
    llm_tokens: int = 0
    notes: list[str] = field(default_factory=list)


def _fmt_claims(claims: list, urls: dict[str, str]) -> str:
    lines = []
    for c in claims:
        u = urls.get(c.signal)
        lines.append(f"• {c.claim} [{c.signal}]" + (f" {u}" if u else ""))
    return "\n".join(lines)


def _needs_run(row: SheetRow, now: datetime) -> bool:
    if not row.company:
        return False
    if row.status in PICKUP_STATUSES:
        return True
    try:
        last = datetime.fromisoformat(row.values.get("last_run", "").replace("Z", "+00:00"))
        return now - last > timedelta(days=settings.recheck_days)
    except ValueError:
        return False


async def process_row(row: SheetRow, run_id: int, collect: Collector, client: httpx.AsyncClient,
                      stats: RunStats, prompt_version: str | None = None) -> dict[str, str]:
    now_iso = datetime.now(UTC).replace(microsecond=0).isoformat()
    base = {"last_run": now_iso, "row_id": row.row_id}
    try:
        website, results = await collect(row.company, normalize_url(row.website))
        key = company_key(row.company, website)
        rows = [r.to_row() for r in results]
        with db.connect() as conn:
            cid = db.upsert_company(conn, key, row.company, website, row.row_id)
            prev = db.previous_signals(conn, cid, run_id)
            db.save_signals(conn, cid, run_id, rows)
            prev_v = conn.execute(
                db.select(db.verdicts.c.fit).where(db.verdicts.c.company_id == cid, db.verdicts.c.run_id < run_id)
                .order_by(db.verdicts.c.id.desc()).limit(1)
            ).scalar()

        try:
            jr = await judge(client, row.company, website, rows, prompt_version)
        except LLMError as e:
            stats.failed += 1
            stats.notes.append(f"{row.company}: LLM unavailable ({str(e)[:120]})")
            return {**base, "status": "pending_llm", "why": "Signals saved; the LLM was rate-limited. Next run finishes it."}

        stats.llm_calls += jr.calls
        stats.llm_tokens += jr.tokens
        v = jr.verdict
        now_by_src = {r["source"]: r for r in rows}
        changes = detect_changes(prev, now_by_src, prev_v, v.fit)
        with db.connect() as conn:
            db.save_verdict(conn, cid, run_id, {
                "fit": v.fit, "confidence": v.confidence, "llm_confidence": jr.llm_confidence, "confidence_cap": jr.cap,
                "summary": v.summary, "data_assets": v.likely_data_assets,
                "evidence": [c.model_dump() for c in v.evidence],
                "counter_evidence": [c.model_dump() for c in v.counter_evidence],
                "risks": v.risks, "follow_up_question": v.follow_up_question, "contact_role": v.contact_role,
                "scores": v.scores,
                "changes": changes, "model": jr.model, "prompt_version": prompt_version or settings.prompt_version,
            })
        urls = {SIGNAL_IDS[r["source"]]: r["url"] for r in rows if r["ok"] and r.get("url")}
        ok_n = sum(r["ok"] for r in rows)
        stats.succeeded += 1
        return {
            **base,
            "website": website or row.website,
            "status": "done" if website else "done (website not found)",
            "fit": v.fit,
            "confidence": f"{v.confidence:.2f}  ({ok_n}/{len(rows)} signals)",
            "scores": " · ".join(f"{k.replace('_', ' ')} {n}/5" for k, n in v.scores.items()),
            "likely_data_assets": "\n".join(f"• {a}" for a in v.likely_data_assets),
            "why": v.summary,
            "evidence": _fmt_claims(v.evidence, urls)
            + ("\n\nAgainst:\n" + _fmt_claims(v.counter_evidence, urls) if v.counter_evidence else ""),
            "follow_up_question": v.follow_up_question,
            "contact_role": v.contact_role,
            "what_changed": "; ".join(changes),
        }
    except Exception as e:  # noqa: BLE001 - isolate the failure to this row
        log.exception("row %s failed", row.row_number)
        stats.failed += 1
        stats.notes.append(f"{row.company}: {type(e).__name__}: {str(e)[:160]}")
        return {**base, "status": f"error: {type(e).__name__}: {str(e)[:120]}"}


async def run_pipeline(trigger: str = "manual", sheet: SheetLike | None = None, collect: Collector | None = None,
                       max_companies: int | None = None, prompt_version: str | None = None) -> dict[str, Any]:
    with db.run_lock() as got:
        if not got:
            rid = db.start_run(trigger)
            db.finish_run(rid, "skipped", notes=["another run was in progress"])
            return {"run_id": rid, "status": "skipped"}
        rid = db.start_run(trigger)
        stats = RunStats()
        try:
            sheet = sheet or open_sheet()
            rows = sheet.read_rows()
            now = datetime.now(UTC)

            first: dict[int, dict[str, str]] = {}
            for r in rows:
                if r.company and not r.row_id:
                    r.values["row_id"] = new_row_id()
                    first.setdefault(r.row_number, {})["row_id"] = r.row_id

            seen: dict[str, int] = {}
            todo: list[SheetRow] = []
            for r in rows:
                if not _needs_run(r, now):
                    if r.company:
                        seen.setdefault(company_key(r.company, normalize_url(r.website)), r.row_number)
                    continue
                k = company_key(r.company, normalize_url(r.website))
                if k in seen and seen[k] != r.row_number:
                    first.setdefault(r.row_number, {})["status"] = f"duplicate of row {seen[k]}"
                    continue
                seen[k] = r.row_number
                todo.append(r)
            todo = todo[: max_companies or settings.max_companies_per_run]
            for r in todo:
                first.setdefault(r.row_number, {})["status"] = "running"
            sheet.write_rows(first)

            async with AsyncExitStack() as stack:
                client = await stack.enter_async_context(http_client())
                if collect is None:
                    browser = await stack.enter_async_context(bsig.Browser()) if settings.use_browser else None
                    collect = make_collector(browser, client)
                sem = asyncio.Semaphore(settings.concurrency)

                async def one(r: SheetRow) -> tuple[int, dict[str, str]]:
                    async with sem:
                        return r.row_number, await process_row(r, rid, collect, client, stats, prompt_version)

                results = dict(await asyncio.gather(*(one(r) for r in todo)))
            stats.processed = len(todo)
            sheet.write_rows(results)
            db.finish_run(rid, "done", processed=stats.processed, succeeded=stats.succeeded, failed=stats.failed,
                          llm_calls=stats.llm_calls, llm_tokens=stats.llm_tokens, notes=stats.notes)
            return {"run_id": rid, "status": "done", **stats.__dict__, "rows": results}
        except Exception as e:
            log.exception("run failed")
            db.finish_run(rid, "failed", processed=stats.processed, succeeded=stats.succeeded, failed=stats.failed,
                          notes=stats.notes + [f"run error: {type(e).__name__}: {str(e)[:200]}"])
            raise


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("--trigger", default="manual")
    ap.add_argument("--max", type=int, default=None)
    a = ap.parse_args()
    out = asyncio.run(run_pipeline(a.trigger, max_companies=a.max))
    log.info("run %s %s: processed=%s ok=%s failed=%s llm_calls=%s", out["run_id"], out["status"],
             out.get("processed"), out.get("succeeded"), out.get("failed"), out.get("llm_calls"))


if __name__ == "__main__":
    main()
