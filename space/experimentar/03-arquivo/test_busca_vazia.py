"""Teste adicional para importar sobre o projeto da livraria."""
import sqlite3

import app


def test_busca_sem_resultados():
    with sqlite3.connect(":memory:") as db:
        app.setup(db)
        resposta = app.handle(db, {"acao": "buscar", "termo": "nenhum-titulo-assim"})
        assert resposta == {"status": 200, "livros": []}
