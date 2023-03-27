"""Trained models on disk, one file per source."""

from __future__ import annotations

import hashlib
import os
import tempfile
import threading
from pathlib import Path

import joblib

from .detectors import SEQUENCE, Ensemble
from .windows import FEATURES

# Changing the features or the sequence length makes saved models useless, so
# both are part of the version.
FORMAT = f"1:{','.join(FEATURES)}:{SEQUENCE}"


class ModelStore:
    """Files are pickles. Only point MODEL_DIR at a directory you control."""

    def __init__(self, directory: str | Path):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self._cache: dict[str, Ensemble | None] = {}
        self._lock = threading.Lock()

    def _path(self, source: str) -> Path:
        # Source names are user input and may contain slashes or dots.
        return self.directory / f"{hashlib.sha256(source.encode()).hexdigest()[:24]}.joblib"

    def get(self, source: str) -> Ensemble | None:
        with self._lock:
            if source not in self._cache:
                self._cache[source] = self._load(source)
            return self._cache[source]

    def _load(self, source: str) -> Ensemble | None:
        path = self._path(source)
        if not path.exists():
            return None
        payload = joblib.load(path)
        if payload.get("format") != FORMAT or payload.get("source") != source:
            return None
        return payload["model"]

    def put(self, source: str, model: Ensemble) -> None:
        # Write to a temporary file and rename, so a crash cannot leave a
        # truncated model behind.
        handle, name = tempfile.mkstemp(dir=self.directory, suffix=".tmp")
        os.close(handle)
        try:
            joblib.dump({"format": FORMAT, "source": source, "model": model}, name)
            os.replace(name, self._path(source))
        except BaseException:
            Path(name).unlink(missing_ok=True)
            raise
        with self._lock:
            self._cache[source] = model
