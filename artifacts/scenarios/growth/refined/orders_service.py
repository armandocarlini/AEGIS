"""Orders service (production 2.4.0): summary of today's orders with items and totals."""
import sqlite3
import time

# Maximum number of order ids sent in one IN (...) list. Keeps each statement under
# SQLite's bound-parameter limit (999 on older builds).
_ITEMS_CHUNK = 500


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
    # One query for the orders, plus one query for their items per chunk of up to
    # _ITEMS_CHUNK orders. Items are filtered by the order ids returned above (never
    # a full scan of order_items, which grows with every order) and grouped by order
    # in Python, instead of one query per order (N+1).
    orders = _fetch(
        db, "SELECT o.id, c.name, o.created_at FROM orders o JOIN customers c ON c.id = o.customer_id ORDER BY o.id"
    )
    if not orders:
        return []
    order_ids = [oid for oid, _, _ in orders]
    items_by_order = {}
    for start in range(0, len(order_ids), _ITEMS_CHUNK):
        chunk = order_ids[start:start + _ITEMS_CHUNK]
        placeholders = ",".join("?" for _ in chunk)
        item_rows = _fetch(
            db,
            "SELECT order_id, sku, qty, unit_price FROM order_items "
            f"WHERE order_id IN ({placeholders}) ORDER BY order_id, id",
            tuple(chunk),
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
