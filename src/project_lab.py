"""Local runtime for projects run and monitored from the Studio or the Static Space."""
from __future__ import annotations

import difflib
import hashlib
import json
import math
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from pathlib import Path, PurePosixPath
from urllib.error import URLError
from urllib.request import urlopen

from aegis.github import free_port, resolve
from aegis.model import learn
from aegis.proxy import TelemetryProxy
from aegis.watch import OPEN_AFTER, watch

MAX_SOURCE_BYTES = 2 * 1024 * 1024
VERIFY_WINDOWS = 4
HIDDEN_TREES = {".git", ".aegis", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache"}
DEPENDENCY_TREES = {".venv", "venv", "node_modules"}
LINKED_TREES = ("node_modules",)
START_TIMEOUT_S = 90


def _link_tree(source: Path, target: Path):
    """Directory link (junction on Windows, no admin rights needed) so copies reuse installed dependencies."""
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(source), str(target))
    else:
        os.symlink(source, target, target_is_directory=True)


def _child(root: Path, name: str) -> Path:
    if not isinstance(name, str) or not name or "\\" in name or ":" in name or "\x00" in name:
        raise ValueError("Use um caminho relativo dentro do projeto.")
    rel = PurePosixPath(name)
    if rel.is_absolute() or ".." in rel.parts or not rel.parts:
        raise ValueError("Use um caminho relativo dentro do projeto.")
    path = (root / rel).resolve()
    if not path.is_relative_to(root) or path == root:
        raise ValueError("O caminho aponta para fora do projeto.")
    return path


def _command(argv, root, port=None):
    if argv is None:
        return None
    if not isinstance(argv, list) or not argv or not all(isinstance(arg, str) and arg for arg in argv):
        raise ValueError("Os comandos run e tests devem ser listas de argumentos.")
    return resolve(argv, root, port)


