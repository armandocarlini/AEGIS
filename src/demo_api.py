"""Demo API: fictitious online store "orders-api" on SQLite, with instrumentation.

The deployable unit is a single file `orders_service.py` exposing `get_orders_summary(db)`
(the handler behind GET /orders/summary: today's orders with items and totals). This module
owns the database, the instrumentation (query counter, simulated network round trip to the
database, injected database faults) and the HTTP-like wrapper; the developer agent never edits it.

Cost model (same as src/data.py): each request pays a base handler cost (lognormal, median 6 ms)
plus 0.8 ms per DB query. Locally it is implemented as busy-wait; in the browser (Pyodide,
cost_mode="add") the same modelled cost is added arithmetically so the page does not freeze.
Query counts, HTTP statuses and error messages are always real.
"""
from __future__ import annotations

import importlib.util
import logging
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

from src.cost_model import BASE_COST_MEDIAN_MS, QUERY_COST_MS


def _spin(ms: float):
    end = time.perf_counter() + ms / 1000.0
    while time.perf_counter() < end:
        pass


class InstrumentedDB:
    """Wraps a sqlite3 connection: counts queries, simulates the network round trip and can
    inject transient 'database is locked' faults (e.g. a backup job holding a lock)."""

    def __init__(self, conn: sqlite3.Connection, query_cost_ms: float = QUERY_COST_MS,
                 fail_rate: float = 0.0, rng=None):
        self.conn, self.query_cost_ms, self.queries = conn, query_cost_ms, 0
        self.fail_rate, self.rng = fail_rate, rng

    def execute(self, sql, params=()):
        self.queries += 1
        if self.query_cost_ms:
            _spin(self.query_cost_ms)
        if self.fail_rate and self.rng is not None and self.rng.random() < self.fail_rate:
            raise sqlite3.OperationalError("database is locked")
        return self.conn.execute(sql, params)


def build_db(n_orders: int = 25, seed: int = 7) -> sqlite3.Connection:
    """Fictitious data. Some orders deliberately have no items (edge case)."""
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.executescript("""
        CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
        CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL, created_at TEXT NOT NULL);
        CREATE TABLE order_items (id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL, sku TEXT, qty INTEGER, unit_price REAL);
    """)
    for c in range(1, 9):
        conn.execute("INSERT INTO customers VALUES (?, ?)", (c, f"Cliente Ficticio {c}"))
    add_orders(conn, n_orders, np.random.default_rng(seed))
    return conn


def add_orders(conn: sqlite3.Connection, n: int, rng, gift: bool = False) -> None:
    """Insert n new orders (what customers do while the store is in production).
    gift=True adds one order containing a free gift item whose unit_price is NULL."""
    next_order = (conn.execute("SELECT COALESCE(MAX(id), 0) FROM orders").fetchone()[0]) + 1
    next_item = (conn.execute("SELECT COALESCE(MAX(id), 0) FROM order_items").fetchone()[0]) + 1
    for o in range(next_order, next_order + n):
        conn.execute("INSERT INTO orders VALUES (?, ?, ?)", (o, int(rng.integers(1, 9)), f"2026-11-26T{8 + o % 12:02d}:00:00"))
        for _ in range(int(rng.integers(0, 5))):
            conn.execute("INSERT INTO order_items VALUES (?, ?, ?, ?, ?)",
                         (next_item, o, f"SKU-{int(rng.integers(100, 999))}", int(rng.integers(1, 4)),
                          round(float(rng.uniform(5, 200)), 2)))
            next_item += 1
    if gift:
        o = next_order + n
        conn.execute("INSERT INTO orders VALUES (?, ?, ?)", (o, int(rng.integers(1, 9)), "2026-11-26T12:00:00"))
        conn.execute("INSERT INTO order_items VALUES (?, ?, ?, ?, ?)", (next_item, o, "SKU-100", 2, 49.9))
        conn.execute("INSERT INTO order_items VALUES (?, ?, ?, ?, ?)", (next_item + 1, o, "BRINDE-CANECA", 1, None))
    conn.commit()


def load_service(path: Path):
    spec = importlib.util.spec_from_file_location(f"orders_service_{abs(hash(str(path)))}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Capture(logging.Handler):
    """Collects the warnings the service logs during one request into its structured log record."""

    def __init__(self):
        super().__init__(logging.WARNING)
        self.messages: list[str] = []

    def emit(self, record):
        self.messages.append(record.getMessage()[:160])


def handle_request(service, conn, rng, cost_mode: str = "spin", fail_rate: float = 0.0) -> tuple[dict, object]:
    """GET /orders/summary -> (structured log record, response body)."""
    spin = cost_mode == "spin"
    db = InstrumentedDB(conn, QUERY_COST_MS if spin else 0.0, fail_rate, rng)
    base = float(rng.lognormal(np.log(BASE_COST_MEDIAN_MS), 0.3))
    t0 = time.perf_counter()
    if spin:
        _spin(base)
    # Waits requested by the service (e.g. retry backoff) must cost exactly what was asked:
    # locally a precise busy-wait (Windows sleep has ~15 ms granularity); in the browser they are
    # accounted as latency without blocking the page.
    error, slept, real_sleep = None, [0.0], time.sleep
    if spin:
        time.sleep = lambda s: _spin(max(float(s), 0.0) * 1000)
    else:
        time.sleep = lambda s: slept.__setitem__(0, slept[0] + max(float(s), 0.0))
    cap, root = _Capture(), logging.getLogger()
    root.addHandler(cap)
    try:
        body, status = service.get_orders_summary(db), 200
    except Exception as exc:  # noqa: BLE001 - surfaced as HTTP 500
        error = f"{type(exc).__name__}: {exc}"[:160]
        body, status = {"error": type(exc).__name__}, 500
    finally:
        time.sleep = real_sleep
        root.removeHandler(cap)
    latency = (time.perf_counter() - t0) * 1000
    if not spin:
        latency += base + db.queries * QUERY_COST_MS + slept[0] * 1000
    rec = {"endpoint": "GET /orders/summary", "status": status, "latency_ms": round(latency, 3), "db_queries": db.queries}
    if error:
        rec["error"] = error
    if cap.messages:
        rec["warnings"] = cap.messages[:3]
    return rec, body


def window_features(logs: list[dict]) -> dict:
    lat = np.array([r["latency_ms"] for r in logs])
    return {"latency_mean_ms": round(float(lat.mean()), 3),
            "latency_p95_ms": round(float(np.percentile(lat, 95)), 3),
            "error_rate": round(float(np.mean([r["status"] >= 500 for r in logs])), 4),
            "db_queries_mean": round(float(np.mean([r["db_queries"] for r in logs])), 3),
            "request_count": len(logs)}


T0 = datetime(2026, 11, 26, 10, 0, 0, tzinfo=timezone.utc)  # logical clock of the demo
WINDOW_S = 10


def run_window(service, conn, rng, window: int, version: str, cost_mode: str = "spin",
               fail_rate: float = 0.0) -> list[dict]:
    """One logical 10 s window: Poisson(30)+5 requests, each with a structured log record."""
    n = int(rng.poisson(30)) + 5
    logs = []
    for i in range(n):
        rec, _ = handle_request(service, conn, rng, cost_mode, fail_rate)
        ts = T0 + timedelta(seconds=window * WINDOW_S + i * WINDOW_S / n)
        logs.append({"ts": ts.isoformat(timespec="milliseconds").replace("+00:00", "Z"), **rec,
                     "window": window, "version": version})
    return logs
