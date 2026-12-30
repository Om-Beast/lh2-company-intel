# LH2 data-partner intelligence agent

A pipeline that takes companies from a Google Sheet, collects public signals about each one
(one of them through a real headless browser), stores everything in Postgres, asks an LLM for a
**grounded data-partnership verdict**, and writes it back to the Sheet. It runs on a schedule,
on demand through an API, or seconds after someone adds a row.

**Live app:** `https://<your-app>.onrender.com` · **Sheet:** `<link>` · **Demo video:** `<link>`

> **Try it:** add a company name (website optional) to a new row in the Sheet. Within a couple of
> minutes the row fills in with a fit, a confidence, the likely data assets, the evidence behind the call
> and the first question to ask on a call. The live dashboard shows the same verdicts plus every signal,
> and `/brief` turns them into a ranked call list a founder can act on.

---

## 1. What "fit" means here

LH2 AI Labs licenses proprietary data from companies (codebases, clinical records, financial
documents) and turns it into post-training data and RL environments for frontier AI labs. Its GTM
team calls founders and CTOs to find companies holding valuable data. So I built this agent as a
**prospecting tool for that team**, and defined fit from LH2's side:

> **Fit = how likely the company owns proprietary, licensable data that LH2 can turn into training
> data, and how reachable a data partnership is.**

The LLM scores five factors, and may only use the collected signals to do it:

| Factor | What raises it |
|---|---|
| Vertical | Core business in coding, healthcare, finance, audio/voice, or computer-use workflows |
| Data depth | Years operating, product scale, users, engineering team size, open roles |
| Rights | The company owns its data (own platform) rather than holding its clients' data |
| Openness | Cost pressure or layoffs, interest in AI, a need for non-dilutive revenue |
| Reachability | Indian startup or mid-size company with visible founders, rather than a giant |

| Fit | Meaning |
|---|---|
| strong | In an LH2 vertical, several years of its own product data, likely owns the rights |
| moderate | Right vertical but thin data or unclear rights, or rich own data outside the core verticals |
| weak | Little proprietary data (media site, agency, reseller, tiny company), or the data is its clients' |
| unknown | Too few signals to judge. The agent never guesses |

Health and finance data need de-identification. That is listed as a **risk**, not a reason for a lower fit.

Each verdict also gives **likely data assets** (e.g. "~6 years of SME ledger entries"), a
**follow-up question** that would most change the verdict, and **who to contact first**.

## 2. Architecture

```mermaid
flowchart LR
  S[Google Sheet<br/>company, website] -->|service account| P
  AS[Apps Script<br/>on edit] -->|POST /api/hooks/sheet| API
  API[FastAPI on Render<br/>dashboard + API] -->|repository_dispatch| GH
  CRON[GitHub cron<br/>every 3 h] --> GH
  GH[GitHub Actions<br/>runs the Docker image] --> P[Pipeline]
  P --> B[Playwright Chromium<br/>homepage, careers]
  P --> H[HTTP APIs<br/>Wikipedia/Wikidata, News, HN, GitHub]
  P --> DB[(Neon Postgres<br/>companies, runs, signals, verdicts)]
  P --> L[LLM judge<br/>Groq → Gemini fallback]
  L --> G[Grounding rules in code]
  G --> DB
  P -->|batch write| S
  API --> DB
```

**One Docker image, two entrypoints.** The same image serves the API on Render
(`uvicorn app.main:app`) and runs the pipeline on GitHub Actions (`python -m app.pipeline`).
`POST /api/run` doesn't run the pipeline inside the web server: it asks GitHub to start the same job
the schedule starts. So "scheduled" and "on demand" go through exactly one code path, and the
browser runs where there is enough memory for it (more on this below).

### Pipeline steps

1. **Read the Sheet.** Columns are found by header name. New rows get a stable `row_id`.
   A row is picked up when its status is empty, `queued`, `rerun`, `error` or `pending_llm`, or when
   its last run is older than `RECHECK_DAYS` (7). New rows need no restart: every run reads the Sheet fresh.
2. **De-duplicate.** Each company's identity is its normalized domain (`www.Acme.com/careers` → `acme.com`).
   A second row for the same company is marked `duplicate of row N`.
