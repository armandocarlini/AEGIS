import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import loja  # noqa: E402


def banco():
    return loja.conectar(":memory:")


def test_resumo_calcula_total():
    db = banco()
    loja.criar_pedido(db, "ana", [{"sku": "A", "qtd": 2, "preco": 10.0}, {"sku": "B", "qtd": 1, "preco": 5.5}])
    assert loja.resumo(db)[0]["total"] == 25.5


def test_resumo_vazio():
    assert loja.resumo(banco()) == []


def test_pedido_sem_itens():
    db = banco()
    loja.criar_pedido(db, "bia", [])
    assert loja.resumo(db)[0]["total"] == 0


def test_brinde_sem_preco_nao_altera_total():
    db = banco()
    loja.criar_pedido(db, "bia", [
        {"sku": "A", "qtd": 2, "preco": 10.0},
        {"sku": "brinde", "qtd": 1},
    ])
    assert loja.resumo(db)[0]["total"] == 20.0
