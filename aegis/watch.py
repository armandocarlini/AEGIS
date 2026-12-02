"""Follow a real access log, score every window with the project's model and open incidents.

An incident is opened after 2 consecutive anomalous windows. It is written to .aegis/incidents/
as JSON (for the agent) and Markdown (for people), with metrics, baseline, error messages and
sample log lines. Optionally it calls a function (e.g. the fix step) when an incident opens.
"""
from __future__ import annotations

import json
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from aegis.logs import LogParser, features, window_of
from aegis.model import assess
from aegis.ui import say

OPEN_AFTER = 2


def _write_incident(model, feats, s, reasons, recs, out_dir: Path, log_path) -> Path:
    now = datetime.now(timezone.utc)
    inc_id = f"INC-{now:%Y%m%d-%H%M%S}"
    errors = Counter(r["msg"] for r in recs if r.get("msg") and r["status"] >= 500)
    paths = Counter(r.get("path") for r in recs if r["status"] >= 500 and r.get("path"))
    sample = [r for r in recs if r["status"] >= 500][:3] + [r for r in recs if r["status"] < 500][:3]
    inc = {"id": inc_id, "detected_at": now.isoformat(timespec="seconds"), "log": str(log_path),
           "anomaly_score": round(s, 4), "threshold": round(model["threshold"], 4), "consecutive_anomalous_windows": OPEN_AFTER,
           "reasons": reasons, "window_s": model["window_s"], "features": {k: round(v, 3) for k, v in feats.items()},
           "baseline_features": {k: round(v, 3) for k, v in model["baseline"].items()},
           "http_status_observed": sorted({r["status"] for r in recs}),
           "error_messages": [{"message": m, "count": n} for m, n in errors.most_common(5)],
           "failing_paths": [{"path": p, "count": n} for p, n in paths.most_common(5)],
           "sample_records": sample}
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{inc_id}.json").write_text(json.dumps(inc, indent=2, default=str), encoding="utf-8")
    md = [f"# {inc_id}", "", f"Detectado em {inc['detected_at']} a partir de `{Path(log_path).name}`.", "",
          f"{OPEN_AFTER} intervalos anormais seguidos. Na última janela, o Isolation Forest deu "
          f"score {inc['anomaly_score']} (limite {inc['threshold']}). Sinais ativos: {', '.join(reasons)}.", "",
          "| métrica | agora | normal |", "|---|---|---|"]
    md += [f"| {k} | {inc['features'][k]} | {inc['baseline_features'].get(k, '')} |" for k in inc["features"]]
    if inc["error_messages"]:
        md += ["", "Erros nos logs:"] + [f"- `{e['message']}` ({e['count']}x)" for e in inc["error_messages"]]
    (out_dir / f"{inc_id}.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return out_dir / f"{inc_id}.json"


def describe(model, f) -> str:
    parts = [f"{f['latency_mean_ms']:6.0f} ms", f"erros {f['error_rate'] * 100:4.0f}%", f"{f['request_count']:4.0f} acessos"]
    if "db_queries_mean" in f:
        parts.insert(1, f"{f['db_queries_mean']:5.1f} consultas")
    return "  ".join(parts)


def watch(log_path, model: dict, out_dir=".aegis/incidents", from_start=False, once=False,
          on_incident=None, stop=None, verbose=True, on_window=None, on_ready=None):
    """Tail the log. Returns the path of the incident file if one was opened (and on_incident is None)."""
    size, minreq = model["window_s"], model.get("min_requests", 3)
    parser, buf, done, consecutive = LogParser(), {}, set(), 0
    log_path = Path(log_path)
    while not log_path.exists():
        if stop and stop():
            return None
        time.sleep(0.5)
    f = open(log_path, encoding="utf-8", errors="replace")
    if not from_start:
        first = f.readline()
        if first:
            parser.parse(first)  # keeps CSV header / detects format
        f.seek(0, 2)
    last_w = None
    try:
        if on_ready:
            on_ready()
        while True:
            line = f.readline()
            if line:
                r = parser.parse(line)
                if r:
                    w = window_of(r["ts"], size)
                    if w not in done:
                        buf.setdefault(w, []).append(r)
                continue
            if once:
                ready = sorted(buf)
            else:
                ready = sorted(w for w in buf if (w + 1) * size + 1.5 < time.time())
            for w in ready:
                recs = buf.pop(w)
                done.add(w)
                if len(recs) < minreq:
                    continue
                feat = features(recs, model["features"])
                s, why = assess(model, feat)
                bad = bool(why)
                consecutive = consecutive + 1 if bad else 0
                if on_window:
                    on_window(w * size, feat, s, why)
                if verbose:
                    hhmm = datetime.fromtimestamp(w * size).strftime("%H:%M:%S")
                    say(f"{hhmm}  {describe(model, feat)}   {('ANORMAL (' + ', '.join(why) + ')') if bad else 'normal'}", "r" if bad else "g")
                    for e in {r['msg'] for r in recs if r.get('msg') and r['status'] >= 500}:
                        say(f"           ↳ {e}", "r")
                if consecutive >= OPEN_AFTER:
                    path = _write_incident(model, feat, s, why, recs, Path(out_dir), log_path)
                    say(f"\n!! ALERTA: incidente aberto ({path.stem}). Relatório: {path.with_suffix('.md')}", "r", "h")
                    consecutive = 0
                    if on_incident is None:
                        return path
                    on_incident(path)
                last_w = w
            if once:
                return None
            if stop and stop():
                return None
            time.sleep(0.4)
    finally:
        f.close()
