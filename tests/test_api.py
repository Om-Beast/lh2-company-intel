import pytest
from fastapi.testclient import TestClient

from app import db, main
from app.main import app
from app.pipeline import run_pipeline
from app.sheets import MemorySheet
from tests.test_pipeline import collect

c = TestClient(app)


@pytest.fixture
def live(monkeypatch):
    s = MemorySheet([])
    monkeypatch.setattr(main, "open_sheet", lambda: s)
    monkeypatch.setattr(main, "_inline", lambda trigger: None)
    return s


async def test_pages_and_json_after_a_run():
    await run_pipeline("test", sheet=MemorySheet([{"company": "Acme <b>", "website": "acme.com"}]), collect=collect)
    assert c.get("/health").json()["ok"]
    assert c.get("/api/companies").json()[0]["key"] == "acme.com"
    d = c.get("/api/companies/acme.com").json()
    assert len(d["signals"]) == 6 and d["verdict"]["evidence"][0]["quote"]
    for path in ("/", "/company/acme.com", "/brief"):
        page = c.get(path).text
        assert "Acme &lt;b&gt;" in page and "Acme <b>" not in page  # sheet text is never trusted as HTML
    assert c.get("/api/runs").json()[0]["status"] == "done"
    assert c.get("/company/nope.com").status_code == 404


def test_pages_work_before_the_first_run():
    assert c.get("/").status_code == 200 and c.get("/brief").status_code == 200 and c.get("/api/live").json()["events"] == []


def test_starting_a_run_needs_the_key():
    for path in ("/api/run", "/api/hooks/sheet"):
        assert c.post(path).status_code == 401 and c.post(path, headers={"X-API-Key": "wrong"}).status_code == 401


async def test_visitor_can_add_a_company_and_follow_it(live):
    r = c.post("/api/submit", json={"company": "  Acme   Health ", "website": "acme.com"})
    assert r.status_code == 202 and live.rows[0].company == "Acme Health"
    rid = r.json()["row_id"]
    assert c.get(f"/track/{rid}").status_code == 200
    assert [x["stage"] for x in c.get(f"/api/track/{rid}").json()["events"]] == ["queued"]
    await run_pipeline("live_page", sheet=live, collect=collect)
    t = c.get(f"/api/track/{rid}").json()
    assert t["key"] == "acme.com" and [x["stage"] for x in t["events"]][-1] == "done"


def test_double_click_adds_one_row(live):
    a, b = (c.post("/api/submit", json={"company": "Acme"}).json()["row_id"] for _ in range(2))
    assert a == b and len(live.rows) == 1


def test_public_box_is_limited(live, monkeypatch):
    monkeypatch.setattr(main.settings, "submits_per_hour", 2)
    codes = [c.post("/api/submit", json={"company": f"Company {i}"}).status_code for i in range(3)]
    assert codes == [202, 202, 429]


@pytest.mark.parametrize("site", ["http://localhost:8000", "http://127.0.0.1", "http://169.254.169.254/latest", "10.0.0.5", "nonsense"])
def test_private_or_broken_addresses_are_refused(live, site):
    assert c.post("/api/submit", json={"company": "Acme", "website": site}).status_code == 422 and live.rows == []


def test_sheet_outage_gives_a_clear_message(monkeypatch):
    def down():
        raise RuntimeError("no credentials")

    monkeypatch.setattr(main, "open_sheet", down)
    r = c.post("/api/submit", json={"company": "Acme"})
    assert r.status_code == 503 and "Google Sheet" in r.json()["detail"] and db.recent_events() == []


async def test_a_company_that_is_already_judged_opens_at_once(live):
    await run_pipeline("test", sheet=MemorySheet([{"company": "Acme", "website": "acme.com"}]), collect=collect)
    assert c.post("/api/submit", json={"company": "acme"}).json() == {"key": "acme.com"}
    assert c.post("/api/submit", json={"company": "Acme Inc", "website": "https://www.acme.com/x"}).json() == {"key": "acme.com"}
    assert live.rows == []


async def test_following_a_duplicate_row_ends_instead_of_spinning(live):
    live.append("Acme", "acme.com")
    rid = c.post("/api/submit", json={"company": "Acme India", "website": "acme.com"}).json()["row_id"]
    await run_pipeline("live_page", sheet=live, collect=collect)
    assert c.get(f"/api/track/{rid}").json()["events"][-1]["stage"] == "duplicate"


def test_quote_is_shown_where_it_stands_in_the_page():
    from app.ui import in_context
    text = "Welcome. " * 30 + "We run 28 pathology labs of our own <in Pune>. " + "Thanks. " * 30
    out = in_context(text, "28 pathology labs")
    assert "<mark>28 pathology labs</mark>" in out and "&lt;in Pune&gt;" in out and out.startswith("…") and out.endswith("…")
    fields = "title: Acme\ntext_excerpt: We run 28 labs\nmentions_ai: False"
    assert in_context(fields, "run 28 labs") == "We <mark>run 28 labs</mark>"  # no field names or neighbours leak in


async def test_a_claim_cannot_close_the_script_tag(monkeypatch):
    from app import ui
    c = {"name": "</script><b>", "evidence": [{"claim": "</script>x", "quote": "q", "signal": "S1"}] * 2}
    monkeypatch.setattr(ui, "ranked", lambda comps: [])
    assert "</script>" in ui.xray_data([c])[0]["name"]
    monkeypatch.undo()
    full = {"key": "k", "website": None, "fit": "weak", "confidence": 0.1, "summary": "", "follow_up_question": "", "data_type": "none", **c}
    assert ui.dashboard([full], []).count("</script>") == 1


def test_fonts_are_served():
    assert c.get("/static/inter.woff2").status_code == 200
