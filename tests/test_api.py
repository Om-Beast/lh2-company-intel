from fastapi.testclient import TestClient

from app.main import app
from app.pipeline import run_pipeline
from app.sheets import MemorySheet
from tests.test_pipeline import fake_collect


async def test_dashboard_and_api_show_verdicts():
    await run_pipeline("test", sheet=MemorySheet([{"company": "Acme", "website": "acme.com"}]), collect=fake_collect)
    c = TestClient(app)
    assert c.get("/health").json()["ok"] is True
    comps = c.get("/api/companies").json()
    assert comps[0]["key"] == "acme.com"
    detail = c.get("/api/companies/acme.com").json()
    assert len(detail["signals"]) == 6 and detail["verdict"]["fit"]
    assert "Acme" in c.get("/").text and "Acme" in c.get("/company/acme.com").text
    assert c.get("/api/runs").json()[0]["status"] == "done"
    assert "Call list" in c.get("/brief").text


def test_run_endpoint_needs_key():
    c = TestClient(app)
    assert c.post("/api/run").status_code == 401
    assert c.post("/api/run", headers={"X-API-Key": "wrong"}).status_code == 401
