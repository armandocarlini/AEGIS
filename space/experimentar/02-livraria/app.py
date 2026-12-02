"""Meu projeto: uma livraria online (exemplo do Laboratório AEGIS).

Como o Laboratório usa este arquivo:
- setup(db): cria as tabelas e os dados iniciais (roda uma vez ao ligar).
- handle(db, request): atende um acesso e devolve uma resposta (dict com "status").
- make_request(i, rng): gera um acesso normal de um usuário (usado no tráfego).
- make_bad_request(rng): opcional; gera um acesso com dado estranho (usado no estresse).

`db` funciona como uma conexão sqlite3: db.execute(sql, parametros).
Se handle() levantar uma exceção, o acesso vira um erro HTTP 500.
Este exemplo tem alguns bugs escondidos. Provoque estresse e veja o que aparece.
"""


def setup(db):
    db.execute("CREATE TABLE livros (id INTEGER PRIMARY KEY, titulo TEXT, preco REAL, estoque INTEGER)")
    db.execute("CREATE TABLE pedidos (id INTEGER PRIMARY KEY, livro_id INTEGER, qtd INTEGER, total REAL)")
    for i in range(1, 41):
        db.execute("INSERT INTO livros VALUES (?, ?, ?, ?)", (i, f"Livro {i}", 20.0 + i, 100))


def handle(db, request):
    acao = request["acao"]

    if acao == "buscar":
        termo = request["termo"]
        livros = db.execute(
            "SELECT id, titulo, preco FROM livros WHERE titulo LIKE ?", (f"%{termo}%",)
        ).fetchall()
        return {"status": 200, "livros": livros}

    if acao == "comprar":
        preco, estoque = db.execute(
            "SELECT preco, estoque FROM livros WHERE id = ?", (request["livro_id"],)
        ).fetchone()
        qtd = request["qtd"]
        db.execute("UPDATE livros SET estoque = ? WHERE id = ?", (estoque - qtd, request["livro_id"]))
        total = preco * qtd
        db.execute("INSERT INTO pedidos (livro_id, qtd, total) VALUES (?, ?, ?)", (request["livro_id"], qtd, total))
        return {"status": 200, "total": total}

    if acao == "relatorio":
        relatorio = []
        for livro_id, titulo in db.execute("SELECT id, titulo FROM livros").fetchall():
            vendidos = db.execute(
                "SELECT COALESCE(SUM(qtd), 0) FROM pedidos WHERE livro_id = ?", (livro_id,)
            ).fetchone()[0]
            relatorio.append((titulo, vendidos))
        return {"status": 200, "relatorio": relatorio}

    return {"status": 400, "erro": "ação desconhecida"}


def make_request(i, rng):
    r = rng.random()
    if r < 0.6:
        return {"acao": "buscar", "termo": str(int(rng.integers(1, 41)))}
    if r < 0.95:
        return {"acao": "comprar", "livro_id": int(rng.integers(1, 41)), "qtd": int(rng.integers(1, 3))}
    return {"acao": "relatorio"}


def make_bad_request(rng):
    estranhos = [
        {"acao": "comprar", "livro_id": 999, "qtd": 1},   # livro que não existe
        {"acao": "comprar", "livro_id": 3, "qtd": None},  # quantidade vazia
        {"acao": "buscar"},                               # busca sem termo
    ]
    return estranhos[int(rng.integers(0, len(estranhos)))]
