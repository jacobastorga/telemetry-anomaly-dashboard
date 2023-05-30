# telemetry-anomaly-dashboard

Watches API latency and PostgreSQL statement logs, scores each time window for anomalies, and shows metrics and incidents in a live dashboard.

- `backend/`: FastAPI service that ingests data, trains one model per source, scores windows and tracks incidents.
- `frontend/`: React dashboard. Loads history over REST and follows live updates with server-sent events.

## Running it

With Docker:

    docker compose up --build

Without Docker (Python 3.11+, Node 20+). SQLite is used unless `DATABASE_URL` is set.

    cd backend
    python -m venv .venv && . .venv/bin/activate
    pip install -e ".[dev]"
    uvicorn telemetry.api:create_app --factory

    cd frontend
    npm install
    npm run dev

The dashboard is on http://localhost:5173. To get something to look at, send synthetic traffic from `backend/`:

    python -m telemetry.seed --history 400 --live

It loads 400 windows of history for three services, trains them, then keeps sending load with random faults. For a faster demo, start the service with `WINDOW_MS=2000 GRACE_MS=500 TICK_SECONDS=1` and pass `--window-ms 2000` to the seed script.

## Sending data

API requests:

    curl localhost:8000/api/ingest/requests -H 'Content-Type: application/json' -d '{
      "service": "checkout",
      "records": [{"ts": 1767225600000, "route": "/v1/orders", "latency_ms": 41.2, "status": 200}]
    }'

PostgreSQL logs, using these settings in `postgresql.conf`:

    log_min_duration_statement = 0
    log_line_prefix = '%m [%p] %u@%d '
    log_timezone = 'UTC'

    curl localhost:8000/api/ingest/pglog -H 'Content-Type: text/plain' --data-binary @postgresql.log

Each request is parsed on its own. If you ship a log in pieces, cut it at a line that starts with a timestamp. Do not send the log of the database that this service writes to, since every ingest would create more log lines.

A source needs 200 closed windows before it can be trained: `curl -X POST 'localhost:8000/api/train?source=api:checkout'`. Retrain after a change that shifts normal behaviour for good.

## How detection works

1. Samples are grouped into windows (60 s by default). Empty windows are kept, because a service that goes quiet is worth knowing about.
2. Each window becomes five signals: log p50, log p95, the p99/p50 ratio, a variance-stabilised error rate, and log request count.
3. Each signal is compared with the median and MAD of the previous 120 windows.
4. Three detectors look at the result: the largest harmful deviation, an isolation forest, and a small PyTorch autoencoder over the last six windows.
5. Detector outputs are converted to a surprise value, `-log10` of how often normal data scores that high, and averaged with fixed weights.
6. A score of 3 opens an incident. Three windows in a row below 1.5 close it.

`python -m telemetry.evaluation --seeds 5` measures this on simulated traffic with labelled faults (slow responses, error bursts, traffic drops, lock contention). Means over five seeds, 1200 test windows each:

| Precision | Recall | F1 | ROC-AUC | PR-AUC | Faults caught |
|---|---|---|---|---|---|
| 0.96 | 0.89 | 0.93 | 0.99 | 0.97 | 97.5% |

The simulator is simpler than real traffic, so read these as a regression check and not as expected field performance.

## Configuration

| Variable | Default | |
|---|---|---|
| `DATABASE_URL` | `sqlite:///telemetry.db` | `postgresql://user:pass@host/db` |
| `MODEL_DIR` | `models` | Holds pickled models, so keep it private |
| `WINDOW_MS` | 60000 | Do not change on an existing database |
| `GRACE_MS` | 5000 | Wait after a window closes. Later samples are stored but not counted |
| `BASELINE_WINDOWS` | 120 | |
| `OPEN_THRESHOLD`, `CLOSE_THRESHOLD`, `CLOSE_AFTER` | 3.0, 1.5, 3 | Incident rules |
| `INGEST_TOKEN` | unset | When set, ingest and train need `Authorization: Bearer <token>` |

## Tests

    cd backend && pytest
    cd frontend && npm test

Service tests run on in-memory SQLite. Set `TEST_DATABASE_URL` to an empty PostgreSQL database to run them there. The tables are dropped first.

## Limits

- Run one worker. The scoring loop and event stream live in the web process.
- Raw samples are never deleted. Add a retention job before sending real volume.
- Read endpoints have no authentication. Put the service behind a proxy that does.
