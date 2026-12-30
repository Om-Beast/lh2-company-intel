# Data-partner agent

Put a company in a Google Sheet. The agent reads public evidence about it, decides whether it holds private data that LH2 AI Labs could license, and writes back the call, the evidence and the first question to ask.

| | |
|---|---|
| Live app | https://lh2-company-intel.onrender.com |
| Google Sheet (anyone can edit) | https://docs.google.com/spreadsheets/d/1m0LSlSzb1htY6Td7YG5wk_qpZ3anPRsGc_niOJOdgr4/edit |
| Demo video | linked in my submission email |

**Try it:** type a company into the box on the live app, or add a row to the Sheet. You can watch every step. A new row takes about three minutes, most of it GitHub starting a machine for the browser. The app is on a free host, so its first page load can take a minute.

## What "fit" means

I defined fit from LH2's side. LH2 licenses records from the institutions that created them, and its site says a record ships only if it traces to an owner who signed for it. So the question is not "is this a good company?" but:

> **Does this company hold private records, in one of LH2's five verticals, that it has the right to license?**

| Factor (1 to 5) | What it asks |
|---|---|
| Vertical | Does the core business produce code, company operations, medical, audio, or finance and legal records? |
| Depth | How many years, users and people are behind the archive? |
| Scarcity | Is it private? A published article scores 1, because a crawler already has it. |
| Rights | Could this company itself sign? Low if the records belong to its clients or users. |
| Reach | Can a founder's office get to the person who decides? |

**Strong** needs vertical 4+, depth 3+, scarcity 3+ and rights 3+. **Moderate** means private data exists but one of those is weak. **Weak** means the data is public, thin or someone else's. **Unknown** means there was not enough evidence, and the agent says so.

A hospital chain and a hospital software vendor both "have medical data". This rubric separates them, because only one can sign for it.

## How it works

```mermaid
flowchart LR
  Sheet[Google Sheet] --> P
  App[Live app on Render] -->|adds a row| Sheet
  App -->|repository_dispatch| GH
  Cron[Every 3 hours] --> GH[GitHub Actions]
  GH --> P[Pipeline]
  P --> B[Chromium: homepage, careers, terms and privacy policy]
  P --> H[Wikipedia, Hacker News, GitHub]
  B --> DB[(Neon Postgres)]
  H --> DB
  DB --> L[LLM]
  L --> C[Code checks every claim]
  C --> DB
  C --> Sheet
```

One Docker image does both jobs. On Render it serves the app. On GitHub Actions it runs the pipeline, because Chromium needs more memory than a free web host gives.

| Task | Where |
|---|---|
| 1. Source | `app/sheets.py`. Every run reads the Sheet fresh, and reads it again before it stops. |
| 2. Enrich | `app/signals/`. Six signals. Three use Playwright: homepage, careers page, and the company's own terms and privacy policy, which say who owns the records. |
| 3. Persist | `app/db.py`. Runs, signals, verdicts and every step, in Postgres. |
| 4. Judge | `app/judge.py` |
| 5. Sync back | `write_by_id` in `app/sheets.py`, with a service account |
| 6. Run itself | Cron, plus `POST /api/run`, plus the box on the live app |
| 7. Ship | `Dockerfile`, `render.yaml` |
| 8. GitHub | `ci.yml` on every push, `pipeline.yml` with no clicks |

## Why you can trust a verdict

The LLM has to attach an exact quote to every claim. Then plain code, not another LLM, checks each one:

1. Did the cited signal actually find something?
2. Is the quote really in the stored text?
3. Is every number in the claim in that text?

A claim that fails is refused, saved with the reason, and shown covered up on the company page. If many fail, confidence drops. If no supporting claim survives, the verdict becomes unknown.

Confidence also has a ceiling based on how many signals found something: 2 signals 0.50, 3 signals 0.65, 4 signals 0.80. A search that worked but found nothing does not count. The company page always shows what the model said, what the ceiling was, and why. It also shows each quote highlighted where it stands in the saved text.

**What this does not catch:** a real quote with a wrong conclusion drawn from it. That is why the quote is shown next to the claim, so a person can disagree.

Website text is treated as data. If a page contains text aimed at AI tools, the verdict is flagged and capped at 0.40.

## When things go wrong

