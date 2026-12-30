"""Live API + dashboard (deployed on Render).

The heavy browser pipeline runs on GitHub Actions. POST /api/run asks GitHub to start it
(repository_dispatch), so the on-demand trigger and the schedule use exactly the same code path.
Without GitHub settings (local dev) the run happens in-process instead.
"""

from __future__ import annotations

import asyncio
import hmac
import html
import json
from datetime import UTC, datetime, timedelta

import httpx
from fastapi import BackgroundTasks, FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse

from app import db
from app.config import settings

app = FastAPI(title="LH2 company-intelligence agent", version="1.0")


def _check_key(key: str | None) -> None:
    if not settings.api_key:
        raise HTTPException(503, "API_KEY is not configured on the server")
    if not key or not hmac.compare_digest(key, settings.api_key):
        raise HTTPException(401, "missing or wrong X-API-Key")


@app.get("/health")
def health() -> dict:
    with db.connect() as conn:
        conn.execute(db.text("SELECT 1"))
    return {"ok": True, "db": db.get_engine().dialect.name}


@app.get("/api/companies")
def api_companies() -> list[dict]:
    return db.latest_verdicts()


@app.get("/api/companies/{key}")
def api_company(key: str) -> dict:
    d = db.company_detail(key)
    if not d:
        raise HTTPException(404, "unknown company key (use the domain, e.g. razorpay.com)")
    return d


@app.get("/api/runs")
def api_runs() -> list[dict]:
    return db.list_runs()


@app.get("/api/runs/{run_id}")
def api_run(run_id: int) -> dict:
    d = db.run_detail(run_id)
    if not d:
        raise HTTPException(404, "unknown run")
    return d


async def _dispatch(trigger: str) -> dict:
    url = f"https://api.github.com/repos/{settings.github_repo}/dispatches"
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.post(url, headers={"Authorization": f"Bearer {settings.github_dispatch_token}",
                                       "Accept": "application/vnd.github+json"},
                         json={"event_type": "run-pipeline", "client_payload": {"trigger": trigger}})
    if r.status_code not in (200, 204):
        raise HTTPException(502, f"GitHub refused the dispatch: {r.status_code} {r.text[:200]}")
    return {"mode": "github_actions", "watch": f"https://github.com/{settings.github_repo}/actions"}


def _inline(trigger: str) -> None:
    from app.pipeline import run_pipeline

    asyncio.run(run_pipeline(trigger))


async def _trigger(trigger: str, background: BackgroundTasks) -> dict:
    if settings.github_repo and settings.github_dispatch_token:
        return {"accepted": True, **await _dispatch(trigger)}
    background.add_task(_inline, trigger)
    return {"accepted": True, "mode": "in_process"}


@app.post("/api/run", status_code=202)
async def api_run_now(background: BackgroundTasks, x_api_key: str | None = Header(default=None)) -> dict:
    _check_key(x_api_key)
    return await _trigger("api", background)


@app.post("/api/hooks/sheet", status_code=202)
async def sheet_hook(background: BackgroundTasks, x_api_key: str | None = Header(default=None)) -> dict:
    """Called by the Apps Script trigger when someone edits the Sheet. Debounced to 1 run / 90 s."""
    _check_key(x_api_key)
    last = db.last_run_started_at()
    if last is not None:
        if last.tzinfo is None:
            last = last.replace(tzinfo=UTC)
        if datetime.now(UTC) - last < timedelta(seconds=90):
            return {"accepted": False, "reason": "a run started less than 90 s ago; it will pick this row up"}
    return await _trigger("sheet_edit", background)


# ---------- dashboard ----------

CSS = """
body{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;margin:0;background:#f7f7f5;color:#1d1d1b}
header{padding:20px 28px;background:#111;color:#fff}header h1{margin:0;font-size:20px}
header p{margin:6px 0 0;color:#bbb;font-size:13px}main{padding:20px 28px;max-width:1200px}
table{border-collapse:collapse;width:100%;background:#fff;font-size:13px;margin-bottom:28px}
th,td{padding:8px 10px;border-bottom:1px solid #eee;text-align:left;vertical-align:top}
th{background:#fafafa;font-weight:600}a{color:#0b57d0;text-decoration:none}
.pill{display:inline-block;padding:2px 8px;border-radius:10px;font-size:12px;font-weight:600}
.strong{background:#d7f5dd;color:#0b6b23}.moderate{background:#fff1c9;color:#7a5600}
.weak{background:#fde0e0;color:#8f1d1d}.unknown{background:#e8e8e8;color:#444}
.ok{color:#0b6b23}.bad{color:#b3261e}h2{font-size:16px;margin:8px 0 10px}code{font-size:12px}
"""


def _e(x) -> str:
    return html.escape("" if x is None else str(x))


