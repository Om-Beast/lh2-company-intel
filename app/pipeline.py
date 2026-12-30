"""The pipeline: Sheet → signals → database → LLM verdict → Sheet.

Run it with:  python -m app.pipeline --trigger manual
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any

import httpx

from app import db
from app.changes import detect_changes
from app.config import settings
from app.judge import LLMError, Pool, judge
from app.sheets import SheetLike, SheetRow, new_row_id, open_sheet, write_by_id
from app.signals import SIGNAL_IDS, web
from app.signals import browser as bsig
from app.signals.base import SignalResult, guarded, http_client, is_informative, on_signal
from app.util import clip, company_key, input_hash, normalize_domain, normalize_url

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
            guarded("hn", "http", lambda: web.hacker_news(client, name, domain), 20),
        ]
        if website and browser:
            tasks.insert(0, guarded("homepage", "browser", lambda: bsig.homepage(browser, client, website), t))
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
            follow.append(guarded("policy", "browser", lambda: bsig.policy(browser, client, website, links), 2 * t))
        else:
            follow.append(asyncio.sleep(0, SignalResult("policy", "browser", False, None, error="skipped: needs the browser and a website")))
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
    return "\n".join(f"• {c.claim} [{c.signal}] “{clip(c.quote, 120)}” {urls.get(c.signal, '')}".rstrip() for c in claims)


def needs_run(row: SheetRow, now: datetime) -> bool:
    if not row.company:
        return False
    if not row.status.startswith("done"):  # new, queued, error, pending_llm, duplicate, or left "running" by a crash
        return True
    if row.values.get("input_hash") != input_hash(row.company, row.website):
        return True  # someone changed the company or website after it was judged
    try:
        return now - datetime.fromisoformat(row.values.get("last_run", "")) > timedelta(days=settings.recheck_days)
    except (ValueError, TypeError):
        return True


async def process_row(row: SheetRow, run_id: int, collect: Collector, client: httpx.AsyncClient, stats: RunStats,
                      pool: Pool, prompt_version: str | None = None) -> dict[str, str]:
    """One company, start to finish. Never raises: a failure becomes this row's status."""
    base = {"last_run": datetime.now(UTC).replace(microsecond=0).isoformat()}
    say = partial(db.emit, run_id, row.row_id, row.company)

    def signal_landed(r: SignalResult) -> None:
        found = is_informative(r.to_row())
        detail = f"{r.duration_ms / 1000:.1f}s" if found else ("nothing found" if r.ok else clip(r.error, 120))
        say(r.source, detail, ok=found)

    try:
        say("started")
        on_signal.set(signal_landed)
        website, results = await collect(row.company, normalize_url(row.website))
        key, rows = company_key(row.company, website), [r.to_row() for r in results]
        with db.connect() as conn:
            cid = db.upsert_company(conn, key, row.company, website, row.row_id)
            prev, prev_fit = db.previous_signals(conn, cid, run_id), db.previous_fit(conn, cid, run_id)
            db.save_signals(conn, cid, run_id, rows)
        say("stored", f"{len(rows)} signals saved")
        try:
            say("judging")
            jr = await judge(client, row.company, website, rows, prompt_version, pool)
        except LLMError as e:
            stats.failed += 1
            stats.notes.append(f"{row.company}: no LLM available ({clip(str(e), 140)})")
            say("waiting", "every free model is over its limit; the next run retries", ok=False)
            return {**base, "status": "pending_llm", "why": "Signals are saved. The LLM limits were hit, so the next run retries."}

        stats.llm_calls += jr.calls
        stats.llm_tokens += jr.tokens
        v = jr.verdict
        changes = detect_changes(prev, {r["source"]: r for r in rows}, prev_fit, v.fit)
        with db.connect() as conn:
            db.save_verdict(conn, cid, run_id, {
                "fit": v.fit, "confidence": v.confidence, "llm_confidence": jr.llm_confidence, "confidence_cap": jr.cap,
                "cap_reason": jr.cap_reason, "summary": v.summary, "data_type": v.data_type, "data_assets": v.likely_data_assets,
                "evidence": [c.model_dump() for c in v.evidence], "counter_evidence": [c.model_dump() for c in v.counter_evidence],
                "rejected": jr.rejected, "gaps": v.gaps, "risks": v.risks, "follow_up_question": v.follow_up_question,
                "contact_role": v.contact_role[:120], "scores": v.scores, "changes": changes, "model": jr.model,
                "prompt_version": prompt_version or settings.prompt_version})
        kept = len(v.evidence) + len(v.counter_evidence)
        say("checked", f"{kept} claims kept, {len(jr.rejected)} rejected")
        stats.succeeded += 1
        urls = {SIGNAL_IDS[r["source"]]: r["url"] for r in rows if r["ok"] and r.get("url")}
        cell = row.website or website or ""
        against = f"\n\nAgainst:\n{_fmt_claims(v.counter_evidence, urls)}" if v.counter_evidence else ""
        return {
            **base, "website": cell, "input_hash": input_hash(row.company, cell),
            "status": "done" if website else "done (no website found)", "fit": v.fit, "confidence": f"{v.confidence:.2f}",
            "why": v.summary, "data_type": v.data_type, "likely_data_assets": "\n".join(f"• {a}" for a in v.likely_data_assets),
            "follow_up_question": v.follow_up_question, "contact_role": v.contact_role,
            "evidence": _fmt_claims(v.evidence, urls) + against, "gaps": "\n".join(f"• {g}" for g in v.gaps),
            "scores": " · ".join(f"{k} {n}/5" for k, n in v.scores.items()), "what_changed": "; ".join(changes)}
    except Exception as e:  # noqa: BLE001 - one company must never stop the others
        log.exception("%s failed", row.company)
        stats.failed += 1
        stats.notes.append(f"{row.company}: {type(e).__name__}: {clip(str(e), 160)}")
        say("error", f"{type(e).__name__}: {clip(str(e), 160)}", ok=False)
        return {**base, "status": f"error: {type(e).__name__}: {clip(str(e), 120)}"}


