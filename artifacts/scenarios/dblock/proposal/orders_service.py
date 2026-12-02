"""Orders service (production 2.4.0): summary of today's orders with items and totals."""

import time

# Transient "database is locked" errors (SQLite writer holding the lock) are retried
# with a short exponential backoff. Total extra wait on the failing path is ~0.75 s.
_MAX_ATTEMPTS = 5
_BASE_DELAY_S = 0.05


def _is_lock_error(exc):
    msg = str(exc).lower()
    return (
        "database is locked" in msg
        or "database table is locked" in msg
        or "database is busy" in msg
    )


def _read_orders_summary(db):
    orders = db.execute(
        "SELECT o.id, c.name, o.created_at FROM orders o JOIN customers c ON c.id = o.customer_id ORDER BY o.id"
    ).fetchall()
    items_by_order = {}
    for order_id, sku, qty, price in db.execute(
        "SELECT order_id, sku, qty, unit_price FROM order_items ORDER BY order_id, id"
    ).fetchall():
        items_by_order.setdefault(order_id, []).append({"sku": sku, "qty": qty, "unit_price": price})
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


def get_orders_summary(db):
    attempt = 0
    while True:
        try:
            # The read is stateless, so restarting it from scratch is safe.
            return _read_orders_summary(db)
        except Exception as exc:
            attempt += 1
            if attempt >= _MAX_ATTEMPTS or not _is_lock_error(exc):
                raise
            time.sleep(_BASE_DELAY_S * (2 ** (attempt - 1)))
