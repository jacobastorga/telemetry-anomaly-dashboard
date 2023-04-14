import asyncio
import os

import numpy as np
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from telemetry.api import create_app
from telemetry.config import Settings
from telemetry.db import Base, Incident, Window, make_engine
from telemetry.events import Broadcaster
from telemetry.models import ModelStore
from telemetry.service import IDLE_MS, NotEnoughData, Scorer
from telemetry.simulate import Fault, generate

WIDTH = 60_000
START = 1_760_000_040_000 - 1_760_000_040_000 % WIDTH
# Point this at a throwaway PostgreSQL database to run the same tests there.
DATABASE = os.environ.get("TEST_DATABASE_URL", "sqlite://")


@pytest.fixture
def settings(tmp_path):
    if DATABASE != "sqlite://":
        Base.metadata.drop_all(make_engine(DATABASE))
    return Settings(database_url=DATABASE, model_dir=str(tmp_path), min_train_windows=150)


@pytest.fixture
def app(settings):
    return create_app(settings, background=False)


@pytest.fixture
def scorer(app) -> Scorer:
    return app.state.scorer


def rows(traffic, source="api:shop"):
    return [
        {"source": source, "ts": int(t), "operation": "/x", "latency_ms": float(ms), "is_error": bool(e)}
        for t, ms, e in zip(traffic.ts, traffic.latency, traffic.is_error)
    ]


def closed(windows):
    """A clock reading at which `windows` windows have closed."""
    return START + windows * WIDTH + 5_000


def test_window_waits_for_the_grace_period(scorer):
    scorer.ingest(rows(generate(1, [], start_ms=START)))
    assert scorer.tick(START + WIDTH + 4_999) == 0
    assert scorer.tick(START + WIDTH + 5_000) == 1
    assert scorer.tick(START + WIDTH + 5_000) == 0


def test_silent_source_gets_empty_windows_then_retires(scorer):
    scorer.ingest(rows(generate(2, [], start_ms=START)))
    scorer.tick(closed(10))
    with scorer.sessions() as session:
        counts = session.scalars(select(Window.count).order_by(Window.start)).all()
    assert len(counts) == 10 and counts[5] == 0
    scorer.tick(closed(5000))
    assert scorer.tick(closed(9000)) == 0
    with scorer.sessions() as session:
        last = session.scalars(select(Window.start).order_by(Window.start.desc())).first()
    assert last <= START + 2 * WIDTH + IDLE_MS


def test_incident_life_cycle(scorer):
    traffic = generate(260, [Fault("errors", 220, 6, 1.4)], seed=3, start_ms=START)
    data = rows(traffic)
    split = START + 200 * WIDTH
    scorer.ingest([r for r in data if r["ts"] < split])
    scorer.tick(closed(200))
    scorer.train("api:shop")
    scorer.ingest([r for r in data if r["ts"] >= split])

    events = []
    scorer.listener = lambda kind, payload: events.append((kind, payload))
    for window in range(201, 261):
        scorer.tick(closed(window))

    with scorer.sessions() as session:
        matching = [
            i for i in session.scalars(select(Incident)) if i.driver == "errors"
        ]
    assert len(matching) == 1
    incident = matching[0]
    assert START + 220 * WIDTH <= incident.started <= START + 222 * WIDTH
    assert incident.ended is not None
    assert incident.ended >= START + 225 * WIDTH
    kinds = [p for k, p in events if k == "incident" and p["id"] == incident.id]
    assert kinds[0]["ended"] is None and kinds[-1]["ended"] == incident.ended


def test_scores_do_not_depend_on_tick_size(settings, tmp_path):
    traffic = generate(230, [Fault("latency", 210, 5, 1.0)], seed=4, start_ms=START)
    results = []
    for step in (1, 30):
        if DATABASE != "sqlite://":
            Base.metadata.drop_all(make_engine(DATABASE))
        scorer = create_app(settings, background=False).state.scorer
        scorer.store = ModelStore(tmp_path / str(step))
        scorer.ingest(rows(traffic))
        scorer.tick(closed(200))
        scorer.train("api:shop")
        for window in range(200 + step, 231, step):
            scorer.tick(closed(window))
        with scorer.sessions() as session:
            results.append(
                session.scalars(select(Window.score).order_by(Window.start)).all()[200:]
            )
    np.testing.assert_allclose(results[0], results[1], rtol=1e-4)


def test_training_backfills_scores_without_opening_incidents(scorer):
    traffic = generate(200, [Fault("latency", 150, 6, 1.4)], seed=5, start_ms=START)
    scorer.ingest(rows(traffic))
    scorer.tick(closed(200))
    assert scorer.train("api:shop") == 200
    with scorer.sessions() as session:
        assert session.scalars(select(Window).where(Window.score.is_(None))).all() == []
        assert session.scalars(select(Incident)).all() == []


