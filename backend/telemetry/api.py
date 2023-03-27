"""HTTP API."""

from __future__ import annotations

import asyncio
import logging
import os
import secrets
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text

from .config import Settings
from .db import Incident, Window, make_engine, make_session_factory
from .events import Broadcaster
from .models import ModelStore
from .pglog import parse_log
from .service import NotEnoughData, Scorer, incident_payload, window_payload

log = logging.getLogger(__name__)

MAX_LOG_BYTES = 20_000_000


class RequestRecord(BaseModel):
    ts: int = Field(gt=0, description="Epoch milliseconds")
    route: str = Field(min_length=1, max_length=500)
    latency_ms: float = Field(ge=0, le=3_600_000, allow_inf_nan=False)
    status: int = Field(ge=100, le=599)


class RequestBatch(BaseModel):
    service: str = Field(min_length=1, max_length=100, pattern=r"^[\w.\-/]+$")
    records: list[RequestRecord] = Field(max_length=50_000)


class Acknowledgement(BaseModel):
    user: str = Field(min_length=1, max_length=120)


def create_app(settings: Settings | None = None, background: bool = True) -> FastAPI:
    settings = settings or Settings.from_env()
    sessions = make_session_factory(make_engine(settings.database_url))
    broadcaster = Broadcaster()
    scorer = Scorer(sessions, ModelStore(settings.model_dir), settings, broadcaster.publish)
    token = os.environ.get("INGEST_TOKEN")

    async def loop() -> None:
        while True:
            try:
                await asyncio.to_thread(scorer.tick, int(time.time() * 1000))
            except Exception:
                log.exception("tick failed")
            await asyncio.sleep(settings.tick_seconds)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        broadcaster.bind(asyncio.get_running_loop())
        task = asyncio.create_task(loop()) if background else None
        yield
        if task is not None:
            task.cancel()

    app = FastAPI(title="Telemetry anomaly service", lifespan=lifespan)
    app.state.scorer = scorer

    def authorize(authorization: Annotated[str | None, Header()] = None) -> None:
        if token and not secrets.compare_digest(
            (authorization or "").encode(), f"Bearer {token}".encode()
        ):
            raise HTTPException(401, "missing or invalid token")

    @app.get("/api/health")
    def health() -> dict:
        with sessions() as session:
            session.execute(text("SELECT 1"))
        return {"status": "ok", "stream_clients": broadcaster.clients}

    @app.post("/api/ingest/requests", status_code=202, dependencies=[Depends(authorize)])
    def ingest_requests(batch: RequestBatch) -> dict:
        accepted = scorer.ingest(
            [
                {
                    "source": f"api:{batch.service}",
                    "ts": r.ts,
                    "operation": r.route,
                    "latency_ms": r.latency_ms,
                    # 4xx is the caller's mistake and says nothing about health.
                    "is_error": r.status >= 500,
                }
                for r in batch.records
            ]
        )
        return {"accepted": accepted}

    @app.post("/api/ingest/pglog", status_code=202, dependencies=[Depends(authorize)])
    async def ingest_pglog(request: Request) -> dict:
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > MAX_LOG_BYTES:
                raise HTTPException(413, f"send at most {MAX_LOG_BYTES} bytes per request")
        content = body.decode("utf-8", errors="replace")

        def work() -> int:
            return scorer.ingest(
                [
                    {
                        "source": f"pg:{s.database}",
                        "ts": s.ts_ms,
                        "operation": s.fingerprint,
                        "latency_ms": s.duration_ms,
                        "is_error": s.is_error,
                    }
                    for s in parse_log(content.splitlines())
                ]
            )

        try:
            return {"accepted": await asyncio.to_thread(work)}
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/api/sources")
    def sources() -> list[dict]:
        with sessions() as session:
            latest = (
                select(Window.source, func.max(Window.start).label("start"),
                       func.count().label("windows"))
                .group_by(Window.source)
                .subquery()
            )
            rows = session.execute(
                select(Window, latest.c.windows)
                .join(latest, (Window.source == latest.c.source) & (Window.start == latest.c.start))
                .order_by(Window.source)
            ).all()
            open_sources = set(
                session.scalars(select(Incident.source).where(Incident.ended.is_(None)))
            )
        return [
            {
                "source": w.source,
                "windows": count,
                "trained": scorer.store.get(w.source) is not None,
                "open_incident": w.source in open_sources,
                "latest": window_payload(w),
            }
            for w, count in rows
        ]

    @app.get("/api/windows")
    def windows(source: str, limit: Annotated[int, Query(ge=1, le=5000)] = 180) -> list[dict]:
        with sessions() as session:
            rows = session.scalars(
                select(Window)
                .where(Window.source == source)
                .order_by(Window.start.desc())
                .limit(limit)
            ).all()
        return [window_payload(w) for w in reversed(rows)]

    @app.get("/api/incidents")
    def incidents(
        source: str | None = None,
        open_only: bool = False,
        limit: Annotated[int, Query(ge=1, le=500)] = 50,
    ) -> list[dict]:
        query = select(Incident).order_by(Incident.started.desc(), Incident.id.desc()).limit(limit)
        if source is not None:
            query = query.where(Incident.source == source)
        if open_only:
            query = query.where(Incident.ended.is_(None))
        with sessions() as session:
            return [incident_payload(i) for i in session.scalars(query)]

    @app.post("/api/incidents/{incident_id}/ack")
    def acknowledge(incident_id: int, body: Acknowledgement) -> dict:
        with sessions.begin() as session:
            incident = session.get(Incident, incident_id)
            if incident is None:
                raise HTTPException(404, "no such incident")
            if incident.acknowledged_by is None:
                # The first person to acknowledge owns it.
                incident.acknowledged_by = body.user
                incident.acknowledged_at = int(time.time() * 1000)
            payload = incident_payload(incident)
        broadcaster.publish("incident", payload)
        return payload

    @app.post("/api/train", dependencies=[Depends(authorize)])
    def train(source: str) -> dict:
        try:
            return {"source": source, "windows": scorer.train(source)}
        except NotEnoughData as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/api/stream")
    def stream() -> StreamingResponse:
        return StreamingResponse(
            broadcaster.stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return app