@app.get("/", response_class=HTMLResponse)
def dashboard() -> str:
    comps = db.latest_verdicts()
    runs = db.list_runs(10)
    rows = "".join(
        f"<tr><td><a href='/company/{_e(c['key'])}'>{_e(c['name'])}</a><br><small>{_e(c['website'] or c['key'])}</small></td>"
        f"<td><span class='pill {_e(c['fit'])}'>{_e(c['fit'])}</span></td><td>{c['confidence']:.2f}</td>"
        f"<td>{_e(c['summary'])}</td><td>{'<br>'.join(_e(a) for a in (c['data_assets'] or [])[:3])}</td>"
        f"<td>{_e(c['follow_up_question'])}</td></tr>"
        for c in comps
    ) or "<tr><td colspan=6>No verdicts yet. Add a company to the Sheet.</td></tr>"
    run_rows = "".join(
        f"<tr><td><a href='/api/runs/{r['id']}'>#{r['id']}</a></td><td>{_e(r['trigger'])}</td><td>{_e(r['status'])}</td>"
        f"<td>{_e(str(r['started_at'])[:19])}</td><td>{r['processed'] or 0} / {r['succeeded'] or 0} / {r['failed'] or 0}</td>"
        f"<td>{r['llm_calls'] or 0} calls, {r['llm_tokens'] or 0} tokens</td>"
        f"<td><small>{_e('; '.join(r['notes'] or [])[:200])}</small></td></tr>"
        for r in runs
    )
    return f"""<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width'>
<title>LH2 data-partner intelligence</title><style>{CSS}</style></head><body>
<header><h1>LH2 data-partner intelligence</h1>
<p>Companies in, a grounded data-partnership verdict out. Every claim cites a signal (S1–S6).
API: <a style='color:#9cf' href='/api/companies'>/api/companies</a> ·
<a style='color:#9cf' href='/api/runs'>/api/runs</a> · <a style='color:#9cf' href='/docs'>/docs</a></p></header>
<main><h2>Latest verdicts (sorted by confidence)</h2>
<table><tr><th>Company</th><th>Fit</th><th>Conf.</th><th>Why</th><th>Likely data assets</th><th>Ask on the call</th></tr>{rows}</table>
<h2>Recent runs</h2><table><tr><th>Run</th><th>Trigger</th><th>Status</th><th>Started (UTC)</th>
<th>Processed / ok / failed</th><th>LLM usage</th><th>Notes</th></tr>{run_rows}</table></main></body></html>"""


@app.get("/company/{key}", response_class=HTMLResponse)
def company_page(key: str) -> str:
    d = db.company_detail(key)
    if not d:
        raise HTTPException(404, "unknown company")
    c, v = d["company"], d["verdict"] or {}
    sig_rows = "".join(
        f"<tr><td>{_e(s['source'])}</td><td>{_e(s['method'])}</td>"
        f"<td class='{'ok' if s['ok'] else 'bad'}'>{'ok' if s['ok'] else 'failed'}</td><td>{s['duration_ms']} ms</td>"
        f"<td>{('<a href=' + _e(s['url']) + '>source</a>') if s['url'] else ''}</td>"
        f"<td><small>{_e(s['error'] or json.dumps(s['data'], default=str)[:300])}</small></td></tr>"
        for s in d["signals"]
    )
    ev = "".join(f"<li>{_e(x['claim'])} <code>{_e(x['signal'])}</code></li>" for x in v.get("evidence") or [])
    ce = "".join(f"<li>{_e(x['claim'])} <code>{_e(x['signal'])}</code></li>" for x in v.get("counter_evidence") or [])
    hist = " → ".join(f"{_e(h['fit'])} ({h['confidence']:.2f})" for h in reversed(d["history"]))
    return f"""<!doctype html><html><head><meta charset='utf-8'><title>{_e(c['name'])}</title><style>{CSS}</style></head>
<body><header><h1>{_e(c['name'])} <span class='pill {_e(v.get('fit'))}'>{_e(v.get('fit'))}</span></h1>
<p>{_e(c['website'])} · confidence {v.get('confidence', 0):.2f} (LLM said {v.get('llm_confidence') or 0:.2f},
evidence cap {v.get('confidence_cap') or 0:.2f}) · {_e(v.get('model'))} · prompt {_e(v.get('prompt_version'))}</p></header>
<main><p><b>Why:</b> {_e(v.get('summary'))}</p>
<p><b>Factor scores:</b> {' · '.join(f"{_e(k.replace('_', ' '))} {n}/5" for k, n in (v.get('scores') or {}).items())}</p>
<p><b>Likely data assets:</b> {'; '.join(_e(a) for a in v.get('data_assets') or [])}</p>
<h2>Evidence</h2><ul>{ev}</ul><h2>Against</h2><ul>{ce}</ul>
<p><b>Risks:</b> {'; '.join(_e(r) for r in v.get('risks') or [])}</p>
<p><b>Ask first:</b> {_e(v.get('follow_up_question'))} <b>Contact:</b> {_e(v.get('contact_role'))}</p>
<p><b>What changed:</b> {_e('; '.join(v.get('changes') or []))}</p><p><b>History:</b> {hist}</p>
<h2>Signals in this verdict</h2><table><tr><th>Source</th><th>Method</th><th>Status</th><th>Time</th><th>Link</th><th>Data / error</th></tr>
{sig_rows}</table><p><a href='/'>← all companies</a></p></main></body></html>"""
