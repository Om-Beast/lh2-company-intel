"""Real browser automation (Playwright + headless Chromium).

Why a browser and not plain HTTP: most startup sites are React/Next apps whose text and
careers listings only exist after JavaScript runs. A plain GET returns an empty shell.

Rules we follow: public pages only, no logins, no CAPTCHA solving. If a site shows a bot
check, we record that as a failed signal and the verdict's confidence drops.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

from app.config import settings
from app.signals.base import SignalResult, get_json
from app.util import clip

VERTICAL_KEYWORDS: dict[str, list[str]] = {
    "code": ["developer", "api", "sdk", "open source", "devops", "code", "github", "engineering platform", "cloud"],
    "medical": ["patient", "clinic", "hospital", "doctor", "health", "diagnos", "medical", "pharma", "care"],
    "finance_legal": ["contract", "legal", "compliance", "loan", "lending", "payment", "credit", "insurance", "invest", "bank", "wealth", "tax", "accounting", "invoice"],
    "audio": ["voice", "call", "audio", "speech", "podcast", "music", "contact center", "ivr"],
    "company_ops": ["workflow", "automation", "crm", "erp", "dashboard", "saas", "operations", "back office"],
}

BOT_WALL = re.compile(r"(verify you are human|are you a robot|captcha|access denied|attention required)", re.I)
CAREERS_LINK = re.compile(r"(career|jobs|join[-\s]?us|work[-\s]?with[-\s]?us|hiring|openings|vacanc)", re.I)
ROLE_WORDS = re.compile(
    r"\b(engineer|developer|manager|analyst|designer|scientist|lead|intern|executive|associate|"
    r"specialist|architect|consultant|head of|director|sde|devops|marketing|sales|support|operations)\b",
    re.I,
)
TEAM_BUCKETS = {
    "engineering": r"engineer|developer|sde|devops|architect|qa|sre|backend|frontend|full ?stack",
    "data_ml": r"data|machine learning|ml|ai |scientist|analytics",
    "operations": r"operations|ops|support|customer|success|onboarding|implementation",
    "sales_marketing": r"sales|marketing|growth|business development|account",
    "product_design": r"product|design|ux|ui",
}

EXTRACT_JS = """
() => {
  const q = (s) => Array.from(document.querySelectorAll(s));
  const meta = (n) => (document.querySelector(`meta[name="${n}"]`) || document.querySelector(`meta[property="${n}"]`) || {}).content || "";
  return {
    title: document.title || "",
    description: meta("description") || meta("og:description"),
    site_name: meta("og:site_name"),
    h1: q("h1").map(e => e.innerText.trim()).filter(Boolean).slice(0, 4),
    h2: q("h2").map(e => e.innerText.trim()).filter(Boolean).slice(0, 10),
    text: (document.body ? document.body.innerText : "").slice(0, 6000),
    links: q("a[href]").map(a => ({href: a.href, text: (a.innerText || "").trim().slice(0, 80)})).slice(0, 400),
    frames: q("iframe[src]").map(f => f.src).slice(0, 20),
  };
}
"""


class Browser:
    """One Chromium for the whole run; a fresh context (no cookies) per company."""

    def __init__(self) -> None:
        self._pw = None
        self._browser = None

    async def __aenter__(self) -> Browser:
        from playwright.async_api import async_playwright

        self._pw = await async_playwright().start()
        self._browser = await self._pw.chromium.launch(
            headless=True, args=["--disable-dev-shm-usage"], executable_path=settings.chromium_path or None
        )
        return self

    async def __aexit__(self, *exc: Any) -> None:
        if self._browser:
            await self._browser.close()
        if self._pw:
            await self._pw.stop()

    async def new_page(self):
        ctx = await self._browser.new_context(user_agent=settings.user_agent, locale="en-IN")

        async def _block(route):
            if route.request.resource_type in ("image", "media", "font"):
                await route.abort()
            else:
                await route.continue_()

        await ctx.route("**/*", _block)
        page = await ctx.new_page()
        page.set_default_timeout(settings.page_timeout_ms)
        return ctx, page


async def _open(page, url: str) -> dict:
    resp = await page.goto(url, wait_until="domcontentloaded")
    try:
        await page.wait_for_load_state("networkidle", timeout=6000)
    except Exception:  # noqa: BLE001 - some sites never go idle; what we have is enough
        pass
    info = await page.evaluate(EXTRACT_JS)
    info["status"] = resp.status if resp else None
    info["final_url"] = page.url
    return info


def vertical_hints(text: str) -> dict[str, int]:
    low = text.lower()
    hits = {v: sum(low.count(k) for k in kws) for v, kws in VERTICAL_KEYWORDS.items()}
    return {k: v for k, v in sorted(hits.items(), key=lambda x: -x[1]) if v > 0}


def _same_site(href: str, base: str) -> bool:
    a, b = urlparse(href).hostname or "", urlparse(base).hostname or ""
    return a.endswith(b.removeprefix("www.")) or b.endswith(a.removeprefix("www."))


async def homepage(browser: Browser, url: str) -> SignalResult:
    ctx, page = await browser.new_page()
    try:
        info = await _open(page, url)
    finally:
        await ctx.close()
    text = info.get("text", "")
    if info.get("status") and info["status"] >= 400:
        return SignalResult("homepage", "browser", False, url, error=f"HTTP {info['status']}")
    if len(text) < 200 and BOT_WALL.search(text + info.get("title", "")):
        return SignalResult("homepage", "browser", False, url, error="bot check shown; not bypassed by design")
    if len(text.strip()) < 40 and not info.get("description"):
        return SignalResult("homepage", "browser", False, url, error="page rendered empty")
    links = info.get("links", [])
    years = [int(y) for y in re.findall(r"(?:©|copyright)\s*(?:20\d\d\s*[-–]\s*)?(20\d\d)", text, re.I)]
    interesting = {
        "careers": next((x["href"] for x in links if CAREERS_LINK.search(x["href"] + " " + x["text"])), None),
        "github": next((x["href"] for x in links if "github.com/" in x["href"]), None),
        "docs_or_api": next((x["href"] for x in links if re.search(r"\b(docs|developer|api)\b", x["href"] + " " + x["text"], re.I)), None),
        "blog": next((x["href"] for x in links if re.search(r"/blog|engineering", x["href"], re.I)), None),
        "privacy": next((x["href"] for x in links if "privacy" in x["href"].lower()), None),
    }
    data = {
        "title": clip(info.get("title"), 160),
        "description": clip(info.get("description"), 400),
        "headings": [clip(h, 120) for h in info.get("h1", []) + info.get("h2", [])][:12],
        "text_excerpt": clip(text, 1800),
        "vertical_hints": vertical_hints(text + " " + info.get("description", "")),
        "mentions_b2b": bool(re.search(r"\b(enterprise|b2b|for businesses|book a demo|request a demo|for teams)\b", text, re.I)),
        "mentions_ai": bool(re.search(r"\b(ai|machine learning|llm|genai)\b", text, re.I)),
        "copyright_year": max(years) if years else None,
        "links": {k: v for k, v in interesting.items() if v},
        "final_url": info.get("final_url"),
        "frames": info.get("frames", []),
    }
    return SignalResult("homepage", "browser", True, info.get("final_url") or url, data=data)


# ---------- careers ----------

ATS_PATTERNS = {
    "greenhouse": re.compile(r"(?:boards|job-boards)\.greenhouse\.io/(?:embed/job_board\?for=)?([a-z0-9_-]+)", re.I),
    "lever": re.compile(r"jobs\.lever\.co/([a-z0-9_-]+)", re.I),
    "ashby": re.compile(r"jobs\.ashbyhq\.com/([a-z0-9_.-]+)", re.I),
}


def bucket_titles(titles: list[str]) -> dict[str, int]:
    out: dict[str, int] = {}
    for t in titles:
        name = next((b for b, rx in TEAM_BUCKETS.items() if re.search(rx, t, re.I)), "other")
        out[name] = out.get(name, 0) + 1
    return out


async def _ats_jobs(client: httpx.AsyncClient, kind: str, board: str) -> list[str]:
    if kind == "greenhouse":
        j = await get_json(client, f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs")
        return [x["title"] for x in j.get("jobs", [])]
    if kind == "lever":
        j = await get_json(client, f"https://api.lever.co/v0/postings/{board}?mode=json")
        return [x["text"] for x in j]
    if kind == "ashby":
        j = await get_json(client, f"https://api.ashbyhq.com/posting-api/job-board/{board}")
        return [x["title"] for x in j.get("jobs", [])]
    return []


async def careers(browser: Browser, client: httpx.AsyncClient, site_url: str, careers_url: str | None) -> SignalResult:
    target = careers_url or urljoin(site_url + "/", "careers")
    ctx, page = await browser.new_page()
    try:
        info = await _open(page, target)
    finally:
        await ctx.close()
    if info.get("status") and info["status"] >= 400:
        return SignalResult("careers", "browser", False, target, error=f"no careers page (HTTP {info['status']})")

    blob = " ".join([info.get("final_url", "")] + [x["href"] for x in info.get("links", [])] + info.get("frames", []))
    for kind, rx in ATS_PATTERNS.items():
        m = rx.search(blob)
        if m:
            try:
                titles = await _ats_jobs(client, kind, m.group(1))
                return SignalResult(
                    "careers", "browser", True, info.get("final_url"),
                    data={"source": f"{kind} public job board", "job_count": len(titles),
                          "titles": titles[:20], "teams": bucket_titles(titles)},
                )
            except Exception:  # noqa: BLE001 - fall back to reading the page itself
                break

    candidates = [x["text"] for x in info.get("links", []) if x["text"] and ROLE_WORDS.search(x["text"])]
    candidates += [h for h in info.get("h2", []) if ROLE_WORDS.search(h)]
    titles = list(dict.fromkeys(clip(t.split("\n")[0], 90) for t in candidates if 6 < len(t) < 120))
    no_openings = bool(re.search(r"no (current )?(open(ings)?|positions|vacancies)", info.get("text", ""), re.I))
    return SignalResult(
        "careers", "browser", True, info.get("final_url"),
        data={"source": "careers page (read in browser)", "job_count": 0 if no_openings else len(titles),
              "titles": titles[:20], "teams": bucket_titles(titles), "says_no_openings": no_openings,
              "note": "count is approximate: read from page links" if titles else "no job titles found on page"},
    )
