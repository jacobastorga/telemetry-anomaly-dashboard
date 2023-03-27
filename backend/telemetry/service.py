"""Scoring loop: closes windows, scores them, opens and closes incidents."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterable

import numpy as np
from sqlalchemy import func, insert, select
from sqlalchemy.orm import Session, sessionmaker

from .config import Settings
from .db import Incident, Sample, Window
from .detectors import SEQUENCE, Ensemble
from .models import ModelStore
from .windows import WindowStats, aggregate, residuals, signals, window_start

log = logging.getLogger(__name__)

MAX_WINDOWS_PER_TICK = 5_000
MAX_TRAIN_WINDOWS = 20_160
# After this much silence a source is treated as retired and no longer scored.
IDLE_MS = 6 * 3_600_000

Listener = Callable[[str, dict], None]


class NotEnoughData(Exception):
    pass


def window_payload(w: Window) -> dict:
    return {
        "source": w.source,
        "start": w.start,
        "count": w.count,
        "errors": w.errors,
        "p50": w.p50,
        "p95": w.p95,
        "p99": w.p99,
        "score": w.score,
        "driver": w.driver,
    }


def incident_payload(i: Incident) -> dict:
    return {
        "id": i.id,
        "source": i.source,
        "started": i.started,
        "ended": i.ended,
        "peak_score": i.peak_score,
        "driver": i.driver,
        "acknowledged_by": i.acknowledged_by,
        "acknowledged_at": i.acknowledged_at,
    }


def _stats(rows: Iterable[Window]) -> list[WindowStats]:
    return [WindowStats(w.start, w.count, w.errors, w.p50, w.p95, w.p99) for w in rows]


class Scorer:
    def __init__(
        self,
        sessions: sessionmaker,
        store: ModelStore,
        settings: Settings,
        listener: Listener = lambda kind, data: None,
    ):
        self.sessions = sessions
        self.store = store
        self.settings = settings
        self.listener = listener
        self._lock = threading.Lock()

    def ingest(self, rows: list[dict]) -> int:
        if rows:
            with self.sessions.begin() as session:
                session.execute(insert(Sample), rows)
        return len(rows)

    def tick(self, now_ms: int) -> int:
        """Close every window that is due. Returns how many were written."""
        # Training also writes scores, so the two must not interleave.
        with self._lock:
            with self.sessions() as session:
                sources = session.scalars(select(Sample.source).distinct()).all()
            written = 0
            for source in sources:
                try:
                    written += self._advance(source, now_ms)
                except Exception:
                    # One bad source must not stop the others.
                    log.exception("scoring failed for %s", source)
            return written

    def _advance(self, source: str, now_ms: int) -> int:
        cfg = self.settings
        events: list[tuple[str, dict]] = []
        with self.sessions.begin() as session:
            done = session.scalar(select(func.max(Window.start)).where(Window.source == source))
            oldest, newest = session.execute(
                select(func.min(Sample.ts), func.max(Sample.ts)).where(Sample.source == source)
            ).one()
            if done is None:
                first = window_start(oldest, cfg.window_ms)
            else:
                first = done + cfg.window_ms
            last = window_start(now_ms - cfg.grace_ms, cfg.window_ms) - cfg.window_ms
            last = min(last, window_start(newest + IDLE_MS, cfg.window_ms))
            last = min(last, first + (MAX_WINDOWS_PER_TICK - 1) * cfg.window_ms)
            if last < first:
                return 0

            rows = session.execute(
                select(Sample.ts, Sample.latency_ms, Sample.is_error).where(
                    Sample.source == source,
                    Sample.ts >= first,
                    Sample.ts < last + cfg.window_ms,
                )
            ).all()
            ts = np.array([r.ts for r in rows], dtype=np.int64)
            latency = np.array(
                [np.nan if r.latency_ms is None else r.latency_ms for r in rows], dtype=float
            )
            is_error = np.array([r.is_error for r in rows], dtype=bool)
            fresh = [
                Window(source=source, start=s.start, count=s.count, errors=s.errors,
                       p50=s.p50, p95=s.p95, p99=s.p99)
                for s in aggregate(ts, latency, is_error, first, last, cfg.window_ms)
            ]
            model = self.store.get(source)
            if model is not None:
                self._score(session, source, model, fresh)
            session.add_all(fresh)
            for window in fresh:
                events.append(("window", window_payload(window)))
                changed = self._update_incident(session, window)
                if changed is not None:
                    events.append(("incident", incident_payload(changed)))
        # Published after the commit, so a client that reacts by fetching sees
        # the same data.
        for kind, data in events:
            self.listener(kind, data)
        return len(fresh)

    def _score(self, session: Session, source: str, model: Ensemble, fresh: list[Window]) -> None:
        context = session.scalars(
            select(Window)
            .where(Window.source == source, Window.start < fresh[0].start)
            .order_by(Window.start.desc())
            .limit(self.settings.baseline_windows + SEQUENCE)
        ).all()[::-1]
        combined = signals(_stats([*context, *fresh]))
        score, driver = model.score(residuals(combined, self.settings.baseline_windows))
        offset = len(context)
        for i, window in enumerate(fresh):
            window.score = float(score[offset + i])
            window.driver = driver[offset + i]

    def _update_incident(self, session: Session, window: Window) -> Incident | None:
        """Hysteresis: open on a high score, close after several low ones."""
        if window.score is None or window.driver is None:
            return None
        cfg = self.settings
        current = session.scalar(
            select(Incident)
            .where(Incident.source == window.source, Incident.ended.is_(None))
            .order_by(Incident.started.desc())
            .limit(1)
        )
        if current is None:
            if window.score < cfg.open_threshold:
                return None
            current = Incident(source=window.source, started=window.start,
                               peak_score=window.score, driver=window.driver, quiet_windows=0)
            session.add(current)
            session.flush()
            return current
        if window.score < cfg.close_threshold:
            current.quiet_windows += 1
            if current.quiet_windows >= cfg.close_after:
                # It ended when the quiet run began, not when we noticed.
                current.ended = window.start - (cfg.close_after - 1) * cfg.window_ms
            session.flush()
            return current if current.ended is not None else None
        current.quiet_windows = 0
        if window.score > current.peak_score:
            current.peak_score = window.score
            current.driver = window.driver
            session.flush()
            return current
        return None

    def train(self, source: str) -> int:
        """Fit a model on stored windows and fill in the scores that are missing.

        No incidents are opened for the past. Paging someone about last week
        because a model was trained today would be noise.
        """
        with self._lock:
            with self.sessions() as session:
                rows = session.scalars(
                    select(Window)
                    .where(Window.source == source)
                    .order_by(Window.start.desc())
                    .limit(MAX_TRAIN_WINDOWS)
                ).all()[::-1]
            if len(rows) < self.settings.min_train_windows:
                raise NotEnoughData(
                    f"{source} has {len(rows)} windows, "
                    f"{self.settings.min_train_windows} are needed"
                )
            residual = residuals(signals(_stats(rows)), self.settings.baseline_windows)
            model = Ensemble().fit(residual)
            score, driver = model.score(residual)
            self.store.put(source, model)
            with self.sessions.begin() as session:
                for i, row in enumerate(rows):
                    if row.score is None:
                        row.score, row.driver = float(score[i]), driver[i]
                        session.merge(row)
            return len(rows)
