"""Gera tráfego real (HTTP) contra a loja.

    python carga.py --segundos 120            # uso normal
    python carga.py --brinde                  # um cliente faz um pedido com brinde (item sem preço)
"""
import argparse
import json
import random
import time
import urllib.error
import urllib.request


def chamar(base, metodo, rota, corpo=None):
    dados = json.dumps(corpo).encode() if corpo is not None else None
    req = urllib.request.Request(base + rota, data=dados, method=metodo, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def pedido_normal(rnd):
    return {"cliente": f"cliente-{rnd.randint(1, 50)}",
            "itens": [{"sku": f"SKU-{rnd.randint(100, 999)}", "qtd": rnd.randint(1, 3), "preco": round(rnd.uniform(5, 200), 2)}
                      for _ in range(rnd.randint(1, 4))]}


def trafego(base, segundos, por_segundo=12, parar=None, seed=1):
    rnd, fim = random.Random(seed), time.time() + segundos
    while time.time() < fim and not (parar and parar()):
        t0 = time.time()
        for _ in range(por_segundo):
            if rnd.random() < 0.8:
                chamar(base, "GET", "/pedidos/resumo")
            else:
                chamar(base, "POST", "/pedidos", pedido_normal(rnd))
        time.sleep(max(0.0, 1 - (time.time() - t0)))


def brinde(base):
    return chamar(base, "POST", "/pedidos", {"cliente": "cliente-promo", "itens": [
        {"sku": "SKU-321", "qtd": 1, "preco": 59.9}, {"sku": "BRINDE-CANECA", "qtd": 1, "preco": None}]})


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8077")
    ap.add_argument("--segundos", type=int, default=120)
    ap.add_argument("--brinde", action="store_true")
    a = ap.parse_args()
    if a.brinde:
        print("pedido com brinde enviado:", brinde(a.base))
    else:
        trafego(a.base, a.segundos)
