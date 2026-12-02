"""Servidor HTTP real da loja (somente biblioteca padrão do Python).

    python servidor.py --porta 8077

Rotas: GET /pedidos/resumo, POST /pedidos  (JSON: {"cliente": "...", "itens": [{"sku","qtd","preco"}]})
Cada acesso é registrado em logs/acesso.jsonl (ts, método, rota, status, latência, consultas, erro):
é esse log que o AEGIS lê.
"""
import argparse
import json
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import loja

AQUI = Path(__file__).resolve().parent
LOG = AQUI / "logs" / "acesso.jsonl"
TRAVA = threading.Lock()


class Contador:
    """Conta as consultas ao banco feitas em cada acesso."""

    def __init__(self, conn):
        self.conn, self.consultas = conn, 0

    def execute(self, *a):
        self.consultas += 1
        return self.conn.execute(*a)


class Handler(BaseHTTPRequestHandler):
    def _responder(self, status, corpo, t0, db, erro=None):
        dados = json.dumps(corpo, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(dados)))
        self.end_headers()
        self.wfile.write(dados)
        reg = {"ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"), "method": self.command,
               "path": self.path, "status": status, "latency_ms": round((time.perf_counter() - t0) * 1000, 3),
               "db_queries": db.consultas if db else 0}
        if erro:
            reg["error"] = erro
        with TRAVA, open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(reg, ensure_ascii=False) + "\n")

    def _tratar(self, fn):
        t0, db = time.perf_counter(), None
        try:
            with TRAVA:
                db = Contador(self.server.conn)
                corpo = fn(db)
                self.server.conn.commit()
            self._responder(200, corpo, t0, db)
        except Exception as exc:  # noqa: BLE001 - vira HTTP 500, como num servidor real
            self._responder(500, {"erro": "erro interno"}, t0, db, f"{type(exc).__name__}: {exc}"[:200])

    def do_GET(self):
        if self.path.startswith("/pedidos/resumo"):
            return self._tratar(lambda db: loja.resumo(db))
        self._responder(404, {"erro": "não encontrado"}, time.perf_counter(), None)

    def do_POST(self):
        if self.path.startswith("/pedidos"):
            corpo = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            return self._tratar(lambda db: {"pedido": loja.criar_pedido(db, corpo.get("cliente", "anônimo"), corpo.get("itens", []))})
        self._responder(404, {"erro": "não encontrado"}, time.perf_counter(), None)

    def log_message(self, *a):
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--porta", type=int, default=8077)
    a = ap.parse_args()
    LOG.parent.mkdir(exist_ok=True)
    srv = ThreadingHTTPServer(("127.0.0.1", a.porta), Handler)
    srv.conn = loja.conectar(str(AQUI / "loja.db"))
    print(f"loja no ar em http://127.0.0.1:{a.porta}  (log: {LOG})", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