def test_training_needs_enough_windows(scorer):
    scorer.ingest(rows(generate(5, [], start_ms=START)))
    scorer.tick(closed(5))
    with pytest.raises(NotEnoughData):
        scorer.train("api:shop")


def test_model_store_round_trip_and_version_check(tmp_path, monkeypatch):
    from telemetry import models
    from telemetry.detectors import Ensemble

    data = np.random.default_rng(0).normal(size=(80, 5))
    model = Ensemble().fit(data, epochs=2)
    ModelStore(tmp_path).put("api:a/b", model)
    loaded = ModelStore(tmp_path).get("api:a/b")
    np.testing.assert_allclose(loaded.score(data)[0], model.score(data)[0])
    monkeypatch.setattr(models, "FORMAT", "other")
    assert ModelStore(tmp_path).get("api:a/b") is None


def test_api_flow(app, scorer):
    with TestClient(app) as client:
        records = [
            {"ts": START + i, "route": "/a", "latency_ms": 5.0, "status": s}
            for i, s in enumerate((200, 404, 503))
        ]
        response = client.post("/api/ingest/requests", json={"service": "shop", "records": records})
        assert response.status_code == 202 and response.json() == {"accepted": 3}
        scorer.tick(closed(1))
        (source,) = client.get("/api/sources").json()
        assert source["source"] == "api:shop"
        assert source["trained"] is False
        assert source["latest"]["errors"] == 1
        (window,) = client.get("/api/windows", params={"source": "api:shop"}).json()
        assert window["count"] == 3 and window["score"] is None
        assert client.post("/api/train", params={"source": "api:shop"}).status_code == 409
        assert client.get("/api/health").json()["status"] == "ok"


def test_api_rejects_bad_input(app):
    with TestClient(app) as client:
        bad = {"ts": 1, "route": "/a", "latency_ms": -1, "status": 200}
        body = {"service": "shop", "records": [bad]}
        assert client.post("/api/ingest/requests", json=body).status_code == 422
        line = "2026-03-02 06:00:00 CST [7] a@b LOG:  duration: 1.0 ms  statement: select 1"
        assert client.post("/api/ingest/pglog", content=line).status_code == 422
        assert client.post("/api/incidents/99/ack", json={"user": "jo"}).status_code == 404


def test_pglog_ingest_and_first_acknowledgement_wins(app, scorer):
    line = "2026-03-02 06:00:00.5 UTC [7] a@shop LOG:  duration: 1.0 ms  statement: select 1"
    with scorer.sessions.begin() as session:
        session.add(Incident(source="pg:shop", started=1, peak_score=4.0, driver="p95", quiet_windows=0))
    with TestClient(app) as client:
        assert client.post("/api/ingest/pglog", content=line).json() == {"accepted": 1}
        (incident,) = client.get("/api/incidents").json()
        url = f"/api/incidents/{incident['id']}/ack"
        assert client.post(url, json={"user": "ana"}).json()["acknowledged_by"] == "ana"
        assert client.post(url, json={"user": "bo"}).json()["acknowledged_by"] == "ana"


def test_token_protects_writes(settings, monkeypatch):
    monkeypatch.setenv("INGEST_TOKEN", "s3cret")
    body = {"service": "shop", "records": []}
    with TestClient(create_app(settings, background=False)) as client:
        assert client.post("/api/ingest/requests", json=body).status_code == 401
        ok = client.post("/api/ingest/requests", json=body, headers={"Authorization": "Bearer s3cret"})
        assert ok.status_code == 202
        assert client.get("/api/sources").status_code == 200


def test_broadcaster_drops_oldest_for_slow_clients():
    async def scenario():
        broadcaster = Broadcaster(capacity=2)
        broadcaster.bind(asyncio.get_running_loop())
        stream = broadcaster.stream(heartbeat=0.01)
        assert (await anext(stream)).startswith("retry:")
        assert (await anext(stream)).startswith(":")
        for n in range(4):
            broadcaster.publish("window", {"n": n})
        await asyncio.sleep(0)
        received = [await anext(stream), await anext(stream)]
        assert '"n":2' in received[0] and '"n":3' in received[1]
        await stream.aclose()
        assert broadcaster.clients == 0

    asyncio.run(scenario())


def test_settings_validation(monkeypatch):
    monkeypatch.setenv("WINDOW_MS", "abc")
    with pytest.raises(ValueError, match="WINDOW_MS"):
        Settings.from_env()
    with pytest.raises(ValueError):
        Settings(open_threshold=1.0, close_threshold=2.0)
