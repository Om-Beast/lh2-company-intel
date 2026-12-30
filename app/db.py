"""Postgres (Neon) in production, SQLite for local runs and tests. Same code for both."""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    create_engine,
    func,
    select,
    text,
    update,
)
from sqlalchemy.engine import Connection, Engine

metadata = MetaData()


def utcnow() -> datetime:
    return datetime.now(UTC)


companies = Table(
    "companies",
    metadata,
    Column("id", Integer, primary_key=True),
    # Normalized domain ("acme.com") is the identity. Companies with no website get "name:<slug>".
    Column("key", String(255), nullable=False, unique=True),
    Column("name", String(255), nullable=False),
    Column("website", String(500)),
    Column("sheet_row_id", String(40)),
    Column("created_at", DateTime(timezone=True), default=utcnow),
    Column("updated_at", DateTime(timezone=True), default=utcnow, onupdate=utcnow),
)

runs = Table(
    "runs",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("trigger", String(40), nullable=False),  # schedule | api | sheet_edit | manual | eval
    Column("status", String(20), nullable=False, default="running"),  # running | done | failed | skipped
    Column("started_at", DateTime(timezone=True), default=utcnow),
    Column("finished_at", DateTime(timezone=True)),
    Column("processed", Integer, default=0),
    Column("succeeded", Integer, default=0),
    Column("failed", Integer, default=0),
    Column("llm_calls", Integer, default=0),
    Column("llm_tokens", Integer, default=0),
    Column("notes", JSON, default=list),
)

signals = Table(
    "signals",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("company_id", Integer, ForeignKey("companies.id"), nullable=False),
    Column("run_id", Integer, ForeignKey("runs.id"), nullable=False),
    Column("source", String(40), nullable=False),
    Column("method", String(20), nullable=False),  # browser | http
    Column("ok", Boolean, nullable=False),
    Column("url", Text),
    Column("data", JSON),
    Column("error", Text),
    Column("duration_ms", Integer),
    Column("fetched_at", DateTime(timezone=True), default=utcnow),
    UniqueConstraint("company_id", "run_id", "source", name="uq_signal_per_run"),
)

verdicts = Table(
    "verdicts",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("company_id", Integer, ForeignKey("companies.id"), nullable=False),
    Column("run_id", Integer, ForeignKey("runs.id"), nullable=False),
    Column("fit", String(20), nullable=False),
    Column("confidence", Float, nullable=False),
    Column("llm_confidence", Float),
    Column("confidence_cap", Float),
    Column("summary", Text),
    Column("data_assets", JSON),
    Column("evidence", JSON),
    Column("counter_evidence", JSON),
    Column("risks", JSON),
    Column("follow_up_question", Text),
    Column("contact_role", String(120)),
    Column("scores", JSON),
    Column("changes", JSON),
    Column("model", String(120)),
    Column("prompt_version", String(20)),
    Column("created_at", DateTime(timezone=True), default=utcnow),
    UniqueConstraint("company_id", "run_id", name="uq_verdict_per_run"),
)

_engine: Engine | None = None
_engine_url: str | None = None


def get_engine(url: str | None = None) -> Engine:
    global _engine, _engine_url
    from app.config import settings

    url = url or settings.database_url
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://") :]
    if _engine is None or _engine_url != url:
        kwargs: dict[str, Any] = {"pool_pre_ping": True}
        if url.startswith("sqlite"):
            kwargs["connect_args"] = {"check_same_thread": False}
        _engine = create_engine(url, **kwargs)
        _engine_url = url
        metadata.create_all(_engine)
    return _engine


def reset_engine() -> None:
    global _engine, _engine_url
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _engine_url = None


@contextlib.contextmanager
def connect() -> Iterator[Connection]:
    with get_engine().begin() as conn:
        yield conn


def _insert(conn: Connection, table: Table):
    if conn.dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    return insert(table)


# ---------- locking: two runs must never process the same rows at once ----------

LOCK_ID = 774211


@contextlib.contextmanager
def run_lock() -> Iterator[bool]:
    """Postgres advisory lock. Yields False if another run holds it. SQLite: always True."""
    engine = get_engine()
    if engine.dialect.name != "postgresql":
        yield True
        return
    with engine.connect() as conn:
        got = conn.execute(text("SELECT pg_try_advisory_lock(:id)"), {"id": LOCK_ID}).scalar()
        try:
            yield bool(got)
        finally:
            if got:
                conn.execute(text("SELECT pg_advisory_unlock(:id)"), {"id": LOCK_ID})
                conn.commit()


# ---------- writes ----------


def upsert_company(conn: Connection, key: str, name: str, website: str | None, row_id: str | None) -> int:
    stmt = _insert(conn, companies).values(key=key, name=name, website=website, sheet_row_id=row_id)
    stmt = stmt.on_conflict_do_update(
        index_elements=["key"],
        set_={"name": name, "website": website, "sheet_row_id": row_id, "updated_at": utcnow()},
    )
    conn.execute(stmt)
    return conn.execute(select(companies.c.id).where(companies.c.key == key)).scalar_one()


def start_run(trigger: str) -> int:
    with connect() as conn:
        return conn.execute(runs.insert().values(trigger=trigger, status="running", notes=[])).inserted_primary_key[0]


