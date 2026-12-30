"""The whole pipeline with an in-memory Sheet and a mock LLM. Each test is a way the live demo could break."""

import asyncio

import pytest
from sqlalchemy import func, select

from app import db
from app import judge as J
from app.pipeline import run_pipeline
from app.sheets import MemorySheet
from app.signals.base import SignalResult, guarded


def signals(jobs=5):
    return [
        SignalResult("knowledge", "http", True, "https://en.wikipedia.org/x", {"summary": "Acme is a fintech company in India"}),
        SignalResult("homepage", "browser", True, "https://acme.com", {"title": "Acme", "text_excerpt": "Books for small shops and traders"}),
        SignalResult("careers", "browser", True, "https://acme.com/careers", {"job_count": jobs}),
        SignalResult("policy", "browser", True, "https://acme.com/terms", {"terms_says": ["Merchants own the records they enter."]}),
        SignalResult("hn", "http", True, None, {"stories_last_2y": 0}),
        SignalResult("github", "http", False, None, error="no GitHub link"),
    ]


async def collect(name, website):
    if name == "Broken Co":
        raise RuntimeError("site exploded")
    return website or f"https://{name.split()[0].lower()}.com", signals()


def run(sheet, collect=collect, **kw):
    return run_pipeline("test", sheet=sheet, collect=collect, **kw)


def sheet(*names):
    return MemorySheet([{"company": n, "website": ""} if isinstance(n, str) else {"company": n[0], "website": n[1]} for n in names])


def count(table):
    with db.connect() as c:
        return c.execute(select(func.count()).select_from(table)).scalar()


async def test_new_rows_become_verdicts():
    s = sheet(("Acme", "acme.com"), "Zeta")
    out = await run(s)
    assert (out["status"], out["succeeded"], out["failed"]) == ("done", 2, 0)
    for r in s.rows:
        assert r.values["status"] == "done" and r.values["fit"] and "[S1]" in r.values["evidence"]
    assert s.rows[0].values["website"] == "acme.com"  # what the person typed is left alone
    assert s.rows[1].values["website"] == "https://zeta.com"  # a missing one is filled in


async def test_rerun_does_nothing_twice_and_duplicates_nothing():
    s = sheet(("Acme", "acme.com"), "Zeta")
    await run(s)
    before = [dict(r.values) for r in s.rows]
    assert (await run(s))["processed"] == 0 and [r.values for r in s.rows] == before
    s.rows[0].values["status"] = "rerun"
    await run(s)
    assert count(db.companies) == 2 and count(db.verdicts) == 3 and len(s.rows) == 2
    assert s.rows[0].values["what_changed"] == "no material change"


async def test_one_broken_company_does_not_stop_the_rest_and_is_retried():
    s = sheet("Broken Co", ("Acme", "acme.com"))
    out = await run(s)
    assert (out["succeeded"], out["failed"]) == (1, 1) and s.rows[0].values["status"].startswith("error: RuntimeError")
    assert (await run(s))["processed"] == 1


async def test_row_added_while_the_run_is_busy_is_judged_in_the_same_run():
    s = sheet(("Acme", "acme.com"))

    async def slow(n, w):
        if n == "Acme":
            s.append("Late Co", "")
        return await collect(n, w)

    out = await run(s, slow)
    assert out["processed"] == 2 and s.rows[1].values["status"] == "done"


async def test_sorting_the_sheet_mid_run_does_not_mix_up_verdicts():
    s = sheet(("Acme", "acme.com"), ("Zeta", "zeta.in"))

    async def sorting(n, w):
        if n == "Acme":
            s.rows[0].values, s.rows[1].values = s.rows[1].values, s.rows[0].values
        return w, [SignalResult("knowledge", "http", True, None, {"summary": f"{n} is a company"}), *signals()[1:]]

    await run(s, sorting)
    for r in s.rows:
        assert f"“summary {r.company}" in r.values["evidence"].replace(":", "")


async def test_changing_the_company_in_a_finished_row_judges_it_again():
    s = sheet(("Acme", "acme.com"))
    await run(s)
    s.rows[0].values.update(company="Zeta", website="zeta.in")
    assert (await run(s))["processed"] == 1 and count(db.companies) == 2


