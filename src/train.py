"""Train and evaluate the Isolation Forest detector.

Usage: python -m src.train
Outputs: data/telemetry_windows.csv, artifacts/model.json, artifacts/metrics.json, artifacts/*.png
"""
from __future__ import annotations

import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import sklearn
from sklearn.ensemble import IsolationForest
from sklearn.metrics import (accuracy_score, average_precision_score, confusion_matrix, f1_score,
                             precision_score, recall_score, roc_auc_score)

from src.data import FEATURES, SPLITS, generate_all
from src.detector import Detector

ROOT = Path(__file__).resolve().parents[1]
ART, DATA = ROOT / "artifacts", ROOT / "data"
MODEL_VERSION = "aegis-iforest-1.0.0"
PARAMS = {"n_estimators": 100, "max_samples": 256, "contamination": "auto", "max_features": 1.0,
          "bootstrap": False, "random_state": 42}
TARGET_FPR = 0.02  # threshold = 98th percentile of scores on NORMAL calibration windows


def evaluate(y, pred, scores=None) -> dict:
    tn, fp, fn, tp = confusion_matrix(y, pred, labels=[0, 1]).ravel()
    out = {"accuracy": accuracy_score(y, pred), "precision": precision_score(y, pred, zero_division=0),
           "recall": recall_score(y, pred), "f1": f1_score(y, pred),
           "confusion_matrix": {"tn": int(tn), "fp": int(fp), "fn": int(fn), "tp": int(tp)},
           "false_positive_rate": fp / (fp + tn)}
    if scores is not None:
        out["roc_auc"] = roc_auc_score(y, scores)
        out["pr_auc"] = average_precision_score(y, scores)
    return {k: (round(float(v), 4) if isinstance(v, (float, np.floating)) else v) for k, v in out.items()}


def export_model(clf: IsolationForest, threshold: float) -> dict:
    trees = []
    for est, feats in zip(clf.estimators_, clf.estimators_features_):
        t = est.tree_
        trees.append({"left": t.children_left.tolist(), "right": t.children_right.tolist(),
                      "feature": [int(f) for f in t.feature], "threshold": [float(v) for v in t.threshold],
                      "n_samples": [int(n) for n in t.n_node_samples], "feature_map": [int(f) for f in feats]})
    return {"version": MODEL_VERSION, "algorithm": "IsolationForest", "sklearn_version": sklearn.__version__,
            "features": FEATURES, "params": PARAMS, "max_samples": int(clf.max_samples_),
            "threshold": float(threshold), "score_definition": "anomaly_score = -score_samples (higher = more anomalous; not a probability)",
            "trees": trees}


def main():
    ART.mkdir(exist_ok=True); DATA.mkdir(exist_ok=True)
    df = generate_all()
    df.to_csv(DATA / "telemetry_windows.csv", index=False)
    tr, ca, te = (df[df.split == s] for s in ("train", "calibration", "test"))

    clf = IsolationForest(**PARAMS).fit(tr[FEATURES].values)  # normal windows only
    score = lambda d: -clf.score_samples(d[FEATURES].values)

    cal_norm = score(ca[ca.label == 0])
    threshold = float(np.quantile(cal_norm, 1 - TARGET_FPR))
    s_test = score(te)
    pred = (s_test > threshold).astype(int)

    # Baseline: fixed latency-p95 rule calibrated the same way (98th pct of normal calibration windows)
    base_thr = float(np.quantile(ca[ca.label == 0].latency_p95_ms, 1 - TARGET_FPR))
    base_pred = (te.latency_p95_ms > base_thr).astype(int)

    model = export_model(clf, threshold)
    (ART / "model.json").write_text(json.dumps(model), encoding="utf-8")

    # Parity check: portable JSON inference vs sklearn
    det = Detector(model)
    sample = te.head(300)
    diffs = [abs(det.score(r) - s) for r, s in zip(sample[FEATURES].to_dict("records"), score(sample))]

    per_type = {}
    for kind, g in te[te.label == 1].groupby("scenario_id"):
        per_type[kind] = {"n": int(len(g)), "recall": round(float((score(g) > threshold).mean()), 4)}

    metrics = {
        "model_version": MODEL_VERSION, "params": PARAMS, "features": FEATURES, "threshold": round(threshold, 6),
        "threshold_rule": f"quantile {1 - TARGET_FPR} of anomaly_score on normal calibration windows",
        "splits": {s: {"seed": SPLITS[s]["seed"], "n": int((df.split == s).sum()),
                       "n_normal": int(((df.split == s) & (df.label == 0)).sum()),
                       "n_anomalous": int(((df.split == s) & (df.label == 1)).sum())} for s in SPLITS},
        "test": evaluate(te.label.values, pred, s_test),
        "test_recall_by_anomaly_type": per_type,
        "baseline_latency_p95_rule": {"threshold_ms": round(base_thr, 3), **evaluate(te.label.values, base_pred)},
        "parity_json_vs_sklearn": {"n": len(diffs), "max_abs_diff": float(max(diffs))},
    }
    (ART / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")

    # Score histogram for the UI and the report
    bins = np.linspace(min(s_test.min(), cal_norm.min()), s_test.max(), 40)
    hist = {"bins": bins.round(5).tolist(),
            "normal": np.histogram(s_test[te.label.values == 0], bins)[0].tolist(),
            "anomalous": np.histogram(s_test[te.label.values == 1], bins)[0].tolist()}
    (ART / "score_hist.json").write_text(json.dumps(hist), encoding="utf-8")

    fig, ax = plt.subplots(figsize=(7, 4))
    ax.hist(s_test[te.label.values == 0], bins, alpha=.7, label="normal (teste)")
    ax.hist(s_test[te.label.values == 1], bins, alpha=.7, label="anômala (teste)")
    ax.axvline(threshold, color="k", ls="--", label=f"limiar {threshold:.3f}")
    ax.set_xlabel("anomaly score (-score_samples)"); ax.set_ylabel("janelas"); ax.legend()
    fig.tight_layout(); fig.savefig(ART / "score_distribution.png", dpi=120); plt.close(fig)

    cm = metrics["test"]["confusion_matrix"]
    fig, ax = plt.subplots(figsize=(4, 3.6))
    m = np.array([[cm["tn"], cm["fp"]], [cm["fn"], cm["tp"]]])
    ax.imshow(m, cmap="Blues")
    for i in range(2):
        for j in range(2):
            ax.text(j, i, m[i, j], ha="center", va="center", fontsize=14)
    ax.set_xticks([0, 1], ["pred normal", "pred anômala"]); ax.set_yticks([0, 1], ["real normal", "real anômala"])
    fig.tight_layout(); fig.savefig(ART / "confusion_matrix.png", dpi=120); plt.close(fig)

    print(json.dumps({k: metrics[k] for k in ("threshold", "test", "test_recall_by_anomaly_type",
                                               "baseline_latency_p95_rule", "parity_json_vs_sklearn")}, indent=2))


if __name__ == "__main__":
    main()
