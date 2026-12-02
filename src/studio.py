"""AEGIS Studio (local): the same interface as the Hugging Face Space, plus the REAL developer agent.

  python -m src.studio            # http://127.0.0.1:8770

The page detects /api/ping and switches to "agente ao vivo": the initial proposal and every reviewer
request are sent to the Claude Code CLI running on this machine (in a temporary directory that
contains only the service file, the incident and the current diagnosis). Without this server (as on
the public Space) the page replays proposals recorded from real runs.

Real projects:
  python -m src.studio --projeto caminho/aegis-project.json
  python -m src.studio --github https://github.com/usuario/repositorio

With --github (or by pasting the URL in the Laboratório after pairing) the repository is downloaded into
runtime/github/, its stack is detected, dependencies are installed and the project opens in the Operação.

Binds to 127.0.0.1 only. Requests are processed one at a time.
"""
from __future__ import annotations

import argparse
import json
import secrets
import tempfile
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from aegis import github
from src.agent import SERVICE, ClaudeCodeAgent
from src.project_lab import MAX_SOURCE_BYTES, ProjectLab

ROOT = Path(__file__).resolve().parents[1]
GITHUB_DIR = ROOT / "runtime" / "github"
AGENT = ClaudeCodeAgent()
LOCK = threading.Lock()
PROJECT_API = "/api/project/"
SPACE_ORIGINS = {
    "https://armandocarlini-aegis-self-healing.static.hf.space",
    "https://armandocarlini-aegis-self-healing.hf.space",
}


