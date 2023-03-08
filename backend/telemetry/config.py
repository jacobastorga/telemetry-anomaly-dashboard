"""Runtime settings, read once from the environment."""

from __future__ import annotations

import os
from dataclasses import dataclass


def _number(name: str, default: float, minimum: float) -> float:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a number, got {raw!r}") from exc
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}, got {value}")
    return value


@dataclass(frozen=True)
class Settings:
    database_url: str = "sqlite:///telemetry.db"
    model_dir: str = "models"
    window_ms: int = 60_000
    # A window is scored only once this much time has passed after it closes,
    # so that clients that batch their uploads are still counted.
    grace_ms: int = 5_000
    baseline_windows: int = 120
    min_train_windows: int = 200
    open_threshold: float = 3.0
    close_threshold: float = 1.5
    close_after: int = 3
    tick_seconds: float = 5.0

    def __post_init__(self) -> None:
        if self.close_threshold >= self.open_threshold:
            raise ValueError("close_threshold must be below open_threshold")

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            database_url=os.environ.get("DATABASE_URL", cls.database_url),
            model_dir=os.environ.get("MODEL_DIR", cls.model_dir),
            window_ms=int(_number("WINDOW_MS", cls.window_ms, 1_000)),
            grace_ms=int(_number("GRACE_MS", cls.grace_ms, 0)),
            baseline_windows=int(_number("BASELINE_WINDOWS", cls.baseline_windows, 10)),
            min_train_windows=int(_number("MIN_TRAIN_WINDOWS", cls.min_train_windows, 50)),
            open_threshold=_number("OPEN_THRESHOLD", cls.open_threshold, 0.1),
            close_threshold=_number("CLOSE_THRESHOLD", cls.close_threshold, 0.0),
            close_after=int(_number("CLOSE_AFTER", cls.close_after, 1)),
            tick_seconds=_number("TICK_SECONDS", cls.tick_seconds, 0.1),
        )
