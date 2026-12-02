"""Reading access logs of a real project and turning them into telemetry windows.

Supported formats (detected automatically from the first line):
- JSON Lines: one object per request. Recognised keys (first found wins):
    time:     ts, timestamp, time, @timestamp           (ISO 8601 or epoch seconds)
    latency:  latency_ms, duration_ms, response_time_ms, elapsed_ms   (milliseconds)
              request_time, response_time, duration, elapsed          (seconds)
    status:   status, status_code, http_status
    queries:  db_queries, queries, db_query_count       (optional)
    message:  error, message, msg, exception             (optional)
- CSV with a header using the same names.
- nginx "combined" log with $request_time appended at the end of each line.
"""
from __future__ import annotations

import csv
import io
import json
import math
import re
from datetime import datetime

import numpy as np

K_TS = ("ts", "timestamp", "time", "@timestamp")
K_MS = ("latency_ms", "duration_ms", "response_time_ms", "elapsed_ms", "request_time_ms")
K_S = ("request_time", "response_time", "duration", "elapsed")
K_STATUS = ("status", "status_code", "http_status")
K_DB = ("db_queries", "queries", "db_query_count")
K_MSG = ("error", "message", "msg", "exception")
NGINX = re.compile(r'^\S+ \S+ \S+ \[(?P<ts>[^\]]+)\] "(?P<req>[^"]*)" (?P<status>\d{3}) \S+'
                   r'(?: "[^"]*" "[^"]*")?(?: (?P<rt>\d+(?:\.\d+)?))?')


def _first(d: dict, keys):
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return None


def _ts(v) -> float | None:
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        pass
    s = str(v).strip().replace("Z", "+00:00")
    for fmt in (None, "%d/%b/%Y:%H:%M:%S %z"):
        try:
            return (datetime.fromisoformat(s) if fmt is None else datetime.strptime(s, fmt)).timestamp()
        except ValueError:
            continue
    return None


def _from_dict(d: dict) -> dict | None:
    ts = _ts(_first(d, K_TS))
    ms = _first(d, K_MS)
    lat = float(ms) if ms is not None else None
    if lat is None and _first(d, K_S) is not None:
        lat = float(_first(d, K_S)) * 1000
    if ts is None or lat is None:
        return None
    status = int(float(_first(d, K_STATUS) or 200))
    db = _first(d, K_DB)
    return {"ts": ts, "latency_ms": lat, "status": status, "db_queries": float(db) if db is not None else None,
            "msg": str(_first(d, K_MSG))[:200] if _first(d, K_MSG) is not None else None,
            "path": d.get("path") or d.get("url") or d.get("endpoint")}


class LogParser:
    """Stateful line parser (keeps the CSV header)."""

    def __init__(self, fmt: str = "auto"):
        self.fmt, self.header = fmt, None

    def parse(self, line: str) -> dict | None:
        line = line.strip()
        if not line:
            return None
        if self.fmt == "auto":
            self.fmt = "jsonl" if line.startswith("{") else "nginx" if NGINX.match(line) else "csv"
        if self.fmt == "jsonl":
            try:
                return _from_dict(json.loads(line))
            except (json.JSONDecodeError, ValueError, TypeError):
                return None
        if self.fmt == "nginx":
            m = NGINX.match(line)
            if not m or m["rt"] is None:
                return None
            ts = _ts(m["ts"])
            parts = m["req"].split()
            return {"ts": ts, "latency_ms": float(m["rt"]) * 1000, "status": int(m["status"]), "db_queries": None,
                    "msg": None, "path": parts[1] if len(parts) > 1 else None} if ts else None
        row = next(csv.reader(io.StringIO(line)))
        if self.header is None:
            self.header = [h.strip() for h in row]
            return None
        try:
            return _from_dict(dict(zip(self.header, row)))
        except (ValueError, TypeError):
            return None


def read_records(path, fmt: str = "auto") -> list[dict]:
    parser, out = LogParser(fmt), []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            r = parser.parse(line)
            if r:
                out.append(r)
    out.sort(key=lambda r: r["ts"])
    return out


def window_of(ts: float, size: int) -> int:
    return int(math.floor(ts / size))


def group_windows(records: list[dict], size: int) -> dict[int, list[dict]]:
    groups: dict[int, list[dict]] = {}
    for r in records:
        groups.setdefault(window_of(r["ts"], size), []).append(r)
    return groups


def features(recs: list[dict], names: list[str]) -> dict:
    lat = np.array([r["latency_ms"] for r in recs], dtype=float)
    f = {"latency_mean_ms": float(lat.mean()), "latency_p95_ms": float(np.percentile(lat, 95)),
         "error_rate": float(np.mean([r["status"] >= 500 for r in recs])), "request_count": float(len(recs))}
    if "db_queries_mean" in names:
        q = [r["db_queries"] for r in recs if r["db_queries"] is not None]
        f["db_queries_mean"] = float(np.mean(q)) if q else 0.0
    return {k: f[k] for k in names}
