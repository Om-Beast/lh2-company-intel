"""Live API + dashboard (deployed on Render).

The heavy browser pipeline runs on GitHub Actions. POST /api/run asks GitHub to start it
(repository_dispatch), so the on-demand trigger and the schedule use exactly the same code path.
Without GitHub settings (local dev) the run happens in-process instead.
"""

from __future__ import annotations

import asyncio
import hmac
from datetime import UTC, datetime, timedelta

import httpx
from fastapi import BackgroundTasks, FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse

from app import db, ui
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


@app.get("/", response_class=HTMLResponse)
def dashboard_page() -> str:
    return ui.dashboard(db.latest_verdicts(), db.list_runs(8), db.signal_health())


@app.get("/company/{key}", response_class=HTMLResponse)
def company_page(key: str) -> str:
    d = db.company_detail(key)
    if not d:
        raise HTTPException(404, "unknown company")
    return ui.company(d)


@app.get("/brief", response_class=HTMLResponse)
def brief_page() -> str:
    return ui.brief(db.latest_verdicts(), db.list_runs(8), db.signal_health())
