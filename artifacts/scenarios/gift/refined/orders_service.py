"""Orders service (production 2.4.0): summary of today's orders with items and totals."""
import logging
import sqlite3
import time

logger = logging.getLogger(__name__)


def _fetch(db, sql, params=()):
    """Run a query, retrying a few times if the database is temporarily locked."""
    for attempt in range(4):
        try:
            return db.execute(sql, params).fetchall()
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc) or attempt == 3:
                raise
            time.sleep(0.002 * (attempt + 1))


def _line_total(order_id, item):
    """Line amount for one item; a missing (NULL) qty or unit_price contributes 0 and is logged for data correction."""
    qty = item["qty"]
    price = item["unit_price"]
    if qty is None or price is None:
        logger.warning(
            "pedido %s: item sku=%s com qty ou unit_price ausente (qty=%r, unit_price=%r); "
            "contribuindo com 0 ao total. Corrigir o dado na origem.",
            order_id, item["sku"], qty, price,
        )
        return 0
    return qty * price


def get_orders_summary(db):
    orders = _fetch(
        db, "SELECT o.id, c.name, o.created_at FROM orders o JOIN customers c ON c.id = o.customer_id ORDER BY o.id"
    )
    items_by_order = {}
    for order_id, sku, qty, price in _fetch(
        db, "SELECT order_id, sku, qty, unit_price FROM order_items ORDER BY order_id, id"
    ):
        items_by_order.setdefault(order_id, []).append({"sku": sku, "qty": qty, "unit_price": price})
    result = []
    for oid, name, created in orders:
        items = items_by_order.get(oid, [])
        result.append({
            "order_id": oid,
            "customer": name,
            "created_at": created,
            "items": items,
            "total": round(sum(_line_total(oid, i) for i in items), 2),
        })
    return result
