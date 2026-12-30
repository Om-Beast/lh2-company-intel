"""Tests run on SQLite by default, and on real Postgres when TEST_DATABASE_URL is set (CI does both)."""

import os

import pytest

os.environ["LLM_CHAIN"] = "mock"
os.environ["API_KEY"] = "test-key"


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    from app import db
    from app.config import settings

    monkeypatch.setattr(settings, "database_url", os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{tmp_path}/test.db")
    monkeypatch.setattr(settings, "llm_chain", ["mock"])
    db.reset_engine()
    if os.environ.get("TEST_DATABASE_URL"):
        db.metadata.drop_all(db.get_engine())
        db.reset_engine()
    yield
    db.reset_engine()
