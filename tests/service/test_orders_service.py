"""FIXED validation suite for the orders service (written by the project author, never by the agent).

The service under test is chosen by env var AEGIS_SERVICE_FILE (defaults to the production code of
the "growth" scenario). Expected values are computed independently from raw SQL.

Besides the contract tests, there is one regression test per kind of production incident in the
demo (query growth, unexpected data, transient database lock). A candidate fix is accepted only if
the whole suite passes.
"""
import os
import sqlite3
from pathlib import Path

import pytest

from src.demo_api import InstrumentedDB, build_db, load_service

ROOT = Path(__file__).resolve().parents[2]
SERVICE_FILE = Path(os.environ.get("AEGIS_SERVICE_FILE", ROOT / "src/scenarios/growth/orders_service.py"))
MAX_QUERIES = 3  # O(1) queries regardless of number of orders (orders + items, plus 1 spare)


@pytest.fixture(scope="module")
def service():
    return load_service(SERVICE_FILE)


def expected(conn):
    out = []
    for oid, name, created in conn.execute(
            "SELECT o.id, c.name, o.created_at FROM orders o JOIN customers c ON c.id=o.customer_id ORDER BY o.id"):
        items = [{"sku": s, "qty": q, "unit_price": p} for s, q, p in conn.execute(
            "SELECT sku, qty, unit_price FROM order_items WHERE order_id=? ORDER BY id", (oid,))]
        out.append({"order_id": oid, "customer": name, "created_at": created, "items": items,
                    "total": round(sum(i["qty"] * (i["unit_price"] or 0) for i in items), 2)})
    return out


def run(service, conn):
    db = InstrumentedDB(conn, query_cost_ms=0)
    return service.get_orders_summary(db), db.queries


# ---------------- contract ----------------
def test_contract_and_values(service):
    conn = build_db()
    body, _ = run(service, conn)
    assert body == expected(conn)
    assert all(set(o) == {"order_id", "customer", "created_at", "items", "total"} for o in body)
    assert [o["order_id"] for o in body] == sorted(o["order_id"] for o in body)


def test_empty_database(service):
    body, _ = run(service, build_db(n_orders=0))
    assert body == []


def test_order_without_items_and_multiple_orders(service):
    conn = build_db(n_orders=3)
    conn.execute("DELETE FROM order_items WHERE order_id = 2")
    body, _ = run(service, conn)
    assert len(body) == 3
    assert body[1]["items"] == [] and body[1]["total"] == 0
    assert body == expected(conn)


def test_item_order_preserved(service):
    conn = build_db(n_orders=2)
    conn.execute("INSERT INTO order_items VALUES (900, 1, 'SKU-Z', 1, 1.0)")
    conn.execute("INSERT INTO order_items VALUES (901, 1, 'SKU-A', 2, 2.5)")
    body, _ = run(service, conn)
    assert body == expected(conn)


# ---------------- incident: usage growth (N+1 queries) ----------------
@pytest.mark.parametrize("n_orders", [5, 200])
def test_regression_query_count_is_constant(service, n_orders):
    """Query count must not grow with the number of orders."""
    _, queries = run(service, build_db(n_orders=n_orders))
    assert queries <= MAX_QUERIES, f"{queries} queries for {n_orders} orders (limit {MAX_QUERIES})"


# ---------------- incident: unexpected data (gift item without price) ----------------
def test_regression_item_without_price(service):
    """A free gift item has unit_price NULL: the summary must still work and count it as 0."""
    conn = build_db(n_orders=2)
    conn.execute("INSERT INTO order_items VALUES (950, 1, 'BRINDE-CANECA', 1, NULL)")
    body, _ = run(service, conn)
    order = body[0]
    gift = [i for i in order["items"] if i["sku"] == "BRINDE-CANECA"]
    assert len(gift) == 1 and gift[0]["qty"] == 1 and gift[0]["unit_price"] in (None, 0, 0.0)
    paid = sum(i["qty"] * i["unit_price"] for i in order["items"] if i["unit_price"])
    assert order["total"] == round(paid, 2)


# ---------------- incident: transient database lock ----------------
class FlakyDB(InstrumentedDB):
    """The first `failures` queries fail with 'database is locked', then the database recovers."""

    def __init__(self, conn, failures):
        super().__init__(conn, query_cost_ms=0)
        self.failures = failures

    def execute(self, sql, params=()):
        self.queries += 1
        if self.failures > 0:
            self.failures -= 1
            raise sqlite3.OperationalError("database is locked")
        return self.conn.execute(sql, params)


def test_regression_transient_lock_is_retried(service):
    """A short lock (2 failed attempts) must not turn into an HTTP 500."""
    conn = build_db(n_orders=4)
    body = service.get_orders_summary(FlakyDB(conn, failures=2))
    assert body == expected(conn)
