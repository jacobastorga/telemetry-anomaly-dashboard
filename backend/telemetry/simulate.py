"""Synthetic traffic with labelled faults, for local use and evaluation."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

FAULTS = ("latency", "errors", "drop", "contention")


@dataclass(frozen=True)
class Fault:
    kind: str
    start: int
    length: int
    size: float


@dataclass
class Traffic:
    ts: np.ndarray
    latency: np.ndarray
    is_error: np.ndarray
    labels: np.ndarray
    faults: list[Fault]


def make_faults(rng: np.random.Generator, windows: int, count: int, warmup: int) -> list[Fault]:
    """Place faults in separate slots so that they never overlap."""
    if count == 0:
        return []
    slot = (windows - warmup) // count
    if slot < 20:
        raise ValueError("too many faults for this many windows")
    faults = []
    for i in range(count):
        length = int(rng.integers(3, 10))
        start = warmup + i * slot + int(rng.integers(0, slot - length))
        faults.append(Fault(FAULTS[i % len(FAULTS)], start, length, float(rng.uniform(0.6, 1.4))))
    return faults


def generate(
    windows: int,
    faults: list[Fault],
    seed: int = 0,
    start_ms: int = 0,
    width_ms: int = 60_000,
    rate: float = 80.0,
    base_ms: float = 45.0,
) -> Traffic:
    """Draw requests window by window.

    Load follows a daily cycle, and latency rises with load the way it does in a
    queue, by 1 / (1 - utilization).
    """
    rng = np.random.default_rng(seed)
    labels = np.zeros(windows, dtype=bool)
    active: dict[int, Fault] = {}
    for fault in faults:
        for i in range(fault.start, min(fault.start + fault.length, windows)):
            labels[i] = True
            active[i] = fault

    all_ts, all_latency, all_error = [], [], []
    for i in range(windows):
        fault = active.get(i)
        kind = fault.kind if fault else None
        size = fault.size if fault else 0.0
        phase = 2 * np.pi * (start_ms + i * width_ms) / 86_400_000
        expected = rate * (1 + 0.35 * np.sin(phase))
        if kind == "drop":
            expected *= max(0.05, 0.5 - 0.35 * size)
        n = int(rng.poisson(expected))
        utilization = 0.45 * expected / rate
        latency = base_ms / (1 - utilization) * rng.lognormal(0.0, 0.45, n)
        slow = rng.random(n) < 0.01
        latency[slow] *= rng.uniform(4, 10, int(slow.sum()))
        error_rate = 0.004
        if kind == "latency":
            latency *= 1 + 0.9 * size
        elif kind == "errors":
            error_rate = 0.08 + 0.12 * size
        elif kind == "contention":
            # Lock waits hit a subset of requests, so p50 barely moves.
            stuck = rng.random(n) < 0.12
            latency[stuck] += rng.exponential(500 * size, int(stuck.sum()))
        all_ts.append(start_ms + i * width_ms + np.sort(rng.integers(0, width_ms, n)))
        all_latency.append(latency)
        all_error.append(rng.random(n) < error_rate)
    return Traffic(
        np.concatenate(all_ts).astype(np.int64),
        np.concatenate(all_latency),
        np.concatenate(all_error),
        labels,
        faults,
    )