3. **Collect signals** (in parallel, each with its own timeout; one failing never stops the others).
4. **Store** every signal (ok or failed, with its error and timing) in Postgres.
5. **Judge** with the LLM, then apply the grounding rules in code.
6. **Detect changes** since the last run, in code (exact, not LLM-written).
7. **Batch-write** the results back to the Sheet (two batched writes per run: "running", then the results),
   far below the Sheets API quota.

### Signals

| Id | Signal | Method | What it gives |
|---|---|---|---|
| S1 | Homepage | **Playwright** (headless Chromium) | Rendered title, description, headings, text, vertical keywords, B2B/AI hints, links to careers/GitHub/docs |
| S2 | Careers | **Playwright**, then the public Greenhouse/Lever/Ashby job API if the page uses one | Open roles, titles, roles by team |
| S3 | Knowledge | Wikipedia + Wikidata APIs | Summary, founded year, employees, industry, HQ, official website |
| S4 | News | Google News RSS (India) | Latest headlines, with funding/layoff/AI/privacy flags |
| S5 | Tech community | Hacker News (Algolia API) | Stories about the company in the last 2 years |
| S6 | GitHub | GitHub API, from the link on the company's own site | Public repos, stars, languages |

Why a real browser for S1 and S2: most startup sites are React or Next.js apps, so a plain HTTP
GET returns an empty shell, and careers pages often load their jobs with JavaScript. Images, fonts
and media are blocked to keep it fast. Public pages only: no logins, and a bot check is recorded as
a failed signal, never bypassed.

If a row has no website, the agent takes it from Wikidata, or from a web search, and writes it back.

## 3. Grounded judgment

The LLM proposes, the code decides. After every LLM reply:

- **Claims must cite a signal that exists and succeeded.** Claims citing a failed or made-up signal are deleted.
- **Confidence is capped by evidence:** `confidence = min(LLM confidence, cap)`, where the cap depends on how
  many independent signals worked (1 → 0.30, 2 → 0.50, 3 → 0.65, 4 → 0.80, 5 → 0.90, 6 → 0.95).
- A verdict citing fewer than 2 distinct signals is capped at 0.45. With no supporting evidence, at 0.30.
- **Fewer than 2 working signals → `unknown`, and the LLM is not called at all** (saves free quota, no guessing).
- The prompt asks for **counter-evidence** every time, so each verdict shows what argues against it.
- The LLM also scores each of the five factors 1–5. If it labels a company `strong` while its own scores
  say the vertical, data depth or rights are weak, the code keeps the label but caps confidence at 0.50 and
  adds a risk: "verify on the call". The Sheet shows the scores, so any reader can see why a call was made.

The dashboard shows both numbers for every company (what the LLM said, and the cap), so you can see
the rules working. All of this is unit-tested (`tests/test_judge.py`).

## 4. Surviving failure

| What goes wrong | What happens |
|---|---|
| A site is down, slow or blocks bots | That signal is stored as failed with the reason; the others continue; confidence drops |
| A company crashes in any step | Only that row becomes `error: …`; every other row finishes |
| LLM rate limit (429) | Retries with backoff, then falls back Groq → Gemini; if both fail the row is `pending_llm` and the next run finishes it (signals are already saved) |
| Two runs at once | Postgres advisory lock + GitHub `concurrency` group: the second waits or skips |
| Same run twice / rerun | Companies are unique by domain, signals and verdicts unique per run, Sheet rows updated in place by `row_id`. No duplicates; history is kept per run |
| Run crashes midway | Rows left as `running` are picked up again by the next run |

Each of these has a test in `tests/test_pipeline.py` and runs in CI.

## 5. Running it

### Sheet setup
1. Create a Google Cloud project, enable the **Google Sheets API**, create a **service account** and a JSON key.
2. Create a Sheet with `company` and `website` in row 1, and share it with the service-account email as **Editor**.
   The pipeline adds its own output columns.