class ProjectLab:
    def __init__(self, root, logs, run=None, tests=None, window=10, http=None, pythonpath=None, traffic=None,
                 info=None):
        self.root = Path(root).resolve(strict=True)
        if not self.root.is_dir() or not isinstance(window, int) or window < 1:
            raise ValueError("Informe uma pasta de projeto e uma janela positiva em segundos.")
        self.log_rel = _child(self.root, logs).relative_to(self.root)
        self.info = info or {}
        self.app_port = None
        if http is not None:
            port = http.get("port", "auto") if isinstance(http, dict) else "auto"
            self.app_port = free_port() if port == "auto" else int(port)
        self.run = _command(run, self.root, self.app_port)
        self.tests = _command(tests, self.root, self.app_port)
        self.pythonpath = [p for p in (pythonpath or []) if isinstance(p, str)]
        for entry in self.pythonpath:
            if entry != ".":
                _child(self.root, entry)
        traffic = traffic or {}
        self.traffic_paths = [p for p in traffic.get("paths", ["/"]) if isinstance(p, str) and p.startswith("/")] or ["/"]
        self.traffic_windows = int(traffic.get("windows", 30))
        self.traffic = {"active": False, "sent": 0, "errors": 0, "until": None}
        self.traffic_stop = threading.Event()
        self.traffic_thread = None
        self.window = window
        self.lock = threading.Lock()
        self.monitor_lock = threading.Lock()
        self.tmp = tempfile.TemporaryDirectory(prefix="aegis-projeto-")
        self.base = Path(self.tmp.name).resolve()
        self.copy = self.base / "rascunho"
        self.telemetry = self.base / "telemetria"
        self.output = self.base / "processo.log"
        self.proxy = None
        if self.app_port is not None:
            self.proxy = TelemetryProxy(0, self.app_port, self.telemetry).start()
            self.proxy.paused = True
        self.process = None
        self.release = None
        self.revision = None
        self.validated = None
        self.approved = None
        self.model = None
        self.deployment = {"state": "idle", "windows": 0, "sequence": 0}
        self.rollback_thread = None
        self.closed = False
        self.thread = None
        self.stop_signal = threading.Event()
        self.monitor = {"watching": False, "source": None, "windows": deque(maxlen=60), "incident": None}

    @classmethod
    def from_config(cls, config):
        cfg = Path(config).resolve(strict=True)
        data = json.loads(cfg.read_text(encoding="utf-8-sig"))
        info = {k: data[k] for k in ("source", "stack", "notes") if k in data}
        return cls(cfg.parent / data.get("project", "."), data["logs"],
                   data.get("run"), data.get("tests"), data.get("window_s", 10), data.get("http"),
                   data.get("pythonpath"), data.get("traffic"), info)

    def _ignore(self, folder, names):
        base = Path(folder)
        excluded = set()
        for name in names:
            path = base / name
            if name in {".git", ".aegis", "__pycache__", ".pytest_cache"} | DEPENDENCY_TREES or path in {
                self.root / self.log_rel, self.copy / self.log_rel,
            }:
                excluded.add(name)
            elif path.is_symlink() or getattr(path, "is_junction", lambda: False)():
                excluded.add(name)
        return excluded

    def import_project(self):
        if not self.copy.is_dir():
            staging = self.base / "importacao"
            try:
                shutil.copytree(self.root, staging, ignore=self._ignore)
                self._link_dependencies(staging)
                staging.rename(self.copy)
            except OSError:
                if staging.resolve().is_relative_to(self.base):
                    shutil.rmtree(staging, ignore_errors=True)
                raise
        return {"files": self.files()}

    def _link_dependencies(self, folder):
        for name in LINKED_TREES:
            source = self.root / name
            if source.is_dir() and not (folder / name).exists():
                _link_tree(source, folder / name)

    def _env(self, folder, port=None):
        env = os.environ.copy()
        env["AEGIS_ACCESS_LOG"] = str(self.telemetry)
        # No bytecode cache in copies: an edit with the same size in the same second would otherwise run the
        # stale .pyc, and the tests would validate code that is not the reviewed draft.
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        if self.app_port is not None:
            env["PORT"] = str(port or self.app_port)
        if self.pythonpath:
            paths = [str(Path(folder) / p) if p != "." else str(folder) for p in self.pythonpath]
            env["PYTHONPATH"] = os.pathsep.join(paths + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
        return env

    def files(self):
        if not self.copy.is_dir():
            return []
        files = []
        for folder, dirs, names in os.walk(self.copy):
            dirs[:] = [name for name in dirs if name not in HIDDEN_TREES]
            files.extend((Path(folder) / name).relative_to(self.copy).as_posix() for name in names)
        return sorted(files)

    def _file(self, name):
        if not self.copy.is_dir():
            raise ValueError("Importe o projeto primeiro.")
        path = _child(self.copy, name)
        if not path.is_file():
            raise ValueError("O arquivo não existe na cópia.")
        return path

    def read_file(self, name):
        path = self._file(name)
        if path.stat().st_size > MAX_SOURCE_BYTES:
            raise ValueError("O editor abre arquivos de texto de até 2 MB.")
        try:
            code = path.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("O editor abre arquivos de texto em UTF-8.") from exc
        if "\x00" in code:
            raise ValueError("O arquivo é binário. Ele continua na cópia.")
        return {"code": code}

    def diff_file(self, name):
        code = self.read_file(name)["code"]
        original = _child(self.release or self.root, name)
        old = original.read_text(encoding="utf-8") if original.is_file() else ""
        return {"diff": "".join(difflib.unified_diff(
            old.splitlines(keepends=True), code.splitlines(keepends=True), f"a/{name}", f"b/{name}"))}

    def _revision(self):
        digest = hashlib.sha256()
        for name in self.files():
            path = _child(self.copy, name)
            digest.update(name.encode("utf-8") + b"\0")
            with path.open("rb") as stream:
                digest.update(hashlib.file_digest(stream, "sha256").digest())
        return digest.hexdigest()

    def save_file(self, name, code):
        path = self._file(name)
        if not isinstance(code, str) or len(code.encode("utf-8")) > MAX_SOURCE_BYTES:
            raise ValueError("O arquivo editado precisa ser texto de até 2 MB.")
        self.read_file(name)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
            temp = Path(handle.name)
        try:
            temp.write_text(code, encoding="utf-8", newline="")
            shutil.copymode(path, temp)
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)
        self.validated = self.approved = None
        return {"saved": True}

    def run_tests(self):
        if not self.copy.is_dir():
            raise ValueError("Importe o projeto primeiro.")
        self.approved = None
        self.validated = None
        revision = self._revision()
        if self.tests is None:
            self.validated = revision
            return {"passed": True, "configured": False, "output": ""}
        with tempfile.TemporaryFile() as output:
            try:
                result = subprocess.run(self.tests, cwd=self.copy, stdin=subprocess.DEVNULL, stdout=output,
                                        stderr=subprocess.STDOUT, timeout=300, check=False,
                                        # tests that start the service get their own port, never the running copy's
                                        env=self._env(self.copy, free_port() if self.app_port else None))
                passed, message = result.returncode == 0, ""
            except subprocess.TimeoutExpired:
                passed, message = False, "\nO comando de testes ultrapassou 300 segundos."
            except OSError as exc:
                passed, message = False, f"\nNão foi possível rodar os testes: {exc}"
            output.seek(0, os.SEEK_END)
            output.seek(max(0, output.tell() - 20_000))
            if passed and self._revision() != revision:
                passed, message = False, "\nOs testes alteraram arquivos do projeto. Confira o diff e teste novamente."
            if passed:
                self.validated = revision
            return {"passed": passed, "configured": True, "output": output.read().decode("utf-8", "replace") + message}

    def run_project(self):
        if self.run is None:
            raise ValueError("Configure o comando run no arquivo do projeto.")
        if self.running():
            return {"running": True}
        if self.revision is not None and self._revision() != self.revision:
            raise ValueError("Teste, aprove e publique o rascunho antes de executá-lo.")
        tests = self.run_tests()
        if not tests["passed"]:
            return {"running": False, "tests": tests}
        self._launch(self.validated)
        return {"running": True, "tests": tests}

    def _launch(self, revision):
        candidate = Path(tempfile.mkdtemp(prefix="release-", dir=self.base))
        shutil.copytree(self.copy, candidate, dirs_exist_ok=True, ignore=self._ignore)
        self._link_dependencies(candidate)
        self.telemetry.touch(exist_ok=True)
        access_log = _child(candidate, self.log_rel.as_posix())
        access_log.parent.mkdir(parents=True, exist_ok=True)
        if not access_log.exists():
            os.link(self.telemetry, access_log)
        was_running = self.running()
        self.stop_project()
        try:
            self._spawn(candidate)
        except OSError:
            if was_running and self.release:
                self._spawn(self.release)
            raise
        self.release, self.revision = candidate, revision

    def _spawn(self, folder):
        if self.proxy:
            self.proxy.paused = True
        with self.output.open("wb") as output:
            self.process = subprocess.Popen(
                self.run, cwd=folder, env=self._env(folder), stdin=subprocess.DEVNULL, stdout=output,
                stderr=subprocess.STDOUT, start_new_session=os.name != "nt",
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
            )
        if self.proxy:
            self._wait_until_listening()
            self.proxy.paused = False

    def _wait_until_listening(self):
        """A planned (re)start is not an incident: telemetry resumes once the service accepts connections."""
        deadline = time.monotonic() + START_TIMEOUT_S
        while time.monotonic() < deadline and self.running():
            try:
                with socket.create_connection(("127.0.0.1", self.app_port), timeout=0.5):
                    return True
            except OSError:
                time.sleep(0.3)
        return False

    def approve(self):
        if not self.validated or self._revision() != self.validated:
            raise ValueError("Rode os testes para o código atual antes de aprovar.")
        self.approved = self.validated
        return {"approved": True, "revision": self.approved}

    def publish(self):
        if not self.approved or self._revision() != self.approved:
            raise ValueError("A publicação exige aprovação do mesmo código que foi testado.")
        if self.run is None:
            raise ValueError("Configure o comando run para publicar na cópia.")
        previous = self.release, self.revision
        self._launch(self.approved)
        with self.monitor_lock:
            self.deployment = {
                "state": "awaiting_telemetry" if not self.model else "verifying",
                "revision": self.revision, "windows": 0, "sequence": 0,
                "after": math.ceil(time.time() / self.window) * self.window,
            }
            source = self.monitor["source"]
            watching = self.monitor["watching"]
            incident = self.monitor["incident"]
        self.previous = previous
        if self.model and (source != "copy" or not watching):
            self._attach(self.telemetry, self.model, "copy", incident)
        return {"running": True, "revision": self.revision}

    def running(self):
        return self.process is not None and self.process.poll() is None

    def stop_project(self, cancel_verification=True):
        if self.proxy:
            self.proxy.paused = True
        if cancel_verification:
            with self.monitor_lock:
                if self.deployment["state"] in {"verifying", "awaiting_telemetry", "rolling_back"}:
                    self.deployment["state"] = "stopped"
        if self.running():
            if os.name == "nt":
                result = subprocess.run(["taskkill.exe", "/PID", str(self.process.pid), "/T", "/F"],
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
                if result.returncode != 0 and self.running():
                    self.process.terminate()
            else:
                os.killpg(self.process.pid, signal.SIGTERM)
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                if os.name != "nt":
                    os.killpg(self.process.pid, signal.SIGKILL)
                else:
                    self.process.kill()
                self.process.wait()
        return {"running": False}

    def generate_traffic(self, windows=None):
        """Normal traffic for the copy: GET requests to the routes found in the code, through the proxy."""
        if self.proxy is None:
            raise ValueError("Este projeto não tem o proxy HTTP do AEGIS configurado (chave http).")
        if not self.running():
            raise ValueError("Execute a cópia antes de gerar tráfego.")
        if self.traffic["active"]:
            return {"traffic": dict(self.traffic)}
        seconds = (int(windows or self.traffic_windows) + 2) * self.window
        self.traffic_stop = threading.Event()
        self.traffic = {"active": True, "sent": 0, "errors": 0, "until": time.time() + seconds}
        self.traffic_thread = threading.Thread(target=self._traffic, args=(seconds, self.traffic_stop), daemon=True)
        self.traffic_thread.start()
        return {"traffic": dict(self.traffic), "seconds": seconds}

    def _traffic(self, seconds, stop):
        import random
        rnd, deadline, i = random.Random(7), time.monotonic() + seconds, 0
        base = f"http://127.0.0.1:{self.proxy.port}"
        while not stop.is_set() and time.monotonic() < deadline:
            path = self.traffic_paths[i % len(self.traffic_paths)]
            i += 1
            try:
                with urlopen(base + path, timeout=10) as response:
                    response.read()
            except (URLError, OSError, ValueError):
                self.traffic["errors"] += 1
            self.traffic["sent"] += 1
            stop.wait(rnd.uniform(0.12, 0.28))
        self.traffic["active"] = False

    def stop_traffic(self):
        self.traffic_stop.set()
        if self.traffic_thread is not None:
            self.traffic_thread.join(timeout=15)
            self.traffic_thread = None
        self.traffic["active"] = False
        return {"traffic": dict(self.traffic)}

    def learn(self, source):
        if source not in {"live", "copy"}:
            raise ValueError("Escolha o projeto em execução ou a cópia do Laboratório.")
        log = _child(self.root, self.log_rel.as_posix()) if source == "live" else self.telemetry
        if not log.is_file():
            raise ValueError(f"Não encontrei {self.log_rel.as_posix()}. Gere tráfego normal e tente novamente.")
        try:
            model = learn(log, self.base / "model.json", window=self.window)
        except SystemExit as exc:
            raise ValueError(str(exc)) from exc
        self.model = model
        if source == "copy":
            with self.monitor_lock:
                if self.deployment["state"] == "awaiting_telemetry":
                    self.deployment.update(state="verifying", after=math.ceil(time.time() / self.window) * self.window)
        self._attach(log, model, source)
        return {"source": source}

    def _attach(self, log, model, source, incident=None):
        self.stop_monitor()
        self.stop_signal = threading.Event()
        self.monitor = {"watching": False, "source": source, "windows": deque(maxlen=60), "incident": incident,
                        "threshold": model["threshold"], "window_s": model["window_s"],
                        "training_windows": model["trained_windows"] + model["calibration_windows"]}
        self.thread = threading.Thread(target=self._watch, args=(log, model), daemon=True)
        self.thread.start()

    def _watch(self, log, model):
        def on_ready():
            with self.monitor_lock:
                self.monitor["watching"] = True

        def on_window(ts, feats, score, reasons):
            with self.monitor_lock:
                self.monitor["windows"].append({"ts": ts, "features": feats, "score": score, "reasons": reasons})
                revision = self._verify_window(ts, bool(reasons)) if self.monitor["source"] == "copy" else None
            if revision:
                self.rollback_thread = threading.Thread(target=self._rollback, args=(revision,), daemon=True)
                self.rollback_thread.start()

        def on_incident(path):
            report = json.loads(path.read_text(encoding="utf-8"))
            with self.monitor_lock:
                self.monitor["incident"] = report

        try:
            watch(log, model, out_dir=self.base / "incidents", on_incident=on_incident, stop=self.stop_signal.is_set,
                  verbose=False, on_window=on_window, on_ready=on_ready)
        except OSError as exc:
            with self.monitor_lock:
                self.monitor["error"] = str(exc)
        finally:
            with self.monitor_lock:
                self.monitor["watching"] = False

    def _verify_window(self, ts, anomalous):
        deployment = self.deployment
        if deployment["state"] != "verifying" or ts < deployment["after"]:
            return None
        deployment["windows"] += 1
        deployment["sequence"] = deployment["sequence"] + 1 if anomalous else 0
        if deployment["sequence"] >= OPEN_AFTER:
            deployment["state"] = "rolling_back"
            return deployment["revision"]
        if deployment["windows"] >= VERIFY_WINDOWS:
            deployment["state"] = "verified"
        return None

    def _rollback(self, revision):
        with self.lock:
            if self.closed or self.revision != revision or self.deployment["state"] != "rolling_back":
                return
            previous, previous_revision = self.previous
            try:
                self.stop_project(cancel_verification=False)
                if previous:
                    self._spawn(previous)
                self.release, self.revision = previous, previous_revision
                self.approved = self.validated = None
                outcome = "rolled_back"
            except OSError:
                outcome = "rollback_failed"
            with self.monitor_lock:
                self.deployment["state"] = outcome

    def stop_monitor(self):
        if self.thread is not None:
            self.stop_signal.set()
            self.thread.join()
            self.thread = None
        return {"stopped": True}

    def status(self):
        with self.monitor_lock:
            monitor = {**self.monitor, "windows": list(self.monitor["windows"])}
            deployment = self.deployment.copy()
        output = ""
        if self.output.is_file():
            with self.output.open("rb") as handle:
                handle.seek(max(0, self.output.stat().st_size - 20_000))
                output = handle.read(20_000).decode("utf-8", "replace")
        return {"project": self.root.name, "log": self.log_rel.as_posix(), "window_s": self.window,
                **self.info, "url": f"http://127.0.0.1:{self.proxy.port}" if self.proxy else None,
                "traffic": dict(self.traffic), "traffic_paths": self.traffic_paths,
                "imported": self.copy.is_dir(), "run": self.run, "tests": self.tests, "running": self.running(),
                "exit": self.process.poll() if self.process is not None else None, "output": output, "monitor": monitor,
                "validated": self.validated, "approved": self.approved, "revision": self.revision, "deployment": deployment}

    def close(self):
        self.closed = True
        self.stop_traffic()
        self.stop_monitor()
        if self.rollback_thread is not None:
            self.rollback_thread.join()
        self.stop_project()
        if self.proxy:
            self.proxy.close()
        self.tmp.cleanup()
