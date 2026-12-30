"""Plain-HTTP signals from free public APIs (no keys needed)."""

from __future__ import annotations

import asyncio
import re
import time
from urllib.parse import quote, urlparse

import httpx

from app.signals.base import SignalResult, get_json
from app.util import clip, normalize_domain, normalize_url

WIKI = "https://en.wikipedia.org"
WIKIDATA = "https://www.wikidata.org"


def _tokens(s: str) -> set[str]:
    stop = {"pvt", "ltd", "private", "limited", "inc", "technologies", "technology", "labs", "the", "india", "ai", "co"}
    return {t for t in re.findall(r"[a-z0-9]+", s.lower()) if t not in stop and len(t) > 1}


def _relevant(name: str, title: str, extract: str) -> bool:
    nt = _tokens(name)
    if not nt:
        return False
    company_words = re.search(r"\b(company|startup|platform|founded|headquartered|firm|app|service)\b", extract, re.I)
    return nt <= _tokens(title) and bool(company_words)  # a rival's article may mention this company, so the title decides


def _claim_values(entity: dict, prop: str) -> list:
    out = []
    for c in entity.get("claims", {}).get(prop, []):
        v = c.get("mainsnak", {}).get("datavalue", {}).get("value")
        if v is not None:
            out.append(v)
    return out


def _labels(entity: dict, prop: str, labels: dict) -> list[str]:
    return [labels[v["id"]] for v in _claim_values(entity, prop) if isinstance(v, dict) and labels.get(v.get("id"))]


async def knowledge(client: httpx.AsyncClient, name: str, website: str | None) -> SignalResult:
    """Wikipedia summary + Wikidata facts (founded, size, industry, official site)."""
    domain = normalize_domain(website)
    search = await get_json(
        client, f"{WIKI}/w/api.php",
        params={"action": "query", "list": "search", "srsearch": f"{name} company", "srlimit": 5, "format": "json"},
    )
    hits = search.get("query", {}).get("search", [])
    for hit in hits:
        title = hit["title"]
        summ = await get_json(client, f"{WIKI}/api/rest_v1/page/summary/{quote(title.replace(' ', '_'))}")
        extract = summ.get("extract", "")
        qid = summ.get("wikibase_item")
        facts: dict = {}
        if qid:
            ent = (await get_json(client, f"{WIKIDATA}/wiki/Special:EntityData/{qid}.json"))["entities"][qid]
            sites = [s for s in _claim_values(ent, "P856") if isinstance(s, str)]
            inception = _claim_values(ent, "P571")
            employees = [v.get("amount") for v in _claim_values(ent, "P1128") if isinstance(v, dict)]
            label_ids = [v["id"] for p in ("P452", "P17", "P159") for v in _claim_values(ent, p) if isinstance(v, dict) and "id" in v]
            labels = {}
            if label_ids:
                lj = await get_json(client, f"{WIKIDATA}/w/api.php", params={
                    "action": "wbgetentities", "ids": "|".join(label_ids[:20]), "props": "labels",
                    "languages": "en", "format": "json"})
                labels = {k: v.get("labels", {}).get("en", {}).get("value") for k, v in lj.get("entities", {}).items()}

            facts = {
                "official_website": sites[0] if sites else None,
                "founded_year": int(inception[0]["time"][1:5]) if inception and isinstance(inception[0], dict) else None,
                "employees": int(float(employees[-1])) if employees else None,
                "industry": _labels(ent, "P452", labels),
                "country": _labels(ent, "P17", labels),
                "headquarters": _labels(ent, "P159", labels),
            }
            site_domain = normalize_domain(facts["official_website"])
            if domain and site_domain and site_domain != domain:
                continue  # same name, different company
        if not (_relevant(name, title, extract) or (domain and normalize_domain(facts.get("official_website")) == domain)):
            continue
        return SignalResult(
            "knowledge", "http", True, summ.get("content_urls", {}).get("desktop", {}).get("page"),
            data={"wikipedia_title": title, "summary": clip(extract, 900), **facts},
        )
    return SignalResult("knowledge", "http", False, None, error="no matching Wikipedia/Wikidata entry (common for young startups)")


async def resolve_website(client: httpx.AsyncClient, name: str) -> str | None:
    """Only when the row has no website and Wikidata has none. Search engines block bots or forbid this use,
    so try the likely domains instead, and accept one only if its title names the company."""
    words = [w for w in re.findall(r"[a-z0-9]+", name.lower()) if w not in {"pvt", "ltd", "private", "limited", "inc"}]
    joined = "".join(words)
    if not joined:
        return None

    async def try_one(domain: str) -> str | None:
        try:
            r = await client.get(f"https://{domain}", timeout=8)
        except (httpx.HTTPError, httpx.InvalidURL):
            return None
        title = re.search(r"<title[^>]*>(.*?)</title>", r.text[:200_000], re.S | re.I)
        squashed = re.sub(r"[^a-z0-9]", "", (title.group(1) if title else "").lower())
        return normalize_url(str(r.url)) if r.status_code < 400 and joined in squashed else None

    names = list(dict.fromkeys([joined, "-".join(words)]))
    found = await asyncio.gather(*(try_one(f"{n}.{tld}") for n in names for tld in ("com", "in", "ai", "co", "io", "co.in")))
    return next((u for u in found if u), None)


async def hacker_news(client: httpx.AsyncClient, name: str, domain: str | None) -> SignalResult:
    since = int(time.time()) - 2 * 365 * 86400
    j = await get_json(client, "https://hn.algolia.com/api/v1/search", params={
        "query": domain or name, "tags": "story", "numericFilters": f"created_at_i>{since}", "hitsPerPage": 20})
    hits = []
    for h in j.get("hits", []):
        t, u = h.get("title") or "", h.get("url") or ""
        if (domain and domain in u) or (_tokens(name) and _tokens(name) <= _tokens(t)):
            hits.append({"title": clip(t, 140), "points": h.get("points"), "date": (h.get("created_at") or "")[:10],
                         "link": f"https://news.ycombinator.com/item?id={h.get('objectID')}"})
    return SignalResult("hn", "http", True, f"https://hn.algolia.com/?q={quote(domain or name)}",
                        data={"stories_last_2y": len(hits), "top": sorted(hits, key=lambda x: -(x["points"] or 0))[:5]})


async def github(client: httpx.AsyncClient, github_link: str | None, token: str = "") -> SignalResult:
    if not github_link:
        return SignalResult("github", "http", False, None, error="no GitHub link on the company website")
    owner = urlparse(github_link).path.strip("/").split("/")[0]
    if not owner:
        return SignalResult("github", "http", False, github_link, error="GitHub link has no owner")
    headers = {"Accept": "application/vnd.github+json", **({"Authorization": f"Bearer {token}"} if token else {})}
    prof = await get_json(client, f"https://api.github.com/users/{owner}", headers=headers)
    repos = await get_json(client, f"https://api.github.com/users/{owner}/repos", headers=headers,
                           params={"per_page": 100, "sort": "updated"})
    langs: dict[str, int] = {}
    for r in repos:
        if r.get("language"):
            langs[r["language"]] = langs.get(r["language"], 0) + 1
    return SignalResult("github", "http", True, f"https://github.com/{owner}", data={
        "owner": owner, "public_repos": prof.get("public_repos"), "followers": prof.get("followers"),
        "total_stars": sum(r.get("stargazers_count", 0) for r in repos),
        "top_languages": sorted(langs, key=lambda k: -langs[k])[:5],
        "recently_pushed": [r["name"] for r in repos[:5]],
    })
