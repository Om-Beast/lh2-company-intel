from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from typing import Any

import httpx

from app.config import settings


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
        return asdict(self)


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
