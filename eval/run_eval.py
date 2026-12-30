"""Runs the real pipeline on a hand-labelled set and scores the verdicts.

    python -m eval.run_eval --prompt v1
    python -m eval.run_eval --prompt v2

Writes eval/results_<prompt>.md. Labels in companies.csv are my own judgement, written
before running the agent, with the reason next to each one.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
from pathlib import Path

from app.pipeline import run_pipeline
from app.sheets import MemorySheet

ORDER = {"weak": 0, "moderate": 1, "strong": 2}
HERE = Path(__file__).parent


def score(expected: str, got: str) -> str:
    if expected == got:
        return "match"
    if expected in ORDER and got in ORDER and abs(ORDER[expected] - ORDER[got]) == 1:
        return "one level off"
    return "miss"


async def main(prompt: str) -> None:
    rows = list(csv.DictReader(open(HERE / "companies.csv")))
    sheet = MemorySheet([{"company": r["company"], "website": r["website"]} for r in rows])
    await run_pipeline("eval", sheet=sheet, max_companies=len(rows), prompt_version=prompt)

    lines = [f"# Eval results, prompt {prompt}", "",
             "| Company | My label | Agent | Confidence | Result |", "|---|---|---|---|---|"]
    tally = {"match": 0, "one level off": 0, "miss": 0}
    for r, s in zip(rows, sheet.rows, strict=True):
        got = s.values.get("fit") or s.values.get("status")
        res = score(r["expected_fit"], got)
        tally[res] += 1
        lines.append(f"| {r['company']} | {r['expected_fit']} | {got} | {s.values.get('confidence', '')} | {res} |")
    n = len(rows)
    lines += ["", f"**Exact match: {tally['match']}/{n}** · one level off: {tally['one level off']} · miss: {tally['miss']}", ""]
    top = sorted((s for s in sheet.rows if s.values.get("fit") == "strong"),
                 key=lambda s: s.values.get("confidence", ""), reverse=True)[:3]
    if top:
        lines += ["Top prospects found:", *[f"- {s.values['company']}: {s.values.get('why', '')}" for s in top]]
    out = HERE / f"results_{prompt}.md"
    out.write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    print(f"\nwritten to {out}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--prompt", default="v2", choices=["v1", "v2"])
    asyncio.run(main(ap.parse_args().prompt))
