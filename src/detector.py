"""Portable Isolation Forest inference from the exported JSON artifact (no pickle).

Implements exactly sklearn's IsolationForest.score_samples:
  depth(x, tree) = depth of reached leaf + c(n_samples_in_leaf)
  score_samples  = -2 ** (-mean(depth) / c(max_samples))
We report anomaly_score = -score_samples (higher = more anomalous). It is NOT a probability.
The same algorithm is implemented in JavaScript in space/aegis.js.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
MODEL_PATH = ROOT / "artifacts" / "model.json"


def c_factor(n: float) -> float:
    if n <= 1:
        return 0.0
    if n == 2:
        return 1.0
    return 2.0 * (math.log(n - 1.0) + 0.5772156649015329) - 2.0 * (n - 1.0) / n


class Detector:
    def __init__(self, model: dict):
        self.model = model
        self.features = model["features"]
        self.threshold = model["threshold"]
        self.version = model["version"]

    @classmethod
    def load(cls, path: Path = MODEL_PATH) -> "Detector":
        return cls(json.loads(Path(path).read_text(encoding="utf-8")))

    def _vector(self, window: dict) -> list[float]:
        # float32 cast reproduces sklearn's internal dtype for tree comparisons
        return [float(np.float32(window[f])) for f in self.features]

    def score(self, window: dict) -> float:
        x = self._vector(window)
        total = 0.0
        for t in self.model["trees"]:
            node, depth = 0, 0
            while t["left"][node] != -1:
                xi = x[t["feature_map"][t["feature"][node]]]
                node = t["left"][node] if xi <= t["threshold"][node] else t["right"][node]
                depth += 1
            total += depth + c_factor(t["n_samples"][node])
        mean_depth = total / len(self.model["trees"])
        return 2.0 ** (-mean_depth / c_factor(self.model["max_samples"]))

    def classify(self, window: dict) -> dict:
        s = self.score(window)
        return {"anomaly_score": round(s, 6), "threshold": self.threshold, "is_anomaly": s > self.threshold,
                "model_version": self.version}
