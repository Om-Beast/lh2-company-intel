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
from urllib.robotparser import RobotFileParser

import httpx

from app.config import BOT_NAME, settings
from app.signals.base import SignalResult, get_json
from app.util import clip

VERTICAL_KEYWORDS: dict[str, list[str]] = {
    "code": ["developer", "api", "sdk", "open source", "devops", "code", "github", "engineering platform", "cloud"],
    "medical": ["patient", "clinic", "hospital", "doctor", "health", "diagnos", "medical", "pharma", "care"],
    "finance_legal": ["contract", "legal", "compliance", "loan", "lending", "payment", "credit", "insurance", "invest", "bank", "wealth", "tax", "accounting", "invoice"],
    "audio": ["voice", "call", "audio", "speech", "podcast", "music", "contact center", "ivr"],
    "company_ops": ["workflow", "automation", "crm", "erp", "dashboard", "saas", "operations", "back office"],
}

ROBOTS_SAYS_NO = "robots.txt asks bots not to read this page"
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
(limit) => {
  const q = (s) => Array.from(document.querySelectorAll(s));
  const meta = (n) => (document.querySelector(`meta[name="${n}"]`) || document.querySelector(`meta[property="${n}"]`) || {}).content || "";
  return {
    title: document.title || "",
    description: meta("description") || meta("og:description"),
    site_name: meta("og:site_name"),
    h1: q("h1").map(e => e.innerText.trim()).filter(Boolean).slice(0, 4),
    h2: q("h2").map(e => e.innerText.trim()).filter(Boolean).slice(0, 10),
    text: (document.body ? document.body.innerText : "").slice(0, limit),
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
        self._robots: dict[str, RobotFileParser | None] = {}

    async def allowed(self, client: httpx.AsyncClient, url: str) -> bool:
        """Follow robots.txt. No file, or one we cannot read, means no restriction (the standard's own rule)."""
        u = urlparse(url)
        root = f"{u.scheme}://{u.netloc}"
        if root not in self._robots:
            rp = None
            try:
                r = await client.get(f"{root}/robots.txt", timeout=8)
                if r.status_code == 200 and "<html" not in r.text[:500].lower():
                    rp = RobotFileParser()
                    rp.parse(r.text.splitlines())
            except httpx.HTTPError:
                pass
            self._robots[root] = rp
        rp = self._robots[root]
        return rp is None or rp.can_fetch(BOT_NAME, url)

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


async def _open(page, url: str, limit: int = 6000) -> dict:
    resp = await page.goto(url, wait_until="domcontentloaded")
    try:
        await page.wait_for_load_state("networkidle", timeout=6000)
    except Exception:  # noqa: BLE001 - some sites never go idle; what we have is enough
        pass
    info = await page.evaluate(EXTRACT_JS, limit)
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


async def homepage(browser: Browser, client: httpx.AsyncClient, url: str) -> SignalResult:
    if not await browser.allowed(client, url):
        return SignalResult("homepage", "browser", False, url, error=ROBOTS_SAYS_NO)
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
        "privacy": next((x["href"] for x in links if re.search(r"privacy", x["href"] + " " + x["text"], re.I)), None),
        "terms": next((x["href"] for x in links if re.search(r"terms|tos\b|conditions", x["href"] + " " + x["text"], re.I)), None),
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
    if not await browser.allowed(client, target):
        return SignalResult("careers", "browser", False, target, error=ROBOTS_SAYS_NO)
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


# ---------- terms and privacy policy ----------

# Sentences that say who owns the data and what the company may do with it. Higher weight = read first.
CLAUSES = [
    (5, r"\b(you|users?|customers?|clients?|patients?|merchants?) (retain|own|keep|hold)s?\b|\bownership of\b|\b(remains?|is) the property of\b|\bowns? (all|any|the|your|their|its|such)\b|\bbelongs? to\b"),
    (5, r"\b(anonymi[sz]ed|aggregated?|de-?identified|pseudonymi[sz]ed)\b"),
    (4, r"\b(grant|licen[cs]e)s?\b.{0,60}\b(us|we|data|content|information)\b"),
    (4, r"\b(not|never) (sell|rent|share|disclose|license)\b|\b(sell|rent|monetise|monetize)s? .{0,40}\b(data|information)\b"),
    (3, r"\b(machine learning|train(ing)? .{0,20}models?|artificial intelligence|research purposes)\b"),
    (2, r"\b(share|disclose|transfer).{0,60}\b(third part(y|ies)|partners|affiliates)\b"),
    (2, r"\bdata (processor|controller|fiduciary)\b|\bon behalf of (our|the) (customers?|clients?)\b"),
]


def data_clauses(text: str, limit: int = 5) -> list[str]:
    scored = []
    for i, raw in enumerate(re.split(r"(?<=[.;])\s+|\n+", text)):
        line = clip(raw, 300)
        if 40 <= len(line) and (w := sum(w for w, rx in CLAUSES if re.search(rx, line, re.I))):
            scored.append((-w, i, line))
    best = sorted(scored)[:limit]
    return list(dict.fromkeys(line for _, _, line in sorted(best, key=lambda x: x[1])))


async def policy(browser: Browser, client: httpx.AsyncClient, site_url: str, links: dict[str, str]) -> SignalResult:
    """What the company's own terms and privacy policy say about owning, sharing and licensing data."""
    data: dict[str, Any] = {}
    first_url, problems = None, []
    guesses = {"privacy": "privacy-policy", "terms": "terms"}
    for kind in ("terms", "privacy"):
        url = links.get(kind) or urljoin(site_url + "/", guesses[kind])
        if not await browser.allowed(client, url):
            problems.append(f"{kind}: {ROBOTS_SAYS_NO}")
            continue
        ctx, page = await browser.new_page()
        try:
            info = await _open(page, url, limit=150_000)
        except Exception as e:  # noqa: BLE001 - one missing page should not lose the other
            problems.append(f"{kind}: {type(e).__name__}")
            continue
        finally:
            await ctx.close()
        if info.get("status") and info["status"] >= 400:
            problems.append(f"{kind}: HTTP {info['status']}")
        elif clauses := data_clauses(info.get("text", "")):
            data[f"{kind}_says"] = clauses
            first_url = first_url or info.get("final_url")
        else:
            problems.append(f"{kind}: no sentence about data rights")
    if not data:
        return SignalResult("policy", "browser", False, None, error="; ".join(problems))
    return SignalResult("policy", "browser", True, first_url, data=data)
