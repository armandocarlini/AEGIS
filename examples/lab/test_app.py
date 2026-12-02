"""Testes do meu projeto. O Laboratório roda estes testes antes de aplicar uma mudança."""
import sqlite3

import app


def novo_banco():
    db = sqlite3.connect(":memory:")
    app.setup(db)
    return db


def test_buscar_encontra_livro():
    r = app.handle(novo_banco(), {"acao": "buscar", "termo": "Livro 1"})
    assert r["status"] == 200 and len(r["livros"]) > 0


def test_comprar_calcula_total():
    r = app.handle(novo_banco(), {"acao": "comprar", "livro_id": 2, "qtd": 2})
    assert r["status"] == 200 and r["total"] == 44.0


def test_relatorio_lista_todos_os_livros():
    r = app.handle(novo_banco(), {"acao": "relatorio"})
    assert len(r["relatorio"]) == 40