async def test_copy_pasted_row_gets_its_own_id():
    s = sheet(("Acme", "acme.com"), "")
    await run(s)
    s.rows[1].values.update(s.rows[0].values, company="Zeta", website="zeta.in")
    await run(s)
    a, b = (r.values for r in s.rows)
    assert a["row_id"] != b["row_id"] and b["status"] == "done" and count(db.companies) == 2


async def test_same_company_twice_is_marked_and_freed_when_the_first_goes():
    s = sheet(("Acme", "https://acme.com"), ("Acme Inc", "www.acme.com/about"))
    await run(s)
    assert s.rows[1].values["status"] == "duplicate of row 2" and count(db.companies) == 1
    s.rows[0].values.update(dict.fromkeys(s.rows[0].values, ""))
    await run(s)
    assert s.rows[1].values["status"] == "done"


async def test_llm_outage_keeps_the_signals_and_the_next_run_finishes(monkeypatch):
    real = J.PROVIDERS["mock"]

    async def down(*a):
        raise J.RateLimited("429", 9999)

    monkeypatch.setitem(J.PROVIDERS, "mock", down)
    s = sheet(("Acme", "acme.com"))
    await run(s)
    assert s.rows[0].values["status"] == "pending_llm" and count(db.signals) == 6 and count(db.verdicts) == 0
    monkeypatch.setitem(J.PROVIDERS, "mock", real)
    await run(s)
    assert s.rows[0].values["status"] == "done"


async def test_two_runs_at_once_do_the_work_once():
    s = sheet(("Acme", "acme.com"))

    async def slow(n, w):
        await asyncio.sleep(0.2)
        return await collect(n, w)

    a, b = await asyncio.gather(run(s, slow), run(s, slow))
    assert sorted([a["status"], b["status"]]) == ["done", "skipped"] and count(db.verdicts) == 1


async def test_a_killed_run_does_not_block_the_next_one(monkeypatch):
    monkeypatch.setattr(db, "LEASE_SECONDS", -1)  # the dead runner's lease has run out
    db.take_lease("dead-runner")
    dead = db.start_run("schedule")
    monkeypatch.setattr(db, "LEASE_SECONDS", 180)
    s = sheet(("Acme", "acme.com"))
    s.rows[0].values["status"] = "running"
    assert (await run(s))["succeeded"] == 1
    assert next(r for r in db.list_runs() if r["id"] == dead)["status"] == "failed"


async def test_a_live_lease_cannot_be_stolen():
    assert db.take_lease("a") and not db.take_lease("b") and db.take_lease("a")
    db.drop_lease("b")
    assert not db.take_lease("b")
    db.drop_lease("a")
    assert db.take_lease("b")


async def test_a_hanging_site_times_out():
    async def hang():
        await asyncio.sleep(30)

    r = await guarded("homepage", "browser", hang, 0.05)
    assert not r.ok and "timed out" in r.error


async def test_run_cap_is_respected():
    assert (await run(sheet(*[f"Co{i}" for i in range(9)]), max_companies=7))["processed"] == 7


async def test_a_database_from_an_older_version_is_upgraded():
    with db.connect() as c:
        c.exec_driver_sql("ALTER TABLE verdicts DROP COLUMN rejected")
    db.reset_engine()
    assert (await run(sheet(("Acme", "acme.com"))))["succeeded"] == 1


@pytest.mark.parametrize("text", ["null \x00 byte", "lone \ud800 surrogate", "emoji 🏥 हिन्दी \u202ertl"])
async def test_odd_characters_on_a_page_do_not_break_the_row(text):
    async def odd(n, w):
        return "https://acme.com", [SignalResult("homepage", "browser", True, None, {"title": text, "text_excerpt": f"{text} hello"}), *signals()[2:]]

    s = sheet(("Acme", "acme.com"))
    await run(s, odd)
    assert s.rows[0].values["status"] == "done"


async def test_a_claimed_row_says_running_before_any_work_starts():
    s, seen = sheet(("Acme", "acme.com")), []

    async def look(n, w):
        seen.append(s.rows[0].values["status"])
        return await collect(n, w)

    await run(s, look)
    assert seen == ["running"]
