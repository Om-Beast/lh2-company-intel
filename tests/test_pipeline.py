"""End-to-end pipeline tests with an in-memory Sheet, SQLite and the mock LLM. No network."""

from sqlalchemy import func, select

from app import db
from app.pipeline import run_pipeline
from app.sheets import MemorySheet
from app.signals.base import SignalResult


def ok_signals(source_data=None):
    d = source_data or {}
    return [
        SignalResult("knowledge", "http", True, "https://en.wikipedia.org/x", {"summary": "a fintech company"}),
        SignalResult("homepage", "browser", True, "https://acme.com", {"title": "Acme", **d}),
        SignalResult("careers", "browser", True, "https://acme.com/careers", {"job_count": d.get("jobs", 5)}),
        SignalResult("news", "http", True, "https://news.google.com", {"headlines": [{"title": "Acme raises"}]}),
        SignalResult("hn", "http", True, None, {"stories_last_2y": 0}),
        SignalResult("github", "http", False, None, error="no GitHub link"),
    ]


async def fake_collect(name, website):
    if name == "Broken Co":
        raise RuntimeError("site exploded")
    return website or "https://acme.com", ok_signals()


def count(table):
    with db.connect() as c:
        return c.execute(select(func.count()).select_from(table)).scalar()


async def test_new_rows_become_verdicts_and_get_row_ids():
    sheet = MemorySheet([{"company": "Acme", "website": "acme.com"}, {"company": "Zeta", "website": "zeta.in"}])
    out = await run_pipeline("test", sheet=sheet, collect=fake_collect)
    assert out["status"] == "done" and out["succeeded"] == 2
    for r in sheet.rows:
        assert r.values["status"] == "done"
        assert r.values["fit"] in {"strong", "moderate", "weak", "unknown"}
        assert r.values["row_id"]
        assert "[S" in r.values["evidence"]


async def test_rerun_does_not_duplicate_and_skips_finished_rows():
    sheet = MemorySheet([{"company": "Acme", "website": "acme.com"}])
    await run_pipeline("test", sheet=sheet, collect=fake_collect)
    row_id = sheet.rows[0].values["row_id"]
    second = await run_pipeline("test", sheet=sheet, collect=fake_collect)
    assert second["processed"] == 0  # done rows are not reprocessed until RECHECK_DAYS
    sheet.rows[0].values["status"] = "rerun"
    await run_pipeline("test", sheet=sheet, collect=fake_collect)
    assert count(db.companies) == 1
    assert len(sheet.rows) == 1 and sheet.rows[0].values["row_id"] == row_id
    assert count(db.verdicts) == 2  # history kept: one verdict per run
    assert "no material change" in sheet.rows[0].values["what_changed"]


async def test_one_bad_company_does_not_stop_the_run():
    sheet = MemorySheet([{"company": "Broken Co", "website": "broken.co"}, {"company": "Acme", "website": "acme.com"}])
    out = await run_pipeline("test", sheet=sheet, collect=fake_collect)
    assert out["status"] == "done" and out["failed"] == 1 and out["succeeded"] == 1
    assert sheet.rows[0].values["status"].startswith("error: RuntimeError")
    assert sheet.rows[1].values["status"] == "done"


async def test_same_company_twice_is_flagged_as_duplicate():
    sheet = MemorySheet([{"company": "Acme", "website": "https://acme.com"}, {"company": "Acme Inc", "website": "www.acme.com"}])
    await run_pipeline("test", sheet=sheet, collect=fake_collect)
    assert sheet.rows[1].values["status"] == "duplicate of row 2"
    assert count(db.companies) == 1


async def test_llm_outage_marks_pending_and_keeps_signals(monkeypatch):
    from app import judge as J

    async def down(*a, **k):
        raise J.RateLimited("429")

    monkeypatch.setitem(J.PROVIDERS, "mock", down)
    sheet = MemorySheet([{"company": "Acme", "website": "acme.com"}])
    await run_pipeline("test", sheet=sheet, collect=fake_collect)
    assert sheet.rows[0].values["status"] == "pending_llm"
    assert count(db.signals) == 6 and count(db.verdicts) == 0


async def test_blank_rows_and_rows_without_company_are_ignored():
    sheet = MemorySheet([{"company": "", "website": "acme.com"}, {"company": "Acme", "website": ""}])
    out = await run_pipeline("test", sheet=sheet, collect=fake_collect)
    assert out["processed"] == 1
    assert sheet.rows[1].values["website"] == "https://acme.com"  # resolved website written back
