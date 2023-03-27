"""Fill a running service with synthetic history, train it, then send live load.

    python -m telemetry.seed --url http://localhost:8000 --history 400 --live
"""

from __future__ import annotations

import argparse
import json
import os
import time
import urllib.error
import urllib.request

import numpy as np

from .simulate import generate, make_faults

SERVICES = {"checkout": (90.0, 48.0), "search": (140.0, 22.0), "billing": (50.0, 110.0)}
ROUTES = ("/v1/items", "/v1/orders", "/v1/session")


def call(url: str, body: object | None = None) -> object:
    headers = {"Content-Type": "application/json"}
    if os.environ.get("INGEST_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['INGEST_TOKEN']}"
    data = json.dumps(body if body is not None else {}).encode()
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    with urllib.request.urlopen(request, timeout=300) as response:
        return json.load(response)


def send(url: str, service: str, traffic, until: int | None = None) -> None:
    records = [
        {"ts": int(t), "route": ROUTES[i % 3], "latency_ms": round(float(ms), 3),
         "status": 503 if bad else 200}
        for i, (t, ms, bad) in enumerate(zip(traffic.ts, traffic.latency, traffic.is_error))
        if until is None or t < until
    ]
    for i in range(0, len(records), 20_000):
        call(f"{url}/api/ingest/requests", {"service": service, "records": records[i : i + 20_000]})


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://localhost:8000")
    parser.add_argument("--history", type=int, default=400, help="windows of history")
    parser.add_argument("--window-ms", type=int, default=60_000, help="must match the service")
    parser.add_argument("--live", action="store_true", help="keep sending, with random faults")
    args = parser.parse_args()
    width = args.window_ms

    now = int(time.time() * 1000)
    start = now - now % width - args.history * width
    for i, (name, (rate, base)) in enumerate(SERVICES.items()):
        send(args.url, name, generate(args.history, [], i, start, width, rate, base))
        print(f"sent {args.history} windows for {name}")

    for name in SERVICES:
        source = f"api:{name}"
        for _ in range(60):
            try:
                print("trained", call(f"{args.url}/api/train?source={source}"))
                break
            except urllib.error.HTTPError as exc:
                if exc.code != 409:
                    raise
                time.sleep(2)  # The scorer has not caught up with the history yet.
        else:
            raise SystemExit(f"{source} never collected enough windows to train")

    if not args.live:
        return
    rng = np.random.default_rng()
    cursor = start + args.history * width
    schedule = {
        name: {f.start + i: f for f in make_faults(rng, 2000, 24, 4) for i in range(f.length)}
        for name in SERVICES
    }
    step = 0
    while True:
        time.sleep(max(0.0, (cursor + width) / 1000 - time.time()))
        for i, (name, (rate, base)) in enumerate(SERVICES.items()):
            fault = schedule[name].get(step)
            active = [type(fault)(fault.kind, 0, 1, fault.size)] if fault else []
            send(args.url, name, generate(1, active, step * 10 + i, cursor, width, rate, base))
        cursor += width
        step += 1


if __name__ == "__main__":
    main()
