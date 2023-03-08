"""Window-level and incident-level evaluation of the detector.

    python -m telemetry.evaluation --seeds 5
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass

import numpy as np
from sklearn.metrics import (
    average_precision_score,
    precision_recall_fscore_support,
    roc_auc_score,
)

from .detectors import Ensemble
from .simulate import Fault, generate, make_faults
from .windows import aggregate, residuals, signals


@dataclass(frozen=True)
class Report:
    precision: float
    recall: float
    f1: float
    roc_auc: float
    pr_auc: float
    incident_recall: float
    mean_delay: float
    false_alarms_per_day: float


def evaluate(
    score: np.ndarray, labels: np.ndarray, faults: list[Fault], offset: int, threshold: float
) -> Report:
    predicted = score >= threshold
    precision, recall, f1, _ = precision_recall_fscore_support(
        labels, predicted, average="binary", zero_division=0
    )
    delays = []
    for fault in faults:
        hits = np.flatnonzero(predicted[fault.start - offset :][: fault.length])
        if hits.size:
            delays.append(int(hits[0]))
    false_alarms = int((predicted & ~labels).sum())
    return Report(
        precision=float(precision),
        recall=float(recall),
        f1=float(f1),
        roc_auc=float(roc_auc_score(labels, score)),
        pr_auc=float(average_precision_score(labels, score)),
        incident_recall=len(delays) / len(faults),
        mean_delay=float(np.mean(delays)) if delays else float("nan"),
        false_alarms_per_day=false_alarms * 1440 / len(labels),
    )


def run(seed: int, windows: int = 2400, train: int = 1200, threshold: float = 3.0) -> Report:
    rng = np.random.default_rng(seed)
    faults = make_faults(rng, windows, 16, warmup=train + 10)
    traffic = generate(windows, faults, seed=seed)
    stats = aggregate(
        traffic.ts, traffic.latency, traffic.is_error, 0, (windows - 1) * 60_000, 60_000
    )
    residual = residuals(signals(stats), baseline=120)
    model = Ensemble(seed).fit(residual[:train])
    score, _ = model.score(residual)
    return evaluate(score[train:], traffic.labels[train:], faults, train, threshold)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=int, default=5)
    parser.add_argument("--threshold", type=float, default=3.0)
    args = parser.parse_args()
    reports = [run(seed, threshold=args.threshold) for seed in range(args.seeds)]
    for name in Report.__dataclass_fields__:
        values = np.array([getattr(r, name) for r in reports])
        print(f"{name:22s} {np.nanmean(values):7.3f}  (min {np.nanmin(values):.3f}, max {np.nanmax(values):.3f})")


if __name__ == "__main__":
    main()
