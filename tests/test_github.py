"""Import from GitHub: URL parsing, safe download extraction, stack detection, the telemetry proxy and a
downloaded HTTP project running behind the proxy until the Isolation Forest learns its normal traffic."""
import io
import json
import socket
import sys
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from aegis import github
from aegis.proxy import TelemetryProxy
from src import studio
from src.project_lab import ProjectLab

SERVER = """import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import shop


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        try:
            body, status = shop.page(self.path).encode(), 200
        except Exception as exc:
            body, status = f"Traceback: {type(exc).__name__}: {exc}".encode(), 500
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", int(os.environ["PORT"])), Handler).serve_forever()
"""
SHOP = """def page(path):
    if path == "/boom":
        raise ValueError("preco ausente")
    return "ok " + path
"""


def wait_until(fn, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if result := fn():
            return result
        time.sleep(0.1)
    pytest.fail("resultado não chegou antes do limite")


@pytest.mark.parametrize("url, expected", [
    ("https://github.com/armandocarlini/atlas", ("armandocarlini", "atlas", None)),
    ("https://github.com/armandocarlini/atlas.git", ("armandocarlini", "atlas", None)),
    ("github.com/o/r/", ("o", "r", None)),
    ("http://www.github.com/o/r?tab=readme", ("o", "r", None)),
    ("https://github.com/o/r/tree/main", ("o", "r", "main")),
    ("https://github.com/o/r/tree/main/examples/lab", ("o", "r", "main")),
    ("git@github.com:o/my.repo.git", ("o", "my.repo", None)),
    ("o/r", ("o", "r", None)),
])
def test_parse_url_accepts_the_usual_forms(url, expected):
    repo = github.parse_url(url)
    assert (repo.owner, repo.name, repo.ref) == expected


def test_parse_url_reads_a_subfolder():
    assert github.parse_url("https://github.com/o/r/tree/main/examples/lab").subdir == "examples/lab"
    assert github.parse_url("https://github.com/o/r").subdir is None


@pytest.mark.parametrize("url", ["", "https://gitlab.com/o/r", "https://github.com/o", "https://github.com/o/r/issues/3",
                                 "https://github.com/o/r/tree/main/../x", "https://github.com/o;rm/r"])
def test_parse_url_rejects_other_addresses(url):
    with pytest.raises(ValueError):
        github.parse_url(url)


def _zip(entries):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return data.getvalue()


def test_safe_extract_strips_the_top_folder_and_refuses_escaping_paths(tmp_path):
    github.safe_extract(_zip({"o-r-abc/app.py": "x = 1\n", "o-r-abc/pkg/m.py": ""}), tmp_path / "ok")
    assert (tmp_path / "ok" / "app.py").read_text() == "x = 1\n" and (tmp_path / "ok" / "pkg" / "m.py").exists()
    with pytest.raises(ValueError, match="inválidos"):
        github.safe_extract(_zip({"o-r-abc/../../evil.py": "boom"}), tmp_path / "bad")
    assert not (tmp_path / "evil.py").exists()


def test_zip_download_is_used_without_git(tmp_path, monkeypatch):
    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    seen = []

    def opener(request, timeout):
        seen.append(request.full_url)
        return Response(_zip({"o-r-1/main.py": "print(1)\n"}))

    real = github._download_zip
    monkeypatch.setattr(github.shutil, "which", lambda name: None)
    monkeypatch.setattr(github, "_download_zip", lambda repo, dest, log: real(repo, dest, log, opener))
    root, commit = github.fetch(github.parse_url("o/r"), tmp_path, log=lambda line: None)
    assert seen == ["https://api.github.com/repos/o/r/zipball"] and (root / "main.py").exists() and commit is None


def test_detect_node_python_and_unknown_projects(tmp_path):
    node = tmp_path / "node"
    node.mkdir()
    (node / "package.json").write_text(json.dumps({"scripts": {"start": "node server.js", "test": "node --test"}}))
    (node / "package-lock.json").write_text("{}")
    (node / "server.js").write_text("app.get('/health', h); app.get('/users/:id', h); router.get(\"/products\", h)\n")
    cfg = github.detect(node)
    assert cfg["stack"] == "Node.js" and cfg["run"] == ["npm", "start"] and cfg["tests"] == ["npm", "test"]
    assert cfg["install"] == [["npm", "ci", "--no-audit", "--no-fund"]]
    assert github.discover_routes(node) == ["/", "/health", "/products"]

    flask = tmp_path / "flask"
    (flask / "tests").mkdir(parents=True)
    (flask / "requirements.txt").write_text("flask\n")
    (flask / "app.py").write_text("from flask import Flask\napp = Flask(__name__)\n")
    cfg = github.detect(flask)
    assert cfg["stack"] == "Python" and cfg["run"][:4] == ["{venv}", "-m", "flask", "--app"]
    assert cfg["tests"][:3] == ["{venv}", "-m", "pytest"] and ["{venv}", "-m", "pip", "install", "--disable-pip-version-check", "-q", "pytest"] in cfg["install"]

    django = tmp_path / "django"
    django.mkdir()
    (django / "manage.py").write_text("")
    assert github.detect(django)["run"][1:3] == ["manage.py", "runserver"]

    empty = tmp_path / "docs"
    empty.mkdir()
    cfg = github.detect(empty)
    assert cfg["run"] is None and any("run" in note for note in cfg["notes"])


def test_write_config_prefers_the_repository_config(tmp_path):
    root = tmp_path / "o__r"
    root.mkdir()
    (root / "aegis-project.json").write_text(json.dumps({"logs": "logs/a.jsonl", "run": ["node", "s.js"]}))
    config = json.loads(github.write_config(github.Repo("o", "r"), root, "abc", tmp_path).read_text(encoding="utf-8"))
    assert config["logs"] == "logs/a.jsonl" and config["run"] == ["node", "s.js"] and "http" not in config
    assert config["install"] == []
    assert config["project"] == "o__r" and config["source"]["commit"] == "abc"


def test_proxy_logs_every_request_and_the_error_of_5xx(tmp_path):
    class Upstream(BaseHTTPRequestHandler):
        def do_GET(self):
            status = 500 if self.path == "/boom" else 200
            body = b"TypeError: unsupported operand" if status == 500 else b"ok"
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    upstream = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    thread = threading.Thread(target=upstream.serve_forever, daemon=True)
    thread.start()
    log = tmp_path / "acesso.jsonl"
    proxy = TelemetryProxy(0, upstream.server_port, log).start()
    try:
        with urlopen(f"http://127.0.0.1:{proxy.port}/ok") as response:
            assert response.read() == b"ok"
        with pytest.raises(HTTPError) as failed:
            urlopen(f"http://127.0.0.1:{proxy.port}/boom")
        assert failed.value.code == 500
        upstream.shutdown()
        upstream.server_close()
        with pytest.raises(HTTPError) as down:
            urlopen(f"http://127.0.0.1:{proxy.port}/ok")
        assert down.value.code == 502
    finally:
        proxy.close()
    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert [(r["path"], r["status"]) for r in rows] == [("/ok", 200), ("/boom", 500), ("/ok", 502)]
    assert rows[1]["error"] == "HTTP 500: TypeError: unsupported operand" and "indisponível" in rows[2]["error"]
    assert all(r["latency_ms"] >= 0 for r in rows)


def _project(tmp_path):
    root = tmp_path / "o__loja"
    (root / "tests").mkdir(parents=True)
    (root / "node_modules" / "dep").mkdir(parents=True)
    (root / "node_modules" / "dep" / "index.js").write_text("module.exports = 1\n")
    (root / "server.py").write_text(SERVER)
    (root / "shop.py").write_text(SHOP)
    (root / "tests" / "test_shop.py").write_text("import shop\n\n\ndef test_page():\n    assert shop.page('/a') == 'ok /a'\n")
    config = {"project": root.name, "logs": ".aegis/acesso.jsonl", "window_s": 1, "http": {"port": "auto"},
              "run": ["{python}", "server.py"], "tests": ["{python}", "-m", "pytest", "-q", "-p", "no:cacheprovider"],
              "pythonpath": ["."], "traffic": {"paths": ["/", "/health"], "windows": 23},
              "source": {"github": "https://github.com/o/loja", "commit": "abc1234"}, "stack": "Python"}
    path = tmp_path / "o__loja.aegis-project.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    return root, path


def test_downloaded_project_runs_behind_the_proxy_learns_and_detects(tmp_path):
    root, config = _project(tmp_path)
    lab = ProjectLab.from_config(config)
    try:
        assert lab.import_project()["files"] == ["server.py", "shop.py", "tests/test_shop.py"]
        assert (lab.copy / "node_modules" / "dep" / "index.js").is_file()  # linked, not copied
        assert lab.run_project()["running"]
        status = lab.status()
        assert status["url"].startswith("http://127.0.0.1:") and status["stack"] == "Python"
        assert status["source"]["commit"] == "abc1234"
        assert lab.generate_traffic()["seconds"] == 25
        wait_until(lambda: not lab.status()["traffic"]["active"], timeout=40)
        assert lab.status()["traffic"]["sent"] > 60
        assert lab.learn("copy")["source"] == "copy"
        wait_until(lambda: lab.status()["monitor"]["watching"])
        for _ in range(60):
            try:
                urlopen(status["url"] + "/boom", timeout=5)
            except HTTPError:
                pass
            time.sleep(0.05)
        incident = wait_until(lambda: lab.status()["monitor"]["incident"], timeout=15)
        assert incident["error_messages"][0]["message"].startswith("HTTP 500: Traceback: ValueError: preco ausente")
        assert {"path": "/boom", "count": incident["failing_paths"][0]["count"]} == incident["failing_paths"][0]
    finally:
        lab.close()
    assert (root / "node_modules" / "dep" / "index.js").is_file(), "cleanup must not follow the dependency link"
    assert not lab.base.exists()


def test_studio_imports_a_github_url_after_pairing(tmp_path, monkeypatch):
    root, config = _project(tmp_path)
    calls = []

    def prepare(url, base, log, refresh=False):
        calls.append(url)
        log("baixado")
        return config, True

    monkeypatch.setattr(studio.github, "prepare", prepare)
    monkeypatch.setattr(studio, "ROOT", tmp_path)
    with studio.create_server(0) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}/api/project/"
        auth = {"Authorization": f"Bearer {server.project_token}", "Content-Type": "application/json"}
        try:
            with pytest.raises(HTTPError) as unpaired:
                urlopen(Request(base + "github", data=b'{"url": "o/loja"}', method="POST"))
            assert unpaired.value.code == 401
            with urlopen(Request(base + "status", headers=auth)) as response:
                assert json.load(response)["project"] is None
            with pytest.raises(HTTPError) as invalid:
                urlopen(Request(base + "github", data=b'{"url": "https://gitlab.com/o/r"}', headers=auth, method="POST"))
            assert invalid.value.code == 400
            with urlopen(Request(base + "github", data=b'{"url": "https://github.com/o/loja"}', headers=auth, method="POST")) as response:
                assert response.status == 202
            done = wait_until(lambda: json.load(urlopen(Request(base + "github", headers=auth)))["github"]["state"] == "done")
            assert done and calls == ["https://github.com/o/loja"]
            with urlopen(Request(base + "status", headers=auth)) as response:
                state = json.load(response)
            assert state["project"] == "o__loja" and state["imported"] and state["github"]["installed"]
        finally:
            server.shutdown()
            thread.join()
            if server.project:
                server.project.close()


def test_ping_reports_the_agent_model(monkeypatch):
    monkeypatch.setattr(studio.AGENT, "model", "claude-opus-5-5")
    with studio.create_server(0) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urlopen(f"http://127.0.0.1:{server.server_port}/api/ping") as response:
                assert json.load(response)["model"] == "claude-opus-5-5"
        finally:
            server.shutdown()
            thread.join()


def test_agent_model_is_pinned_and_overridable(monkeypatch):
    from aegis import DEFAULT_AGENT_MODEL, agent_model
    from src.agent import ClaudeCodeAgent

    monkeypatch.delenv("AEGIS_AGENT_MODEL", raising=False)
    assert agent_model() == DEFAULT_AGENT_MODEL == "claude-opus-5-5"
    monkeypatch.setenv("AEGIS_AGENT_MODEL", "claude-sonnet-5-5")
    assert ClaudeCodeAgent(exe=sys.executable).model == "claude-sonnet-5-5"


def test_free_port_is_bindable():
    port = github.free_port()
    with socket.socket() as s:
        s.bind(("127.0.0.1", port))
