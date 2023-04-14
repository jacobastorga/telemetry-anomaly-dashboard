"""Turn raw samples into fixed windows, and windows into model features."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

FEATURES = ("p50", "p95", "tail", "errors", "traffic")
Z_CLIP = 12.0


@dataclass(frozen=True)
class WindowStats:
    start: int
    count: int
    errors: int
    p50: float | None
    p95: float | None
    p99: float | None


def window_start(ts: int, width: int) -> int:
    return ts - ts % width


def aggregate(
    ts: np.ndarray, latency: np.ndarray, is_error: np.ndarray, first: int, last: int, width: int
) -> list[WindowStats]:
    """Aggregate samples into every window start in [first, last].

    Windows with no samples are kept with a zero count. Silence from a service
    is one of the things worth alerting on.
    """
    starts = np.arange(first, last + 1, width, dtype=np.int64)
    index = (ts - first) // width
    keep = (index >= 0) & (index < len(starts))
    index, latency, is_error = index[keep], latency[keep], is_error[keep]
    order = np.argsort(index, kind="stable")
    index, latency, is_error = index[order], latency[order], is_error[order]
    edges = np.searchsorted(index, np.arange(len(starts) + 1))

    result = []
    for i, start in enumerate(starts):
        lo, hi = edges[i], edges[i + 1]
        values = latency[lo:hi]
        values = values[np.isfinite(values)]
        quantiles: list[float | None] = [None, None, None]
        if values.size:
            quantiles = [float(q) for q in np.percentile(values, (50, 95, 99))]
        result.append(
            WindowStats(int(start), int(hi - lo), int(is_error[lo:hi].sum()), *quantiles)
        )
    return result


def signals(windows: Sequence[WindowStats]) -> np.ndarray:
    """Map windows to signals on scales where noise is close to additive."""
    out = np.empty((len(windows), len(FEATURES)))
    carried = (np.nan, np.nan, np.nan)
    for i, w in enumerate(windows):
        if w.p50 is not None and w.p95 is not None and w.p99 is not None:
            carried = (w.p50, w.p95, w.p99)
        # Windows without latency reuse the last one, so an outage shows up as a
        # traffic change and not also as a made-up latency change.
        p50, p95, p99 = (np.log(max(v, 1e-3)) for v in carried)
        # Arcsine square root (Anscombe) stabilises binomial variance. Log odds
        # does not: going from 0 to 1 error in 80 requests moves it by a full
        # unit, which inflates the baseline spread and hides real bursts.
        rate = (w.errors + 0.375) / (w.count + 0.75)
        errors = 2 * np.arcsin(np.sqrt(rate)) if w.count else np.nan
        out[i] = (p50, p95, p99 - p50, errors, np.log1p(w.count))
    for column in out.T:
        _fill(column)
    return out


def _fill(column: np.ndarray) -> None:
    """Forward fill, then back fill the leading gap. All-NaN becomes zero."""
    valid = np.flatnonzero(np.isfinite(column))
    if valid.size == 0:
        column[:] = 0.0
        return
    position = np.searchsorted(valid, np.arange(column.size), side="right") - 1
    column[:] = column[valid[np.maximum(position, 0)]]


def residuals(values: np.ndarray, baseline: int, min_history: int = 10) -> np.ndarray:
    """Robust z-score of each row against the `baseline` rows before it.

    The current row is never part of its own baseline. Rows with fewer than
    `min_history` predecessors get zero.
    """
    # Floors on the scale, in signal units. A service that answers in exactly
    # 3 ms for an hour should not alert at 3.01 ms.
    floor = np.array([0.03, 0.05, 0.08, 0.05, 0.08])
    out = np.zeros_like(values)
    for i in range(min_history, len(values)):
        history = values[max(0, i - baseline) : i]
        median = np.median(history, axis=0)
        mad = 1.4826 * np.median(np.abs(history - median), axis=0)
        out[i] = (values[i] - median) / np.maximum(mad, floor)
    return np.clip(out, -Z_CLIP, Z_CLIP)
