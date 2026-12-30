"""Run the real pipeline on a hand-labelled set and score it.

    python -m eval.run_eval --prompt v1     # plain prompt, no quote checking
    python -m eval.run_eval --prompt v2     # quotes required and checked in code

Writes eval/results_<prompt>.md
"""

from __future__ import annotations

import argparse
import asyncio
import csv
from pathlib import Path

from app import db
from app.judge import Claim, build_evidence, check_claim
from app.pipeline import run_pipeline
from app.sheets import MemorySheet

ORDER = {"weak": 0, "moderate": 1, "strong": 2}
HERE = Path(__file__).parent


def score(expected: str, got: str) -> str:
    if expected == got:
        return "match"
    if expected in ORDER and got in ORDER and abs(ORDER[expected] - ORDER[got]) == 1:
        return "one off"
    return "miss"


def untraceable(key: str) -> tuple[int, int]:
    """(claims shown to the user that name a source or number we cannot find, claims shown)."""
    d = db.company_detail(key)
    if not d or not d["verdict"]:
        return 0, 0
    v = d["verdict"]
    texts = build_evidence("", None, d["signals"]).texts
    shown = [Claim(**c) for c in (v["evidence"] or []) + (v["counter_evidence"] or [])]
    # v1 has no quotes, so test what both prompts share: do the claim's numbers exist in its source?
    bad = sum(bool(check_claim(Claim(claim=c.claim, signal=c.signal, quote=texts.get(c.signal, "")[:400]), texts)) for c in shown)
    return bad, len(shown)


async def main(prompt: str) -> None:
    with open(HERE / "companies.csv", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    sheet = MemorySheet([{"company": r["company"], "website": r["website"]} for r in rows])
    out = await run_pipeline("eval", sheet=sheet, max_companies=len(rows), prompt_version=prompt)

    tally, bad, shown, table = {"match": 0, "one off": 0, "miss": 0}, 0, 0, []
    for r, s in zip(rows, sheet.rows, strict=True):
        got = s.values["fit"] or s.values["status"]
        res = score(r["expected_fit"], got)
        tally[res] += 1
        key = db.key_for_row(s.row_id)
        b, n = untraceable(key) if key else (0, 0)
        bad, shown = bad + b, shown + n
        table.append(f"| {r['company']} | {r['expected_fit']} | {got} | {s.values['confidence']} | {res} |")
    text = "\n".join([
        f"# Eval, prompt {prompt}", "",
        f"- Exact match: **{tally['match']} of {len(rows)}**, one level off: {tally['one off']}, miss: {tally['miss']}",
        f"- Claims shown with a number that is not in the cited source: **{bad} of {shown}**",
        f"- LLM use: {out['llm_calls']} calls, {out['llm_tokens']:,} tokens", "",
        "| Company | My label | Agent | Confidence | Result |", "|---|---|---|---|---|", *table, ""])
    (HERE / f"results_{prompt}.md").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--prompt", default="v2", choices=["v1", "v2"])
    asyncio.run(main(ap.parse_args().prompt))