### GitHub secrets (Settings → Secrets → Actions)
`DATABASE_URL` (Neon), `SHEET_ID`, `GOOGLE_SERVICE_ACCOUNT_JSON` (the key file's JSON), `GROQ_API_KEY`, `GEMINI_API_KEY`.

### Render
New → Web Service → this repo (Docker), free plan. Environment: `DATABASE_URL`, `API_KEY` (any long random
string), `GITHUB_REPO` (`owner/repo`), `GITHUB_DISPATCH_TOKEN` (fine-grained token for this repo with
Contents: read & write), `USE_BROWSER=0`.

### Instant trigger (optional)
Extensions → Apps Script → paste `apps_script/Code.gs`, set Script properties `APP_URL` and `API_KEY`,
run `installTrigger()` once.

### Local
```bash
cp .env.example .env        # fill in the values
pip install -r requirements-dev.txt && playwright install chromium
python -m app.pipeline --trigger manual
uvicorn app.main:app --reload   # dashboard on http://localhost:8000
pytest -q                       # 30 tests, no network or keys needed
```
Or with Docker and a local Postgres: `docker compose up --build`, then `docker compose run --rm pipeline`.

### API
| Method | Path | |
|---|---|---|
| GET | `/` | Dashboard: prospects (best first), KPIs, signal health, recent runs |
| GET | `/brief` | **Founder brief**: who to call, in what order, what to ask first, what changed, what needs a human. Printable |
| GET | `/company/{domain}` | One company: verdict, evidence, every signal, history |
| GET | `/api/companies`, `/api/companies/{domain}` | Same as JSON |
| GET | `/api/runs`, `/api/runs/{id}` | Run history with per-signal pass/fail and LLM usage |
| POST | `/api/run` | Start a run now (header `X-API-Key`) |
| POST | `/api/hooks/sheet` | Called by the Sheet trigger, debounced to one run per 90 s |
| GET | `/docs` | Interactive API docs |

## 6. GitHub workflows

- **`ci.yml`** on every push and PR: `ruff` lint, `pytest` (30 tests with an in-memory Sheet, SQLite and a mock LLM),
  `docker build`, and a check that the image starts.
- **`pipeline.yml`** starts the pipeline with nobody clicking: every 3 hours (cron), on `repository_dispatch`
  from the API or the Sheet trigger, or by hand.
- **`eval.yml`** (manual) scores the agent on the labelled set below.

## 7. Evaluation

`eval/companies.csv` holds 12 Indian companies I labelled **before** running the agent, with my reason
for each label, plus one made-up company that must come back `unknown`.

| Prompt | Exact match | One level off | Miss |
|---|---|---|---|
| v1 (plain instructions) | _fill in_ | | |
| v2 (analyst framing, mandatory citations and counter-evidence) | _fill in_ | | |

Full tables: `eval/results_v1.md`, `eval/results_v2.md`.
What I learned from the misses: _fill in after the run_.

## 8. Why these tools

| Choice | Why | What I gave up |
|---|---|---|
| Python + FastAPI | Best libraries for Sheets, Playwright and Postgres; FastAPI gives typed endpoints and `/docs` for free | — |
| Playwright | Renders JavaScript sites; one browser per run, a fresh context per company | Heavier than HTTP, so it runs on Actions, not on the web server |
| Neon Postgres | Real Postgres, free with no card, sleeps when idle; JSON columns keep raw signals | Cold start of a second or so |
| Groq → Gemini | Both free; two providers means one rate limit never stops a run | Free-tier models change; model names are env vars |
| GitHub Actions as the runner | Free, enough RAM for Chromium, gives the schedule and the CI | Cron can be a few minutes late (hence the instant trigger) |
| Render free | Real public URL from the same Docker image | Sleeps after 15 min idle; the first request takes about a minute |
| Service account for Sheets | Proper server-to-server auth, no OAuth popup, access limited to Sheets shared with it | Someone must share the Sheet with its email |
| Code-side grounding rules | Confidence and citations can be tested, not just hoped for | Slightly conservative confidences |

## 9. What I'd change next

- A job queue (one message per company) instead of a batch, so 1,000 companies run in parallel workers.
- Cache signals for 24 hours, and re-fetch only those that change often (careers, news).
- A larger labelled set built with LH2's GTM team, scored per factor, to tune the rubric against real deal outcomes.
- Contact discovery for the suggested role, and push strong fits straight into the CRM.
- Paid hosting (Cloud Run) to remove the cold start.

---
No keys or secrets are committed: everything is read from environment variables (`.env.example` lists them).
