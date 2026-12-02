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
    # Two queries in total, whatever the number of orders. Items are fetched in one
    # pass and grouped by order in Python, instead of one query per order (N+1),
    # whose cost grows with the number of orders placed during the day.
    orders = _fetch(
        db, "SELECT o.id, c.name, o.created_at FROM orders o JOIN customers c ON c.id = o.customer_id ORDER BY o.id"
    )
    if not orders:
        return []
    items_by_order = {}
    item_rows = _fetch(
        db, "SELECT order_id, sku, qty, unit_price FROM order_items ORDER BY order_id, id"
    )
    for order_id, sku, qty, price in item_rows:
        items_by_order.setdefault(order_id, []).append(
            {"sku": sku, "qty": qty, "unit_price": price}
        )
    result = []
    for oid, name, created in orders:
        items = items_by_order.get(oid, [])
        result.append({
            "order_id": oid,
            "customer": name,
            "created_at": created,
            "items": items,
            "total": round(sum(i["qty"] * (i["unit_price"] or 0) for i in items), 2),
        })
    return result
