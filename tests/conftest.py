import os

import pytest

os.environ.setdefault("LLM_PROVIDERS", "mock")
os.environ.setdefault("API_KEY", "test-key")


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    from app import db
    from app.config import settings

    monkeypatch.setattr(settings, "database_url", f"sqlite:///{tmp_path}/test.db")
    monkeypatch.setattr(settings, "llm_providers", ["mock"])
    db.reset_engine()
    yield
    db.reset_engine()