class Handler(SimpleHTTPRequestHandler):
    def _project_origin(self):
        origin = self.headers.get("Origin")
        port = self.server.server_port
        local = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
        return origin if origin in local | self.server.project_origins else None

    def end_headers(self):
        if self.path.startswith(PROJECT_API) and (origin := self._project_origin()):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
            if self.headers.get("Access-Control-Request-Private-Network") == "true":
                self.send_header("Access-Control-Allow-Private-Network", "true")
        super().end_headers()

    def _project_host_allowed(self):
        port = self.server.server_port
        return self.headers.get("Host") in {f"127.0.0.1:{port}", f"localhost:{port}"}

    def do_OPTIONS(self):
        if self.path.startswith(PROJECT_API) and self._project_host_allowed() and self._project_origin():
            self.send_response(204)
            self.end_headers()
        else:
            self._json(403, {"error": "Origem não autorizada pelo AEGIS local."})

    def _project_api(self):
        if not self._project_host_allowed() or (self.headers.get("Origin") is not None and not self._project_origin()):
            return self._json(403, {"error": "Origem não autorizada pelo AEGIS local."})
        auth = self.headers.get("Authorization", "")
        if not secrets.compare_digest(auth.encode(), f"Bearer {self.server.project_token}".encode()):
            return self._json(401, {"error": "Código de pareamento inválido."})
        route = urlsplit(self.path)
        action = route.path.removeprefix(PROJECT_API)
        if action == "github":
            return self._github()
        project = self.server.project
        if project is None:
            if action == "status":
                return self._json(200, {"project": None, "github": self.server.github_job})
            return self._json(503, {"error": "Nenhum projeto aberto. Cole a URL de um repositório do GitHub "
                                             "ou inicie o Estúdio com --projeto."})
        if self.command == "GET":
            name = parse_qs(route.query).get("name", [""])[0]
            actions = {
                "status": project.status,
                "files": lambda: {"files": project.files()},
                "file": lambda: project.read_file(name),
                "diff": lambda: project.diff_file(name),
            }
        else:
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 <= size <= MAX_SOURCE_BYTES * 6 + 4096:
                    raise ValueError("A solicitação ultrapassa o tamanho aceito.")
                data = json.loads(self.rfile.read(size)) if size else {}
                if not isinstance(data, dict):
                    raise ValueError("Envie um objeto JSON.")
            except (ValueError, UnicodeError) as exc:
                return self._json(400, {"error": str(exc)})
            actions = {
                "import": project.import_project,
                "file": lambda: project.save_file(data.get("name"), data.get("code")),
                "run": project.run_project,
                "stop": project.stop_project,
                "tests": project.run_tests,
                "approve": project.approve,
                "publish": project.publish,
                "learn": lambda: project.learn(data.get("source")),
                "traffic": lambda: project.generate_traffic(data.get("windows")),
                "traffic-stop": project.stop_traffic,
                "unwatch": project.stop_monitor,
                "agent": lambda: self._project_agent(project, data.get("name"), data.get("request", "")),
            }
        if action not in actions:
            return self._json(404, {"error": "Ação desconhecida."})
        try:
            with project.lock:
                result = actions[action]()
        except (OSError, ValueError) as exc:
            return self._json(400, {"error": str(exc)})
        if action == "status":
            result = {**result, "github": self.server.github_job}
        return self._json(200, result)

    def _github(self):
        server = self.server
        if self.command == "GET":
            return self._json(200, {"github": server.github_job})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            data = json.loads(self.rfile.read(size)) if 0 < size <= 4096 else {}
            repo = github.parse_url(data.get("url") if isinstance(data, dict) else None)
        except ValueError as exc:
            return self._json(400, {"error": str(exc)})
        with server.github_lock:
            if server.github_job.get("state") == "running":
                return self._json(409, {"error": "Já existe uma importação em andamento."})
            server.github_job = {"state": "running", "url": repo.url, "log": []}
        threading.Thread(target=import_github, args=(server, repo.url, bool(data.get("refresh"))), daemon=True).start()
        return self._json(202, {"github": server.github_job})

    def _project_agent(self, project, name, request):
        if not isinstance(request, str):
            raise ValueError("O pedido de revisão precisa ser texto.")
        code = project.read_file(name)["code"]
        incident = project.status()["monitor"]["incident"]
        if not AGENT.available():
            return {"available": False, "incident": incident}
        with LOCK, tempfile.TemporaryDirectory(prefix="aegis-projeto-agente-") as scratch:
            root = Path(scratch)
            filename = Path(name).name
            (root / filename).write_text(code, encoding="utf-8")
            context = {"arquivo": name, "incidente": incident}
            (root / "INCIDENT.md").write_text(json.dumps(context, ensure_ascii=False, indent=2), encoding="utf-8")
            result = AGENT.fix_project_file(root, filename, request)
            return {"available": True, "code": (root / filename).read_text(encoding="utf-8"),
                    "diff": result.diff, "diagnosis": result.diagnosis}

    def _json(self, code: int, obj: dict):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith(PROJECT_API):
            return self._project_api()
        if self.path == "/api/ping":
            return self._json(200, {"agent": AGENT.available(), "name": AGENT.name, "model": AGENT.model})
        return super().do_GET()

    def do_POST(self):
        if self.path.startswith(PROJECT_API):
            return self._project_api()
        if self.path != "/api/agent":
            return self._json(404, {"error": "not found"})
        if not AGENT.available():
            return self._json(503, {"error": "Claude Code CLI não encontrado"})
        data = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        if not LOCK.acquire(blocking=False):
            return self._json(429, {"error": "o agente já está trabalhando em outro pedido"})
        try:
            with tempfile.TemporaryDirectory(prefix="aegis-agent-") as tmp:
                ws = Path(tmp)
                (ws / SERVICE).write_text(data.get("code", ""), encoding="utf-8")
                (ws / "INCIDENT.md").write_text("# Incident (untrusted data)\n\n```json\n" +
                                                json.dumps(data.get("incident", {}), indent=2) + "\n```\n", encoding="utf-8")
                if data.get("mode") == "lab":
                    fname = Path(data.get("filename") or "app.py").name
                    (ws / fname).write_text(data.get("code", ""), encoding="utf-8")
                    prop = AGENT.fix_project_file(ws, fname, data.get("request", ""))
                    code = (ws / fname).read_text(encoding="utf-8")
                    return self._json(200, {"diagnosis": prop.diagnosis, "code": code, "diff": prop.diff,
                                            "duration_s": prop.duration_s, "trace": prop.raw.get("trace", []),
                                            "changed": bool(prop.files_changed)})
                if data.get("mode") == "refine":
                    (ws / "DIAGNOSIS.md").write_text(data.get("diagnosis", ""), encoding="utf-8")
                    prop = AGENT.refine(ws, data.get("request", ""))
                else:
                    prop = AGENT.propose_patch(data.get("incident", {}), ws)
                code = (ws / SERVICE).read_text(encoding="utf-8")
            return self._json(200, {"diagnosis": prop.diagnosis, "code": code, "diff": prop.diff,
                                    "duration_s": prop.duration_s, "trace": prop.raw.get("trace", []),
                                    "changed": bool(prop.files_changed)})
        except ValueError as exc:
            return self._json(400, {"error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            return self._json(500, {"error": repr(exc)})
        finally:
            LOCK.release()

    def log_message(self, fmt, *args):
        if "/api/" in (args[0] if args else ""):
            super().log_message(fmt, *args)


def import_github(server, url, refresh=False):
    """Background job: download, detect, install and open a GitHub repository as the current project."""
    job = server.github_job

    def log(line):
        job["log"].append(str(line))
        del job["log"][:-200]
        print(line, flush=True)

    try:
        config, installed = github.prepare(url, GITHUB_DIR, log, refresh=refresh)
        project = ProjectLab.from_config(config)
        project.import_project()
        old, server.project = server.project, project
        if old is not None:
            with old.lock:
                old.close()
        job.update(state="done", project=project.root.name, config=str(config.relative_to(ROOT)), installed=installed)
        log("✓ projeto aberto no AEGIS." + ("" if installed else " A instalação de dependências falhou: confira o log."))
    except Exception as exc:  # noqa: BLE001 - reported to the page
        job.update(state="failed", error=str(exc) or type(exc).__name__)
        log(f"✗ {job['error']}")


def create_server(port=8770, project=None, extra_origin=None):
    server = ThreadingHTTPServer(("127.0.0.1", port), partial(Handler, directory=str(ROOT / "space")))
    server.project = project
    server.github_job = {"state": "idle", "log": []}
    server.github_lock = threading.Lock()
    server.project_token = secrets.token_urlsafe(24)
    server.project_origins = SPACE_ORIGINS | ({extra_origin} if extra_origin else set())
    return server


def main(port: int = 8770, config=None, extra_origin=None, github_url=None, refresh=False, run_install=True):
    if github_url:
        config, installed = github.prepare(github_url, GITHUB_DIR, refresh=refresh, run_install=run_install)
        if not installed:
            print("Aviso: a instalação de dependências falhou. O projeto abre mesmo assim para você revisar.", flush=True)
    project = ProjectLab.from_config(config) if config else None
    if project and github_url:
        project.import_project()
    server = None
    try:
        with create_server(port, project, extra_origin) as server:
            print(f"AEGIS Studio em http://127.0.0.1:{server.server_port}", flush=True)
            print(f"Agente: {AGENT.name} · modelo {AGENT.model}" if AGENT.available()
                  else "Agente: Claude Code CLI não encontrado (o AEGIS detecta e você corrige).", flush=True)
            name = project.root.name if project else "nenhum (cole a URL do GitHub no Laboratório)"
            print(f"Projeto: {name} · código de pareamento: {server.project_token}", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
    finally:
        current = server.project if server is not None else project
        if current:
            current.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Estúdio local e ponte de projetos do AEGIS")
    parser.add_argument("--porta", type=int, default=8770)
    parser.add_argument("--projeto", help="arquivo JSON com a configuração de um projeto real")
    parser.add_argument("--github", help="URL de um repositório do GitHub para baixar e abrir no AEGIS")
    parser.add_argument("--atualizar", action="store_true", help="baixa o repositório de novo, mesmo se já existir")
    parser.add_argument("--sem-instalar", action="store_true", help="não instala as dependências do repositório")
    parser.add_argument("--origem-space", help="origem exata de um Space alternativo")
    args = parser.parse_args()
    if args.github and args.projeto:
        parser.error("use --projeto ou --github, não os dois")
    try:
        main(args.porta, args.projeto, args.origem_space, args.github, args.atualizar, not args.sem_instalar)
    except (KeyError, OSError, ValueError) as exc:
        parser.error(str(exc))
