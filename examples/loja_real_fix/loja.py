"""Regras de negócio da loja com a correção de exemplo para brindes."""
import sqlite3


def conectar(caminho):
    conn = sqlite3.connect(caminho, check_same_thread=False)
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS pedidos (id INTEGER PRIMARY KEY, cliente TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS itens (id INTEGER PRIMARY KEY, pedido_id INTEGER, sku TEXT, qtd INTEGER, preco REAL);
    """)
    return conn


def criar_pedido(db, cliente, itens):
    cur = db.execute("INSERT INTO pedidos (cliente) VALUES (?)", (cliente,))
    for item in itens:
        db.execute("INSERT INTO itens (pedido_id, sku, qtd, preco) VALUES (?, ?, ?, ?)",
                   (cur.lastrowid, item["sku"], item["qtd"], item.get("preco")))
    return cur.lastrowid


def resumo(db):
    """Resumo dos pedidos com o total de cada um."""
    pedidos = db.execute("SELECT id, cliente FROM pedidos ORDER BY id DESC LIMIT 50").fetchall()
    ids = [p[0] for p in pedidos]
    itens = {}
    if ids:
        marcas = ",".join("?" * len(ids))
        for pedido_id, sku, qtd, preco in db.execute(
                f"SELECT pedido_id, sku, qtd, preco FROM itens WHERE pedido_id IN ({marcas}) ORDER BY id", ids).fetchall():
            itens.setdefault(pedido_id, []).append({"sku": sku, "qtd": qtd, "preco": preco})
    return [{"pedido": pid, "cliente": cliente, "itens": itens.get(pid, []),
             "total": round(sum(i["qtd"] * i["preco"] for i in itens.get(pid, []) if i["preco"] is not None), 2)}
            for pid, cliente in pedidos]
