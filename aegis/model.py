"""Learn the normal behaviour of a real project from its own logs (Isolation Forest) and score windows.

The model is stored as plain JSON (trees + threshold), never pickle, and scored with the same
algorithm as sklearn's IsolationForest.score_samples (anomaly score = -score_samples, not a probability).
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from aegis.logs import features, group_windows, read_records

BASE_FEATURES = ["latency_mean_ms", "latency_p95_ms", "error_rate", "request_count"]
MIN_WINDOWS = 20
LIMIT_FLOOR = {"latency_mean_ms": (0.3, 1.0), "latency_p95_ms": (0.4, 2.0), "error_rate": (0.0, 0.05),
               "db_queries_mean": (0.3, 1.0), "request_count": (0.5, 5.0)}
NAMES = {"latency_mean_ms": "tempo", "latency_p95_ms": "lentidão", "error_rate": "erros",
         "db_queries_mean": "consultas", "request_count": "acessos"}


def assess(model: dict, f: dict) -> tuple[float, list[str]]:
    """Returns (anomaly score, reasons). Anomalous when the Isolation Forest score is above the
    calibrated threshold or a metric leaves its learned limits."""
    s = score(model, f)
    reasons = []
    for k, lim in model.get("limits", {}).items():
        if f[k] > lim["hi"]:
            reasons.append(NAMES[k])
        elif lim.get("lo") is not None and f[k] < lim["lo"]:
            reasons.append(NAMES[k] + " baixos")
    if s > model["threshold"] and not reasons:
        reasons.append("padrão incomum")
    return s, reasons


def c_factor(n: float) -> float:
    if n <= 1:
        return 0.0
    if n == 2:
        return 1.0
    return 2.0 * (math.log(n - 1.0) + 0.5772156649015329) - 2.0 * (n - 1.0) / n


def score(model: dict, f: dict) -> float:
    x = [float(np.float32(f[k])) for k in model["features"]]
    total = 0.0
    for t in model["trees"]:
        node, depth = 0, 0
        while t["left"][node] != -1:
            node = t["left"][node] if x[t["feature_map"][t["feature"][node]]] <= t["threshold"][node] else t["right"][node]
            depth += 1
        total += depth + c_factor(t["n_samples"][node])
    return 2.0 ** (-(total / len(model["trees"])) / c_factor(model["max_samples"]))


def learn(log_path, out_path, window: int = 10, fmt: str = "auto", min_requests: int = 3) -> dict:
    from sklearn.ensemble import IsolationForest

    recs = read_records(log_path, fmt)
    if not recs:
        raise SystemExit("Nenhum registro reconhecido no log. Veja os formatos aceitos com: python -m aegis formatos")
    names = list(BASE_FEATURES)
    if sum(r["db_queries"] is not None for r in recs) >= 0.9 * len(recs):
        names.insert(3, "db_queries_mean")
    groups = group_windows(recs, window)
    keys = sorted(k for k, v in groups.items() if len(v) >= min_requests)
    if len(keys) < MIN_WINDOWS:
        raise SystemExit(f"Poucos dados: {len(keys)} intervalos de {window} s com tráfego (mínimo {MIN_WINDOWS}). "
                         "Deixe o sistema rodar mais tempo ou use --janela menor.")
    X = np.array([[features(groups[k], names)[n] for n in names] for k in keys], dtype=float)
    cut = max(int(len(X) * 0.75), len(X) - 50)          # time-ordered split: older = train, newer = calibration
    train, calib = X[:cut], X[cut:]
    clf = IsolationForest(n_estimators=100, max_samples=min(256, len(train)), random_state=42).fit(train)
    s_cal = -clf.score_samples(calib)
    s_tr = -clf.score_samples(train)
    threshold = float(np.quantile(s_cal, 0.98)) if len(calib) >= 20 else float(np.quantile(np.r_[s_tr, s_cal], 0.99))
    trees = [{"left": e.tree_.children_left.tolist(), "right": e.tree_.children_right.tolist(),
              "feature": [int(v) for v in e.tree_.feature], "threshold": [float(v) for v in e.tree_.threshold],
              "n_samples": [int(v) for v in e.tree_.n_node_samples], "feature_map": [int(v) for v in fe]}
             for e, fe in zip(clf.estimators_, clf.estimators_features_)]
    # Second layer: per-metric limits. An Isolation Forest cannot split a metric that never varied while
    # learning (e.g. errors always 0), so a big jump in a single metric is caught by these limits.
    limits = {}
    for i, n in enumerate(names):
        v = X[:, i]
        rel, absolute = LIMIT_FLOOR[n]
        pad = max(3 * float(v.std()), rel * float(v.mean()), absolute)
        limits[n] = {"hi": float(v.max()) + pad, "lo": max(0.0, float(v.min()) - pad) if n == "request_count" else None}
    model = {"format": "aegis-model/1", "limits": limits, "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
             "source_log": str(Path(log_path).name), "window_s": window, "min_requests": min_requests,
             "features": names, "threshold": threshold, "max_samples": int(clf.max_samples_), "trees": trees,
             "trained_windows": int(len(train)), "calibration_windows": int(len(calib)),
             "baseline": {n: float(np.mean(X[:, i])) for i, n in enumerate(names)},
             "period": [datetime.fromtimestamp(keys[0] * window).isoformat(timespec="seconds"),
                        datetime.fromtimestamp((keys[-1] + 1) * window).isoformat(timespec="seconds")]}
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_text(json.dumps(model), encoding="utf-8")
    return model


def load(path) -> dict:
    p = Path(path)
    if not p.exists():
        raise SystemExit(f"Modelo não encontrado em {p}. Rode antes: python -m aegis learn --logs <arquivo>")
    return json.loads(p.read_text(encoding="utf-8"))
