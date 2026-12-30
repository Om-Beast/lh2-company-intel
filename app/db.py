"""Postgres (Neon) in production, SQLite for local runs and tests. Same code for both."""

from __future__ import annotations

import contextlib
import time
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
    inspect,
    select,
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
    Column("data_type", String(60)),
    Column("evidence", JSON),
    Column("counter_evidence", JSON),
    Column("gaps", JSON),
    Column("rejected", JSON),  # claims the code refused, with the reason
    Column("cap_reason", Text),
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

# What the live page shows while a company is being worked on.
events = Table(
    "events",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("run_id", Integer, index=True),
    Column("row_id", String(40), index=True),
    Column("company", String(255)),
    Column("stage", String(40), nullable=False),
    Column("ok", Boolean, default=True),
    Column("detail", Text),
    Column("at", DateTime(timezone=True), default=utcnow),
)

submissions = Table(
    "submissions",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("row_id", String(40), nullable=False),
    Column("company", String(255), nullable=False),
    Column("at", Float, nullable=False),
)

leases = Table(
    "leases",
    metadata,
    Column("name", String(40), primary_key=True),
    Column("owner", String(40), nullable=False),
    Column("expires_at", Float, nullable=False),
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
            kwargs["connect_args"] = {"check_same_thread": False, "timeout": 15}
        else:
            # Neon's default URL goes through a transaction pooler, where prepared statements can go missing.
            kwargs["connect_args"] = {"prepare_threshold": None}
        _engine = create_engine(url, **kwargs)
        _engine_url = url
        metadata.create_all(_engine)
        _add_missing_columns(_engine)
    return _engine


def _add_missing_columns(engine: Engine) -> None:
    """create_all never touches an existing table. New columns here are always nullable, so adding them is safe."""
    have = inspect(engine)
    for table in metadata.sorted_tables:
        names = {c["name"] for c in have.get_columns(table.name)}
        for col in table.columns:
            if col.name not in names:
                with engine.begin() as conn:
                    conn.exec_driver_sql(f"ALTER TABLE {table.name} ADD COLUMN {col.name} {col.type.compile(engine.dialect)}")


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


# ---------- one run at a time ----------
# A lease row, not pg_advisory_lock. An advisory lock belongs to a session, but a pooler hands out a
# different session per transaction, and Neon ends sessions that sit idle in a transaction for 5 minutes.
# A lease also frees itself if the runner dies.

LEASE_SECONDS = 180


def take_lease(owner: str, name: str = "pipeline") -> bool:
    """Take or renew the lease. False if someone else holds a live one."""
    now = time.time()
    with connect() as conn:
        stmt = _insert(conn, leases).values(name=name, owner=owner, expires_at=now + LEASE_SECONDS)
        conn.execute(stmt.on_conflict_do_update(
            index_elements=["name"], set_={"owner": owner, "expires_at": now + LEASE_SECONDS},
            where=(leases.c.expires_at < now) | (leases.c.owner == owner)))
        return conn.execute(select(leases.c.owner).where(leases.c.name == name)).scalar() == owner


def drop_lease(owner: str, name: str = "pipeline") -> None:
    with connect() as conn:
        conn.execute(leases.delete().where(leases.c.name == name, leases.c.owner == owner))


def close_dead_runs(keep: int) -> None:
    """Runs still marked running although we hold the lease were killed midway."""
    with connect() as conn:
        conn.execute(update(runs).where(runs.c.status == "running", runs.c.id != keep)
                     .values(status="failed", finished_at=utcnow(), notes=["runner stopped before finishing"]))


# ---------- live progress and public submissions ----------


def emit(run_id: int | None, row_id: str, company: str, stage: str, detail: str = "", ok: bool = True) -> None:
    with connect() as conn:
        conn.execute(events.insert().values(run_id=run_id, row_id=row_id, company=company, stage=stage, detail=detail[:300], ok=ok))


def row_events(row_id: str) -> list[dict]:
    with connect() as conn:
        return [dict(r) for r in conn.execute(select(events).where(events.c.row_id == row_id).order_by(events.c.id)).mappings()]


def recent_events(limit: int = 14) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(select(events).order_by(events.c.id.desc()).limit(limit)).mappings()
        return [dict(r) for r in rows]


def submissions_since(ts: float) -> list[dict]:
    with connect() as conn:
        return [dict(r) for r in conn.execute(select(submissions).where(submissions.c.at > ts)).mappings()]


def add_submission(row_id: str, company: str) -> None:
    with connect() as conn:
        conn.execute(submissions.insert().values(row_id=row_id, company=company, at=time.time()))


def key_for_row(row_id: str) -> str | None:
    with connect() as conn:
        return conn.execute(select(companies.c.key).where(companies.c.sheet_row_id == row_id)).scalar()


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


def previous_fit(conn: Connection, company_id: int, before_run: int) -> str | None:
    return conn.execute(
        select(verdicts.c.fit).where(verdicts.c.company_id == company_id, verdicts.c.run_id < before_run)
        .order_by(verdicts.c.id.desc()).limit(1)
    ).scalar()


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
                   verdicts.c.scores, verdicts.c.changes, verdicts.c.data_type, verdicts.c.evidence,
                   verdicts.c.counter_evidence, verdicts.c.rejected, verdicts.c.model)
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


def find_judged(name: str, domain: str | None) -> str | None:
    """Key of a company that already has a verdict, by domain if given, else by exact name."""
    match = companies.c.key == domain if domain else func.lower(companies.c.name) == name.lower()
    with connect() as conn:
        return conn.execute(select(companies.c.key).join(verdicts, verdicts.c.company_id == companies.c.id).where(match).limit(1)).scalar()
