from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from typing import Any

import httpx

from app.config import settings

# Set per company by the pipeline; lets the live page show each signal the moment it lands.
on_signal: ContextVar[Callable[[SignalResult], None] | None] = ContextVar("on_signal", default=None)


def scrub(x: Any) -> Any:
    """Postgres refuses NUL bytes and broken surrogates, and real pages contain both."""
    if isinstance(x, str):
        return x.replace("\x00", "").encode("utf-8", "ignore").decode()
    if isinstance(x, dict):
        return {k: scrub(v) for k, v in x.items()}
    return [scrub(v) for v in x] if isinstance(x, list) else x


@dataclass
class SignalResult:
    source: str
    method: str  # "browser" or "http"
    ok: bool
    url: str | None = None
    data: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    duration_ms: int = 0

    def to_row(self) -> dict[str, Any]:
        return scrub(asdict(self))


async def guarded(
    source: str, method: str, fn: Callable[[], Awaitable[SignalResult]], timeout_s: float
) -> SignalResult:
    """Runs one collector with a hard timeout. Any failure becomes ok=False, never an exception."""
    t0 = time.monotonic()
    try:
        res = await asyncio.wait_for(fn(), timeout=timeout_s)
    except TimeoutError:
        res = SignalResult(source, method, ok=False, error=f"timed out after {timeout_s:.0f}s")
    except Exception as e:  # noqa: BLE001 - one bad site must not stop the run
        res = SignalResult(source, method, ok=False, error=f"{type(e).__name__}: {str(e)[:300]}")
    res.duration_ms = int((time.monotonic() - t0) * 1000)
    if (hook := on_signal.get()) is not None:
        hook(res)
    return res


def http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=settings.http_timeout_s,
        follow_redirects=True,
        headers={"User-Agent": settings.user_agent, "Accept-Language": "en-IN,en;q=0.9"},
    )


async def get_json(client: httpx.AsyncClient, url: str, **kw: Any) -> Any:
    """GET with a small retry on 429/5xx."""
    for attempt in range(3):
        r = await client.get(url, **kw)
        if r.status_code in (429, 500, 502, 503, 504) and attempt < 2:
            await asyncio.sleep(1.5 * (attempt + 1))
            continue
        r.raise_for_status()
        return r.json()
    return None


def is_informative(row: dict[str, Any]) -> bool:
    """A call that succeeded but found nothing is not evidence, so it must not raise confidence."""
    if not row["ok"]:
        return False
    d = row.get("data") or {}
    checks = {
        "homepage": lambda: bool(d.get("text_excerpt") or d.get("description")),
        "careers": lambda: bool(d.get("job_count") or d.get("says_no_openings")),
        "policy": lambda: bool(d.get("terms_says") or d.get("privacy_says")),
        "hn": lambda: bool(d.get("stories_last_2y")),
        "github": lambda: bool(d.get("public_repos")),
    }
    return checks.get(row["source"], lambda: bool(d))()
