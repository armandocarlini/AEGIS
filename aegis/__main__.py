"""AEGIS para projetos reais.

  python -m aegis demo                                    # ciclo completo num projeto real de exemplo
  python -m aegis learn --logs logs/acesso.jsonl          # aprende o normal do SEU projeto
  python -m aegis watch --logs logs/acesso.jsonl          # vigia o log ao vivo e abre incidentes
  python -m aegis fix --project . --incident .aegis/incidents/INC-....json --test "python -m pytest -q"
  python -m aegis watch --logs ... --fix --project . --test "..."   # vigiar e depurar ao abrir incidente
  python -m aegis proxy --porta 8080 --destino 3000 --logs logs/acesso.jsonl   # telemetria sem mudar o código
  python -m aegis formatos                                # formatos de log aceitos
"""
from __future__ import annotations

import argparse
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

from aegis import logs as logs_mod
from aegis.fix import fix
from aegis.model import assess, learn, load
from aegis.ui import say, title
from aegis.watch import OPEN_AFTER, describe, watch

ROOT = Path(__file__).resolve().parents[1]


def cmd_learn(a):
    m = learn(a.logs, a.model, window=a.janela)
    title("Normal aprendido")
    say(f"{m['trained_windows']} intervalos para treinar + {m['calibration_windows']} para calibrar o limite ({m['window_s']} s cada)")
    say(f"métricas: {', '.join(m['features'])}")
    say(f"limite de alerta: {m['threshold']:.3f}   modelo salvo em {a.model}", "g")


def cmd_watch(a):
    m = load(a.model)
    title(f"Vigiando {a.logs} (intervalos de {m['window_s']} s; Ctrl+C para sair)")
    on_inc = None
    if a.fix:
        on_inc = lambda p: fix(a.project, p, a.test, approver=a.revisor)  # noqa: E731
    try:
        watch(a.logs, m, from_start=a.do_inicio, once=a.uma_vez, on_incident=on_inc or (lambda p: None))
    except KeyboardInterrupt:
        say("\nencerrado.")


def cmd_fix(a):
    ok = fix(a.project, a.incident, a.test, approver=a.revisor, auto_approve=a.sim)
    sys.exit(0 if ok else 1)