| Problem | What happens |
|---|---|
| Site is down, slow, empty or shows a bot check | That signal is stored as failed with the reason. The others carry on. Bot checks are never bypassed. |
| `robots.txt` says no | The page is not read, and the signal says why. |
| The model returns a small format slip (`null`, `"80%"`) | Fixed if the meaning is clear. Anything else is asked again. |
| One company crashes | Only its row shows `error`, and the next run retries it. |
| LLM limit reached | It moves to another free model. If all are used up, the row is `pending_llm` and the next run retries it. |
| Two runs at once | A lease in Postgres lets one work. If that machine dies, the lease expires after 3 minutes. |
| Someone sorts, edits or deletes rows mid-run | Results are matched by row id at the moment of writing. An edited row is judged again. |
| The same company twice | Matched by domain and marked `duplicate of row N`. |

Each of these has a test, and CI runs them all on SQLite and on real Postgres.

### What broke in my first version

All its tests passed, and it was still wrong. I wrote failing tests for what this README promised and found:

- Results were written by row number, so sorting the Sheet during a run put a verdict on the **wrong company**.
- A row added while a run was busy waited up to 3 hours.
- Rows that failed were not retried, although I had written that they were.
- A claim only needed a valid signal id, so an invented fact with "S1" next to it was accepted.
- A search that found nothing raised confidence.
- I read Google News and DuckDuckGo. The first allows its feed only for personal use and the second blocks bots, so both are gone. The company's own terms replaced them, because that is where data rights are written.
- I used a Postgres advisory lock. Neon's default connection goes through a pooler, where that lock is not reliable.

## Evaluation

`eval/companies.csv` has 12 companies with my label and reason, including one invented name that must come back unknown. The labels were fixed before the scored runs.

`eval/run_eval.py` scores a prompt version against those labels and counts claims with numbers that are not in the
source. `.github/workflows/eval.yml` runs it for `v1` (plain prompt, no quote check) and `v2` (quotes required and
checked).

**I have not run the scored comparison yet.** I finished the agent close to the deadline and spent the remaining time
making the live run work rather than publishing numbers I had not checked. The harness and the labels are in the repo,
the run takes about twenty minutes on the free LLM limits, and I would rather show you a real number later than a
rushed one now.

## Why these tools

| Choice | Why | Cost of it |
|---|---|---|
| Playwright | Many company sites are empty until JavaScript runs | Heavy, so it runs on GitHub, not the web host |
| GitHub Actions as the runner | Free, enough memory, and gives the schedule | Takes a minute or two to start; cron can run late |
| Neon Postgres | Free, no card, sleeps when idle | First query after a sleep is slower |
| Groq, then Gemini, then a second Groq model | Free limits are per model, and Groq's allows roughly one verdict a minute | Two verdicts can come from different models, so the model is stored with each |
| Service account for the Sheet | No login popup, and it only sees Sheets shared with it | The Sheet must be shared with its address |
| Render | Free public URL from the same image | Sleeps after 15 minutes |

## What I would change next

1. Read longer legal pages in full. Today the agent keeps at most five sentences about data rights from each page, found by keywords.
2. Score against real outcomes: which companies agreed to a call, and which signed.
3. A queue with one job per company, so 1,000 companies run side by side.
4. An always-on worker, so a new row takes seconds.

## Run it yourself

1. **Google:** create a project, enable the Sheets API, create a service account and a JSON key. Share a Sheet with the service account as Editor. Put `company` and `website` in row 1. The agent adds the rest.
2. **GitHub secrets:** `DATABASE_URL`, `SHEET_ID`, `GOOGLE_SERVICE_ACCOUNT_JSON`, `GROQ_API_KEY`, `GEMINI_API_KEY`.
3. **Render:** new Blueprint from this repo. Fill in the values it asks for. `GITHUB_DISPATCH_TOKEN` is a fine-grained token for this repo with Contents: read and write.
4. **Instant trigger, optional:** paste `apps_script/Code.gs` into the Sheet's Apps Script, set `APP_URL` and `API_KEY` as script properties, run `installTrigger` once.

Locally: `cp .env.example .env`, then `docker compose up --build`. Tests need no keys: `pip install -r requirements-dev.txt && pytest`.

| | |
|---|---|
| `GET /api/companies`, `/api/companies/{domain}` | Verdicts with evidence, refused claims and signals |
| `GET /api/runs`, `/api/runs/{id}` | Run history |
| `POST /api/submit` | Add a company. Public, limited per hour. |
| `POST /api/run` | Start a run. Needs `X-API-Key`. |
| `GET /brief` | Call list, ready to print |

No keys are in this repo. `.env.example` lists what is needed.
