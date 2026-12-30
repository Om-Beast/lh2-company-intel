"""What changed since the last run. Done in code, not by the LLM, so it is exact."""

from __future__ import annotations


def _jobs(sig: dict | None) -> int | None:
    if not sig or not sig.get("ok"):
        return None
    return (sig.get("data") or {}).get("job_count")


def detect_changes(prev: dict[str, dict], now: dict[str, dict], prev_fit: str | None = None,
                   new_fit: str | None = None) -> list[str]:
    if not prev:
        return ["first run"]
    out: list[str] = []

    a, b = _jobs(prev.get("careers")), _jobs(now.get("careers"))
    if a is not None and b is not None and a != b:
        out.append(f"open roles {a} → {b}")

    if (prev.get("policy") or {}).get("ok") and (now.get("policy") or {}).get("ok") and prev["policy"]["data"] != now["policy"]["data"]:
        out.append("terms or privacy policy changed")

    pd, nd = (prev.get("homepage") or {}).get("data") or {}, (now.get("homepage") or {}).get("data") or {}
    if pd.get("title") and nd.get("title") and pd["title"] != nd["title"]:
        out.append("homepage title changed")
    if pd.get("description") and nd.get("description") and pd["description"] != nd["description"]:
        out.append("homepage positioning changed")

    for src in ("homepage", "careers", "knowledge", "policy", "hn", "github"):
        was, is_ = (prev.get(src) or {}).get("ok"), (now.get(src) or {}).get("ok")
        if was and is_ is False:
            out.append(f"{src} signal now failing")

    if prev_fit and new_fit and prev_fit != new_fit:
        out.append(f"fit {prev_fit} → {new_fit}")
    return out or ["no material change"]
