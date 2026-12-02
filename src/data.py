"""Synthetic, reproducible telemetry windows for an HTTP API.

Each row aggregates the requests observed in one fixed-duration window (logical 10 s).
The cost model mirrors the demo API (src/demo_api.py): every request pays a base handler
cost plus a per-DB-query round-trip cost, so the same features can be extracted from
the demo service and fed to the model trained here.

The data is SYNTHETIC. It is not a log of any real third-party system.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

FEATURES = ["latency_mean_ms", "latency_p95_ms", "error_rate", "db_queries_mean", "request_count"]

# Seeds are split by "execution": each split is produced by an independent generator run,
# so no window (or overlapping window) is shared across train / calibration / test.
SPLITS = {
    "train": {"seed": 101, "n_normal": 2000, "n_anomalous": 0},
    "calibration": {"seed": 202, "n_normal": 500, "n_anomalous": 50},
    "test": {"seed": 303, "n_normal": 500, "n_anomalous": 250},
}

from src.cost_model import BASE_COST_MEDIAN_MS, QUERY_COST_MS  # shared with the demo API


def _window(rng, n_req, queries_per_req, base_median, base_sigma, err_p, extra_ms=0.0):
    """Simulate one window request by request and aggregate it."""
    q = 1 + rng.poisson(max(queries_per_req - 1.0, 0.0), n_req)  # every request does >= 1 query
    base = rng.lognormal(np.log(base_median), base_sigma, n_req)
    lat = base + q * QUERY_COST_MS + extra_ms + rng.exponential(0.6, n_req)
    errors = rng.random(n_req) < err_p
    return {
        "latency_mean_ms": float(lat.mean()),
        "latency_p95_ms": float(np.percentile(lat, 95)),
        "error_rate": float(errors.mean()),
        "db_queries_mean": float(q.mean()),
        "request_count": int(n_req),
    }


def normal_window(rng):
    # Diurnal-like load: some windows are busy (traffic peaks are NORMAL and slightly slower)
    peak = rng.random() < 0.12
    n_req = int(rng.poisson(55 if peak else 30)) + 5
    load_slowdown = 1.0 + (0.35 if peak else 0.0) * rng.random()
    qpr = rng.uniform(1.0, 4.0)  # endpoint mix (incl. single-query endpoints) varies between windows
    err_p = rng.choice([0.0, 0.005, 0.01, 0.03], p=[0.5, 0.25, 0.17, 0.08])
    sigma = rng.uniform(0.2, 0.45)
    return _window(rng, n_req, qpr, BASE_COST_MEDIAN_MS * load_slowdown, sigma, err_p)


def anomalous_window(rng):
    """Four anomaly families with random intensity (low intensities overlap with normal)."""
    kind = rng.choice(["n_plus_one", "slow_dependency", "error_burst", "mixed"], p=[0.4, 0.25, 0.2, 0.15])
    intensity = rng.uniform(0.15, 1.0)
    n_req = int(rng.poisson(30)) + 5
    sigma = rng.uniform(0.2, 0.45)
    if kind == "n_plus_one":
        qpr = 4.0 + intensity * 30.0  # repeated queries inside a loop
        w = _window(rng, n_req, qpr, BASE_COST_MEDIAN_MS, sigma, 0.005)
    elif kind == "slow_dependency":
        w = _window(rng, n_req, rng.uniform(1.5, 4.0), BASE_COST_MEDIAN_MS, sigma, 0.01, extra_ms=3 + intensity * 40)
    elif kind == "error_burst":
        w = _window(rng, n_req, rng.uniform(1.0, 3.0), BASE_COST_MEDIAN_MS * 0.8, sigma, 0.04 + intensity * 0.4)
    else:
        w = _window(rng, n_req, 3.0 + intensity * 10, BASE_COST_MEDIAN_MS, sigma, 0.02 + intensity * 0.1, extra_ms=intensity * 10)
    w["scenario_id"] = str(kind)
    w["intensity"] = round(float(intensity), 3)
    return w


def generate_split(name: str) -> pd.DataFrame:
    cfg = SPLITS[name]
    rng = np.random.default_rng(cfg["seed"])
    rows = []
    for _ in range(cfg["n_normal"]):
        r = normal_window(rng); r.update(label=0, scenario_id="normal", intensity=0.0); rows.append(r)
    for _ in range(cfg["n_anomalous"]):
        r = anomalous_window(rng); r["label"] = 1; rows.append(r)
    order = rng.permutation(len(rows))
    df = pd.DataFrame([rows[i] for i in order]).reset_index(drop=True)
    df.insert(0, "timestamp", pd.date_range("2026-11-01", periods=len(df), freq="10s").astype(str))
    df.insert(0, "split", name)
    return df


def generate_all() -> pd.DataFrame:
    return pd.concat([generate_split(s) for s in SPLITS], ignore_index=True)
