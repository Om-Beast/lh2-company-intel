from __future__ import annotations

import hashlib
import ipaddress
import re
from urllib.parse import urlparse

_BAD_HOSTS = {"linkedin.com", "facebook.com", "twitter.com", "x.com", "instagram.com", "wikipedia.org", "crunchbase.com"}


def is_public_host(host: str) -> bool:
    """The Sheet and the try-it box are open to others, so never let a row point the browser at a private address."""
    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:
        return "." in host and not host.endswith((".local", ".internal", ".localhost"))


def input_hash(company: str, website: str) -> str:
    """Fingerprint of what the human typed. If it changes, the old verdict no longer describes the row."""
    return hashlib.sha256(f"{company.strip().lower()}|{website.strip().lower()}".encode()).hexdigest()[:10]


def normalize_url(raw: str | None) -> str | None:
    """'Acme.com/about ' -> 'https://acme.com'. Returns None when it is not a usable website."""
    if not raw:
        return None
    raw = raw.strip()
    if not raw:
        return None
    if not re.match(r"^https?://", raw, re.I):
        raw = "https://" + raw
    try:
        p = urlparse(raw)
        _ = p.port
    except ValueError:
        return None
    host = (p.hostname or "").lower()
    from app.config import settings

    if not host or " " in host or not (is_public_host(host) or settings.allow_private_hosts):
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
