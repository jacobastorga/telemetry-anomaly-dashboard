"""Storage schema.

API requests and PostgreSQL statements share one `samples` table. Both are a
timestamp, an operation name, a duration and an error flag, and keeping them
together means the windowing and scoring code has a single input type.

Timestamps are epoch milliseconds in a BIGINT so SQLite (tests, local use) and
PostgreSQL behave the same.
"""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    Float,
    Index,
    Integer,
    String,
    UniqueConstraint,
    create_engine,
)
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from sqlalchemy.pool import StaticPool

# SQLite only autoincrements INTEGER primary keys, not BIGINT ones.
BigId = BigInteger().with_variant(Integer, "sqlite")


class Base(DeclarativeBase):
    pass


class Sample(Base):
    __tablename__ = "samples"

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(120))
    ts: Mapped[int] = mapped_column(BigInteger)
    operation: Mapped[str] = mapped_column(String(500))
    # Null for failed statements, which PostgreSQL logs without a duration.
    latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    is_error: Mapped[bool] = mapped_column(Boolean, default=False)

    __table_args__ = (Index("ix_samples_source_ts", "source", "ts"),)


class Window(Base):
    __tablename__ = "windows"

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(120))
    start: Mapped[int] = mapped_column(BigInteger)
    count: Mapped[int] = mapped_column(Integer)
    errors: Mapped[int] = mapped_column(Integer)
    p50: Mapped[float | None] = mapped_column(Float, nullable=True)
    p95: Mapped[float | None] = mapped_column(Float, nullable=True)
    p99: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Null while the source has no trained model.
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    driver: Mapped[str | None] = mapped_column(String(40), nullable=True)

    __table_args__ = (UniqueConstraint("source", "start", name="uq_windows_source_start"),)


class Incident(Base):
    __tablename__ = "incidents"

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(120), index=True)
    started: Mapped[int] = mapped_column(BigInteger)
    ended: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    peak_score: Mapped[float] = mapped_column(Float)
    driver: Mapped[str] = mapped_column(String(40))
    quiet_windows: Mapped[int] = mapped_column(Integer, default=0)
    acknowledged_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    acknowledged_at: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


def make_engine(url: str) -> Engine:
    if url in ("sqlite://", "sqlite:///:memory:"):
        # Every connection to an in-memory database is a new database, so the
        # pool has to hand out the same one.
        return create_engine(
            url, connect_args={"check_same_thread": False}, poolclass=StaticPool
        )
    if url.startswith("sqlite"):
        return create_engine(url, connect_args={"check_same_thread": False})
    if url.startswith("postgresql://"):
        url = url.replace("postgresql://", "postgresql+psycopg://", 1)
    return create_engine(url, pool_pre_ping=True)


def make_session_factory(engine: Engine) -> sessionmaker:
    Base.metadata.create_all(engine)
    return sessionmaker(engine, expire_on_commit=False)
