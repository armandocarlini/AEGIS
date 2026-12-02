"""Orders service (production 2.4.0): summary of today's orders with items and totals."""
import sqlite3
import time


def _fetch(db, sql, params=()):
    """Run a query, retrying a few times if the database is temporarily locked."""
    for attempt in range(4):
        try:
            return db.execute(sql, params).fetchall()
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc) or attempt == 3:
                raise
            time.sleep(0.002 * (attempt + 1))


def get_orders_summary(db):
    orders = _fetch(
        db, "SELECT o.id, c.name, o.created_at FROM orders o JOIN customers c ON c.id = o.customer_id ORDER BY o.id"
    )
    result = []
    for oid, name, created in orders:
        rows = _fetch(db, "SELECT sku, qty, unit_price FROM order_items WHERE order_id = ? ORDER BY id", (oid,))
        items = [{"sku": sku, "qty": qty, "unit_price": price} for sku, qty, price in rows]
        result.append({
            "order_id": oid,
            "customer": name,
            "created_at": created,
            "items": items,
            "total": round(sum(i["qty"] * (i["unit_price"] or 0) for i in items), 2),
        })
    return result
