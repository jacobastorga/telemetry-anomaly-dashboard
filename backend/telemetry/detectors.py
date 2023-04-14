"""Three detectors over residuals, combined on a common probability scale.

Raw detector outputs are not comparable: one is a z-score, one a path length,
one a squared error. Each is passed through a tail model fitted on training
scores and expressed as surprise, -log10 P(score >= x). A surprise of 3 means
about one window in a thousand looks this odd in normal operation.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import torch
from sklearn.ensemble import IsolationForest
from torch import nn

from .windows import FEATURES, Z_CLIP

# Direction in which each feature counts as bad. Zero means both.
DIRECTION = np.array([1, 1, 1, 1, 0])
SEQUENCE = 6
MAX_SURPRISE = 12.0


def harmful(residual: np.ndarray) -> np.ndarray:
    """Magnitude in the harmful direction. Latency going down is not a problem."""
    return np.where(DIRECTION == 0, np.abs(residual), np.maximum(residual * DIRECTION, 0.0))


@dataclass
class TailModel:
    """Empirical CDF for the body, exponential fit above the 95th percentile."""

    body: np.ndarray
    cut: float
    scale: float

    @classmethod
    def fit(cls, scores: np.ndarray, quantile: float = 0.95) -> "TailModel":
        scores = np.sort(np.asarray(scores, dtype=float))
        cut = float(np.quantile(scores, quantile))
        excess = scores[scores > cut] - cut
        spread = float(np.std(scores)) or 1.0
        # The mean excess is the maximum likelihood scale of an exponential.
        scale = float(excess.mean()) if excess.size else 0.0
        return cls(scores, cut, max(scale, 0.05 * spread))

    def surprise(self, scores: np.ndarray) -> np.ndarray:
        scores = np.asarray(scores, dtype=float)
        n = len(self.body)
        above = n - np.searchsorted(self.body, scores, side="left")
        p_body = (above + 1) / (n + 1)
        at_cut = (n - np.searchsorted(self.body, self.cut, side="right") + 1) / (n + 1)
        log_tail = np.log10(at_cut) - np.maximum(scores - self.cut, 0) / self.scale / np.log(10)
        value = np.where(scores > self.cut, -log_tail, -np.log10(p_body))
        return np.clip(value, 0.0, MAX_SURPRISE)


class SequenceAutoencoder(nn.Module):
    def __init__(self, features: int, steps: int, hidden: int = 24, latent: int = 6):
        super().__init__()
        size = features * steps
        self.encoder = nn.Sequential(nn.Linear(size, hidden), nn.GELU(), nn.Linear(hidden, latent))
        self.decoder = nn.Sequential(nn.Linear(latent, hidden), nn.GELU(), nn.Linear(hidden, size))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.decoder(self.encoder(x))


def sequences(residual: np.ndarray, steps: int = SEQUENCE) -> np.ndarray:
    """One flattened block of the last `steps` rows per row, zero padded."""
    padded = np.vstack([np.zeros((steps - 1, residual.shape[1])), residual])
    blocks = np.lib.stride_tricks.sliding_window_view(padded, steps, axis=0)
    return blocks.transpose(0, 2, 1).reshape(len(residual), -1)


class Ensemble:
    WEIGHTS = {"robust": 0.4, "forest": 0.3, "autoencoder": 0.3}

    def __init__(self, seed: int = 0):
        self.seed = seed
        self.forest = IsolationForest(n_estimators=200, random_state=seed)
        self.autoencoder = SequenceAutoencoder(len(FEATURES), SEQUENCE)
        self.tails: dict[str, TailModel] = {}

    def fit(self, residual: np.ndarray, epochs: int = 150) -> "Ensemble":
        if len(residual) < 50:
            raise ValueError("need at least 50 windows to fit")
        # History usually contains old incidents. Dropping the worst 2% keeps
        # them from becoming part of what the models think is normal.
        severity = harmful(residual).max(axis=1)
        clean = severity <= np.quantile(severity, 0.98)
        self.forest.set_params(max_samples=min(256, int(clean.sum())))
        self.forest.fit(residual[clean])
        self._fit_autoencoder(sequences(residual)[clean], epochs)
        for name, raw in self._raw(residual).items():
            self.tails[name] = TailModel.fit(raw[clean])
        return self

    def _fit_autoencoder(self, blocks: np.ndarray, epochs: int) -> None:
        # Forked generator so training does not disturb the global RNG.
        with torch.random.fork_rng(devices=[]):
            torch.manual_seed(self.seed)
            self.autoencoder = SequenceAutoencoder(len(FEATURES), SEQUENCE)
            data = torch.as_tensor(blocks / Z_CLIP, dtype=torch.float32)
            cutoff = max(1, int(len(data) * 0.85))
            train, valid = data[:cutoff], data[cutoff:]
            optimizer = torch.optim.AdamW(self.autoencoder.parameters(), 3e-3, weight_decay=1e-4)
            best, best_state, stale = float("inf"), None, 0
            for _ in range(epochs):
                self.autoencoder.train()
                for batch in train[torch.randperm(len(train))].split(64):
                    noisy = batch + 0.02 * torch.randn_like(batch)
                    loss = nn.functional.mse_loss(self.autoencoder(noisy), batch)
                    optimizer.zero_grad()
                    loss.backward()
                    optimizer.step()
                self.autoencoder.eval()
                with torch.no_grad():
                    current = nn.functional.mse_loss(self.autoencoder(valid), valid).item()
                if current < best - 1e-7:
                    best, stale = current, 0
                    best_state = {k: v.clone() for k, v in self.autoencoder.state_dict().items()}
                else:
                    stale += 1
                    if stale >= 12:
                        break
            if best_state is not None:
                self.autoencoder.load_state_dict(best_state)
            self.autoencoder.eval()

    def _raw(self, residual: np.ndarray) -> dict[str, np.ndarray]:
        blocks = torch.as_tensor(sequences(residual) / Z_CLIP, dtype=torch.float32)
        with torch.no_grad():
            error = (self.autoencoder(blocks) - blocks).numpy().astype(float)
        # Only the newest step counts. Otherwise one bad window keeps the score
        # high for SEQUENCE windows after the service has recovered.
        newest = error[:, -residual.shape[1] :]
        return {
            "robust": harmful(residual).max(axis=1),
            "forest": -self.forest.score_samples(residual),
            "autoencoder": np.sqrt((newest**2).mean(axis=1)),
        }

    def score(self, residual: np.ndarray) -> tuple[np.ndarray, list[str]]:
        """Return the combined surprise and the feature that drove each row."""
        if not self.tails:
            raise RuntimeError("fit must be called before score")
        raw = self._raw(residual)
        total = sum(self.WEIGHTS[k] * self.tails[k].surprise(v) for k, v in raw.items())
        bad = harmful(residual)
        # The forest and the autoencoder also react to improvements. If nothing
        # moved the wrong way, cap the score below the alerting range.
        total = np.where(bad.max(axis=1) < 2.0, np.minimum(total, 1.0), total)
        return total, [FEATURES[i] for i in bad.argmax(axis=1)]
