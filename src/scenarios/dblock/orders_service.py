"""Orders service (production 2.4.0): summary of today's orders with items and totals."""


def get_orders_summary(db):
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