def finish_run(run_id: int, status: str, **counts: Any) -> None:
    with connect() as conn:
        conn.execute(update(runs).where(runs.c.id == run_id).values(status=status, finished_at=utcnow(), **counts))


def save_signals(conn: Connection, company_id: int, run_id: int, results: list[dict]) -> None:
    for r in results:
        stmt = _insert(conn, signals).values(company_id=company_id, run_id=run_id, **r)
        stmt = stmt.on_conflict_do_update(
            index_elements=["company_id", "run_id", "source"],
            set_={k: r[k] for k in ("ok", "url", "data", "error", "duration_ms", "method")},
        )
        conn.execute(stmt)


def save_verdict(conn: Connection, company_id: int, run_id: int, v: dict) -> None:
    stmt = _insert(conn, verdicts).values(company_id=company_id, run_id=run_id, **v)
    stmt = stmt.on_conflict_do_update(index_elements=["company_id", "run_id"], set_=v)
    conn.execute(stmt)


# ---------- reads ----------


def previous_signals(conn: Connection, company_id: int, before_run: int) -> dict[str, dict]:
    """Signals from the last earlier run of this company, keyed by source."""
    last_run = conn.execute(
        select(func.max(signals.c.run_id)).where(signals.c.company_id == company_id, signals.c.run_id < before_run)
    ).scalar()
    if last_run is None:
        return {}
    rows = conn.execute(
        select(signals).where(signals.c.company_id == company_id, signals.c.run_id == last_run)
    ).mappings()
    return {r["source"]: dict(r) for r in rows}


def latest_verdicts() -> list[dict]:
    with connect() as conn:
        sub = (
            select(verdicts.c.company_id, func.max(verdicts.c.id).label("vid"))
            .group_by(verdicts.c.company_id)
            .subquery()
        )
        q = (
            select(companies, verdicts.c.fit, verdicts.c.confidence, verdicts.c.summary, verdicts.c.created_at.label("judged_at"),
                   verdicts.c.data_assets, verdicts.c.follow_up_question, verdicts.c.contact_role, verdicts.c.run_id,
                   verdicts.c.scores, verdicts.c.changes)
            .join(sub, sub.c.company_id == companies.c.id)
            .join(verdicts, verdicts.c.id == sub.c.vid)
            .order_by(verdicts.c.confidence.desc())
        )
        return [dict(r) for r in conn.execute(q).mappings()]


def company_detail(key: str) -> dict | None:
    with connect() as conn:
        c = conn.execute(select(companies).where(companies.c.key == key)).mappings().first()
        if not c:
            return None
        v = conn.execute(
            select(verdicts).where(verdicts.c.company_id == c["id"]).order_by(verdicts.c.id.desc()).limit(1)
        ).mappings().first()
        sig = []
        if v:
            sig = [
                dict(r)
                for r in conn.execute(
                    select(signals).where(signals.c.company_id == c["id"], signals.c.run_id == v["run_id"])
                ).mappings()
            ]
        history = [
            dict(r)
            for r in conn.execute(
                select(verdicts.c.run_id, verdicts.c.fit, verdicts.c.confidence, verdicts.c.created_at)
                .where(verdicts.c.company_id == c["id"])
                .order_by(verdicts.c.id.desc())
                .limit(20)
            ).mappings()
        ]
        return {"company": dict(c), "verdict": dict(v) if v else None, "signals": sig, "history": history}


def list_runs(limit: int = 30) -> list[dict]:
    with connect() as conn:
        return [dict(r) for r in conn.execute(select(runs).order_by(runs.c.id.desc()).limit(limit)).mappings()]


def run_detail(run_id: int) -> dict | None:
    with connect() as conn:
        r = conn.execute(select(runs).where(runs.c.id == run_id)).mappings().first()
        if not r:
            return None
        rows = conn.execute(
            select(companies.c.name, companies.c.key, signals.c.source, signals.c.method, signals.c.ok,
                   signals.c.error, signals.c.duration_ms)
            .join(companies, companies.c.id == signals.c.company_id)
            .where(signals.c.run_id == run_id)
            .order_by(companies.c.name, signals.c.source)
        ).mappings()
        return {"run": dict(r), "signals": [dict(x) for x in rows]}


def last_run_started_at() -> datetime | None:
    with connect() as conn:
        return conn.execute(select(func.max(runs.c.started_at))).scalar()


def signal_health(limit_runs: int = 20) -> dict[str, dict[str, int]]:
    """Per source: how many of the recent signals succeeded."""
    with connect() as conn:
        recent = select(runs.c.id).order_by(runs.c.id.desc()).limit(limit_runs).subquery()
        q = (
            select(signals.c.source, signals.c.ok, func.count().label("n"))
            .where(signals.c.run_id.in_(select(recent.c.id)))
            .group_by(signals.c.source, signals.c.ok)
        )
        out: dict[str, dict[str, int]] = {}
        for r in conn.execute(q).mappings():
            d = out.setdefault(r["source"], {"ok": 0, "total": 0})
            d["total"] += r["n"]
            if r["ok"]:
                d["ok"] += r["n"]
        return out