def plan(sheet: SheetLike, finished: set[tuple[str, str]], limit: int, run_id: int | None = None) -> list[SheetRow]:
    """Read the Sheet fresh, give new rows an id, mark duplicates, claim the rows that need work.

    Everything goes back in one write right after the read, before anyone can move the rows."""
    rows, now = [r for r in sheet.read_rows() if r.company], datetime.now(UTC)
    updates: dict[int, dict[str, str]] = {}
    ids: set[str] = set()
    for r in rows:
        if not r.row_id or r.row_id in ids:  # new row, or a copy-pasted one that carried its id along
            r.values.update(row_id=new_row_id(), input_hash="")
            updates[r.row_number] = {"row_id": r.row_id, "input_hash": ""}
        ids.add(r.row_id)

    def key(r: SheetRow) -> str:
        return company_key(r.company, normalize_url(r.website))

    todo_rows = [r for r in rows if needs_run(r, now)]
    owner = {key(r): r.row_number for r in reversed(rows) if r not in todo_rows}
    todo = []
    for r in todo_rows:
        first = owner.setdefault(key(r), r.row_number)
        if first != r.row_number:
            if r.status != (label := f"duplicate of row {first}"):
                updates.setdefault(r.row_number, {})["status"] = label
                db.emit(run_id, r.row_id, r.company, "duplicate", f"already in row {first}", ok=False)
        elif len(todo) < limit and (r.row_id, input_hash(r.company, r.website)) not in finished:
            todo.append(r)
            updates.setdefault(r.row_number, {})["status"] = "running"
    sheet.write_rows(updates)
    return todo


async def run_pipeline(trigger: str = "manual", sheet: SheetLike | None = None, collect: Collector | None = None,
                       max_companies: int | None = None, prompt_version: str | None = None) -> dict[str, Any]:
    owner, stats = new_row_id(), RunStats()
    rid = db.start_run(trigger)
    if not db.take_lease(owner):
        db.finish_run(rid, "skipped", notes=["another run is busy; it re-reads the Sheet before it stops"])
        return {"run_id": rid, "status": "skipped", **stats.__dict__}
    db.close_dead_runs(keep=rid)
    limit, stop_at = max_companies or settings.max_companies_per_run, time.monotonic() + settings.max_run_minutes * 60
    write_lock, finished = asyncio.Lock(), set()

    async def heartbeat() -> None:
        while True:
            await asyncio.sleep(db.LEASE_SECONDS / 3)
            db.take_lease(owner)

    beat = asyncio.create_task(heartbeat())
    try:
        sheet = sheet or await asyncio.to_thread(open_sheet)
        pool = Pool(settings.llm_chain)
        async with AsyncExitStack() as stack:
            client = await stack.enter_async_context(http_client())
            sem = asyncio.Semaphore(settings.concurrency)

            async def one(r: SheetRow) -> None:
                async with sem:
                    cols = await process_row(r, rid, collect, client, stats, pool, prompt_version)
                async with write_lock:  # write each verdict as it lands, not at the end of the run
                    written = await asyncio.to_thread(write_by_id, sheet, r, cols)
                if written and cols["status"].startswith("done"):
                    db.emit(rid, r.row_id, r.company, "done", cols["fit"])

            # Keep draining until a fresh read finds nothing new, so rows added mid-run are not left waiting.
            while stats.processed < limit and time.monotonic() < stop_at:
                batch = plan(sheet, finished, min(settings.batch_size, limit - stats.processed), rid)
                if not batch:
                    break
                if collect is None:
                    browser = await stack.enter_async_context(bsig.Browser()) if settings.use_browser else None
                    collect = make_collector(browser, client)
                finished |= {(r.row_id, input_hash(r.company, r.website)) for r in batch}
                await asyncio.gather(*(one(r) for r in batch))
                stats.processed += len(batch)
        db.finish_run(rid, "done", **stats.__dict__)
        return {"run_id": rid, "status": "done", **stats.__dict__}
    except Exception as e:
        log.exception("run failed")
        stats.notes.append(f"run error: {type(e).__name__}: {clip(str(e), 200)}")
        db.finish_run(rid, "failed", **stats.__dict__)
        raise
    finally:
        beat.cancel()
        db.drop_lease(owner)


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