def cmd_proxy(a):
    from aegis.proxy import TelemetryProxy

    proxy = TelemetryProxy(a.porta, a.destino, a.logs, target_host=a.host)
    title(f"Proxy do AEGIS: http://127.0.0.1:{proxy.port} → {a.host}:{a.destino}")
    say(f"cada acesso vira uma linha em {a.logs}. Aponte os clientes para a porta {proxy.port}. Ctrl+C para sair.")
    try:
        proxy.serve_forever()
    except KeyboardInterrupt:
        say("
encerrado.")
    finally:
        proxy.server.server_close()


def cmd_formatos(_):
    say(logs_mod.__doc__)


# ---------------- demo: a REAL project, real HTTP traffic, real files ----------------
def _port_open(port):
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def _start_server(dest, port):
    if _port_open(port):
        raise SystemExit(f"a porta {port} já está em uso. Escolha outra com --porta.")
    p = subprocess.Popen([sys.executable, "servidor.py", "--porta", str(port)], cwd=dest, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(50):
        if p.poll() is not None:
            break
        if _port_open(port):
            return p
        time.sleep(0.2)
    if p.poll() is None:
        p.terminate()
        p.wait()
    raise SystemExit("o servidor da loja não subiu")


def _demo_destination(dest: Path) -> Path:
    if not dest.exists():
        return dest
    if not (dest / ".aegis-demo").is_file():
        raise SystemExit(f"{dest} já existe e não é uma pasta de demonstração do AEGIS")
    n = 2
    while (candidate := dest.with_name(f"{dest.name}-{n}")).exists():
        n += 1
    return candidate


def cmd_demo(a):
    sys.path.insert(0, str(ROOT / "examples" / "loja_real"))
    import carga  # noqa: E402 (example traffic generator)

    dest = _demo_destination(Path(a.pasta).resolve())
    shutil.copytree(ROOT / "examples" / "loja_real", dest, ignore=shutil.ignore_patterns("__pycache__", "logs", "*.db"))
    (dest / ".aegis-demo").write_text("pasta criada por python -m aegis demo\n", encoding="utf-8")
    (dest / ".gitignore").write_text("logs/\n*.db\n.aegis/\n__pycache__/\n.aegis-demo\n", encoding="utf-8")
    if shutil.which("git"):
        for args in (["init", "-q"], ["config", "user.name", "AEGIS demo"], ["config", "user.email", "demo@aegis.local"],
                     ["add", "."], ["commit", "-qm", "loja v1"]):
            subprocess.run(["git", *args], cwd=dest, check=True)
    base, port, log = f"http://127.0.0.1:{a.porta}", a.porta, dest / "logs" / "acesso.jsonl"
    stop = threading.Event()
    srv = _start_server(dest, port)
    title(f"Projeto real no ar: {base}  (pasta {dest})")
    say("servidor HTTP de verdade, banco SQLite em arquivo, log em logs/acesso.jsonl")
    traffic = threading.Thread(target=carga.trafego, args=(base, 10 ** 6), kwargs={"parar": stop.is_set}, daemon=True)
    event = threading.Timer(
        a.janela * 4,
        lambda: say(f"\n## EVENTO EM PRODUÇÃO: pedido com brinde enviado (HTTP {carga.brinde(base)}).\n", "y"),
    )
    try:
        traffic.start()
        title(f"1. Aprendendo o normal da loja ({a.aprender} s de tráfego real)")
        for t in range(a.aprender, 0, -10):
            say(f"  … {t} s", "d")
            time.sleep(min(10, t))
        model_path = dest / ".aegis" / "model.json"
        m = learn(log, model_path, window=a.janela)
        say(f"✓ normal aprendido: {m['trained_windows'] + m['calibration_windows']} intervalos, limite {m['threshold']:.3f}", "g")

        title("2. Vigiando. Em alguns segundos um cliente faz um pedido com brinde (item sem preço).")
        deadline = time.monotonic() + a.janela * 15 + 5
        event.start()
        incident = watch(log, m, out_dir=dest / ".aegis" / "incidents", stop=lambda: time.monotonic() >= deadline)
        if incident is None:
            raise SystemExit("o demo terminou sem detectar o incidente. Confira o log da loja.")

        title("3. Debug: o agente corrige numa cópia, os testes do projeto validam, você decide")
        approved = fix(dest, incident, f'"{sys.executable}" -m pytest -q', approver=a.revisor, auto_approve=a.sim,
                       agent="none" if a.correcao_exemplo else "auto", recorded=ROOT / "examples" / "loja_real_fix")
        if not approved:
            if a.sim:
                raise SystemExit(1)
            return
        title("4. Publicando a correção (reiniciando o servidor) e verificando em produção")
        srv.terminate(); srv.wait(5)
        srv = _start_server(dest, port)
        t0 = time.time()
        time.sleep(a.janela * 6 + 2)
        recs = [r for r in logs_mod.read_records(log) if r["ts"] >= t0 + 0.5]
        groups = logs_mod.group_windows(recs, m["window_s"])
        flags = []
        for k in sorted(groups)[:-1]:
            if len(groups[k]) >= m.get("min_requests", 3):
                f = logs_mod.features(groups[k], m["features"])
                flags.append(bool(assess(m, f)[1]))
                say(f"  {describe(m, f)}   {'ANORMAL' if flags[-1] else 'normal'}", "r" if flags[-1] else "g")
        bad = any(all(flags[i:i + OPEN_AFTER]) for i in range(len(flags) - OPEN_AFTER + 1))
        if bad:
            raise SystemExit("o problema continua após a correção")
        if len(flags) < OPEN_AFTER:
            raise SystemExit("telemetria insuficiente para verificar a correção")
        say("✓ VERIFICADO: a loja voltou ao normal", "g", "h")
    finally:
        event.cancel()
        stop.set()
        srv.terminate()
        srv.wait(5)


def main():
    ap = argparse.ArgumentParser(prog="python -m aegis", description="AEGIS: detecção de bugs em produção + debug com aprovação humana")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("learn", help="aprende o comportamento normal a partir do log do projeto")
    p.add_argument("--logs", required=True); p.add_argument("--model", default=".aegis/model.json"); p.add_argument("--janela", type=int, default=10)
    p.set_defaults(fn=cmd_learn)
    p = sub.add_parser("watch", help="vigia o log ao vivo e abre incidentes")
    p.add_argument("--logs", required=True); p.add_argument("--model", default=".aegis/model.json")
    p.add_argument("--do-inicio", action="store_true", help="lê o log desde o começo"); p.add_argument("--uma-vez", action="store_true", help="analisa e sai")
    p.add_argument("--fix", action="store_true", help="ao abrir incidente, chama o debug"); p.add_argument("--project", default=".")
    p.add_argument("--test", default=""); p.add_argument("--revisor", default="")
    p.set_defaults(fn=cmd_watch)
    p = sub.add_parser("fix", help="depura um incidente: agente numa cópia, testes, revisão humana")
    p.add_argument("--project", default="."); p.add_argument("--incident", required=True); p.add_argument("--test", default="")
    p.add_argument("--revisor", default=""); p.add_argument("--sim", action="store_true", help="aprova automaticamente se os testes passarem")
    p.set_defaults(fn=cmd_fix)
    p = sub.add_parser("demo", help="ciclo completo num projeto real de exemplo (servidor HTTP + SQLite)")
    p.add_argument("--pasta", default="aegis-demo-loja"); p.add_argument("--porta", type=int, default=8077)
    p.add_argument("--janela", type=int, default=3); p.add_argument("--aprender", type=int, default=70)
    p.add_argument("--revisor", default=""); p.add_argument("--sim", action="store_true", help="aprova automaticamente se os testes passarem")
    p.add_argument("--correcao-exemplo", action="store_true", help="usa a correção de exemplo incluída, sem rodar o Claude Code")
    p.set_defaults(fn=cmd_demo)
    p = sub.add_parser("proxy", help="proxy HTTP que grava a telemetria de um serviço sem mudar o código dele")
    p.add_argument("--porta", type=int, default=8080, help="porta onde o proxy atende")
    p.add_argument("--destino", type=int, required=True, help="porta do serviço real")
    p.add_argument("--host", default="127.0.0.1", help="host do serviço real")
    p.add_argument("--logs", default="logs/acesso.jsonl")
    p.set_defaults(fn=cmd_proxy)
    sub.add_parser("formatos", help="formatos de log aceitos").set_defaults(fn=cmd_formatos)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
