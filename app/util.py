from __future__ import annotations

import re
from urllib.parse import urlparse

_BAD_HOSTS = {"linkedin.com", "facebook.com", "twitter.com", "x.com", "instagram.com", "wikipedia.org", "crunchbase.com"}


def normalize_url(raw: str | None) -> str | None:
    """'Acme.com/about ' -> 'https://acme.com'. Returns None when it is not a usable website."""
    if not raw:
        return None
    raw = raw.strip()
    if not raw:
        return None
    if not re.match(r"^https?://", raw, re.I):
        raw = "https://" + raw
    p = urlparse(raw)
    host = (p.hostname or "").lower()
    if not host or "." not in host or " " in host:
        return None
    port = f":{p.port}" if p.port and p.port not in (80, 443) else ""
    return f"{p.scheme.lower()}://{host}{port}"


def normalize_domain(raw: str | None) -> str | None:
    """'https://www.Acme.com/careers' -> 'acme.com'."""
    url = normalize_url(raw)
    if not url:
        return None
    host = urlparse(url).hostname or ""
    if host.startswith("www."):
        host = host[4:]
    if any(host == b or host.endswith("." + b) for b in _BAD_HOSTS):
        return None
    return host


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:80] or "unnamed"


def company_key(name: str, website: str | None) -> str:
    """Stable identity used to avoid duplicates: the domain if known, else the name."""
    d = normalize_domain(website)
    return d if d else f"name:{slug(name)}"


def clip(text: str | None, n: int) -> str:
    if not text:
        return ""
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= n else text[: n - 1] + "…"
