"""Live API + dashboard (deployed on Render).

The heavy browser pipeline runs on GitHub Actions. POST /api/run asks GitHub to start it
(repository_dispatch), so the on-demand trigger and the schedule use exactly the same code path.
Without GitHub settings (local dev) the run happens in-process instead.
"""

from __future__ import annotations

import asyncio
import hmac
import logging
import time
from pathlib import Path

import httpx
from fastapi import BackgroundTasks, FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import db, ui
from app.config import settings
from app.sheets import open_sheet
from app.util import normalize_domain

log = logging.getLogger("api")

app = FastAPI(title="Data-partner agent", version="1.0")
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")


def _check_key(key: str | None) -> None:
    if not settings.api_key:
        raise HTTPException(503, "API_KEY is not configured on the server")
    if not key or not hmac.compare_digest(key, settings.api_key):
        raise HTTPException(401, "missing or wrong X-API-Key")


@app.get("/health")
def health() -> dict:
    """Render calls this all the time, so it leaves the database alone and lets it sleep."""
    return {"ok": True}


@app.get("/health/db")
def health_db() -> dict:
    with db.connect() as conn:
        conn.execute(db.select(1))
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
    """Called by the Apps Script trigger when someone edits the Sheet. Never debounced: GitHub keeps one run
    going and one waiting, so extra calls collapse by themselves and no edit is lost."""
    _check_key(x_api_key)
    return await _trigger("sheet_edit", background)


# ---------- try it: anyone can add a company from the live page ----------


class Submission(BaseModel):
    company: str = Field(min_length=2, max_length=80)
    website: str = Field(default="", max_length=200)


@app.post("/api/submit", status_code=202)
async def submit(body: Submission, background: BackgroundTasks) -> dict:
    """Public, so it is limited: it can only add one row to the Sheet, N times an hour in total."""
    company, website = " ".join(body.company.split()), body.website.strip()
    if len(company) < 2 or not any(ch.isalnum() for ch in company):
        raise HTTPException(422, "Enter a company name.")
    if website and not normalize_domain(website):
        raise HTTPException(422, "That website does not look right. Leave it empty and the agent will look for it.")
    if known := db.find_judged(company, normalize_domain(website)):
        return {"key": known}  # already answered: show it instead of adding a second row
    recent = db.submissions_since(time.time() - 3600)
    for r in recent:
        if r["company"].lower() == company.lower() and r["at"] > time.time() - 600:
            return {"row_id": r["row_id"], "repeat": True}
    if len(recent) >= settings.submits_per_hour:
        raise HTTPException(429, "The free LLM quota is shared, so this page takes a limited number per hour. Try later, or add a row to the Sheet.")
    try:
        row_id = await asyncio.to_thread(lambda: open_sheet().append(company, website))
    except Exception as e:
        log.exception("could not write to the sheet")
        raise HTTPException(503, "Could not reach the Google Sheet. Please try again in a minute.") from e
    db.add_submission(row_id, company)
    db.emit(None, row_id, company, "queued")
    try:
        await _trigger("live_page", background)
    except (HTTPException, httpx.HTTPError):  # the row is safe in the Sheet; the scheduled run will take it
        log.exception("dispatch failed")
        db.emit(None, row_id, company, "queued", "waiting for the next scheduled run")
    return {"row_id": row_id}


@app.get("/api/track/{row_id}")
def api_track(row_id: str) -> dict:
    ev = db.row_events(row_id)
    if not ev:
        raise HTTPException(404, "unknown row")
    last = max((x["run_id"] or 0 for x in ev), default=0)  # a retry starts its steps again
    ev = [x for x in ev if x["stage"] == "queued" or x["run_id"] == last]
    return {"events": [{k: x[k] for k in ("stage", "ok", "detail")} for x in ev], "key": db.key_for_row(row_id)}


@app.get("/api/live")
def api_live() -> dict:
    runs = db.list_runs(1)
    return {"running": bool(runs and runs[0]["status"] == "running"),
            "events": [{k: x[k] for k in ("company", "stage", "ok", "detail")} for x in db.recent_events()]}


# ---------- pages ----------


@app.get("/", response_class=HTMLResponse)
def home() -> str:
    return ui.dashboard(db.latest_verdicts(), db.list_runs(6))


@app.get("/track/{row_id}", response_class=HTMLResponse)
def track_page(row_id: str) -> str:
    ev = db.row_events(row_id)
    if not ev:
        raise HTTPException(404, "unknown row")
    return ui.track(row_id, ev[0]["company"])


@app.get("/company/{key}", response_class=HTMLResponse)
def company_page(key: str) -> str:
    d = db.company_detail(key)
    if not d:
        raise HTTPException(404, "unknown company")
    return ui.company(d)


@app.get("/brief", response_class=HTMLResponse)
def brief_page() -> str:
    return ui.brief(db.latest_verdicts())
