"""Laboratório (Pyodide): runs the visitor's OWN Python project in the browser, under traffic and stress.

Contract of the project's app.py: setup(db), handle(db, request) -> dict, make_request(i, rng),
optional make_bad_request(rng). `db` is a counting wrapper around sqlite3 that can also inject
stress (slow queries, "database is locked" failures). Every function returns JSON text.
"""
from __future__ import annotations

import contextlib
import importlib
import io
import json
import shutil
import sqlite3
import sys
import tempfile
import time
import traceback
from pathlib import Path

import numpy as np

LAB = Path("/home/pyodide/lab")
QUERY_COST_MS = 0.8
S = {"app": None, "root": None, "conn": None, "rng": None, "rate": 30, "slow_ms": 0.0, "lock_rate": 0.0, "bad_rate": 0.0}


class _Cursor:
    def __init__(self, cur, db):
        self._c, self._db = cur, db

    def execute(self, sql, params=()):
        self._db._tick()
        self._c.execute(sql, params)
        return self

    def executemany(self, sql, seq):
        self._db._tick()
        self._c.executemany(sql, seq)
        return self

    def __getattr__(self, name):
        return getattr(self._c, name)

    def __iter__(self):
        return iter(self._c)


class LabDB:
    """sqlite3 connection wrapper: counts queries and applies the stress settings."""

    def __init__(self, conn, stress=True):
        self.conn, self.queries, self.stress = conn, 0, stress

    def _tick(self):
        self.queries += 1
        if self.stress and S["lock_rate"] and S["rng"].random() < S["lock_rate"]:
            raise sqlite3.OperationalError("database is locked")

    def execute(self, sql, params=()):
        self._tick()
        return self.conn.execute(sql, params)

    def executemany(self, sql, seq):
        self._tick()
        return self.conn.executemany(sql, seq)

    def executescript(self, script):
        self._tick()
        return self.conn.executescript(script)

    def cursor(self):
        return _Cursor(self.conn.cursor(), self)

    def __getattr__(self, name):
        return getattr(self.conn, name)


def _purge(root: Path | None) -> dict:
    if root is None:
        return {}
    modules = {}
    for name, mod in list(sys.modules.items()):
        filename = getattr(mod, "__file__", None)
        if isinstance(filename, str) and Path(filename).is_relative_to(root):
            modules[name] = sys.modules.pop(name)
    return modules


def _write(root: Path, files: dict):
    for name, text in files.items():
        if any(not part or part.startswith(".") or "\\" in part or ":" in part or "\x00" in part
               for part in name.split("/")):
            raise ValueError(f"Caminho inválido: {name}")
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")


def _import_app():
    app = importlib.import_module("app")
    if not callable(getattr(app, "handle", None)):
        raise AttributeError("app.py precisa ter a função handle(db, request)")
    return app


def _activation_error(exc: Exception, root: Path) -> dict:
    trace = traceback.TracebackException.from_exception(exc)
    frames = []
    for frame in trace.stack:
        path = Path(frame.filename)
        if path.is_relative_to(root):
            frame.filename = path.relative_to(root).as_posix()
            frames.append(frame)
    trace.stack = traceback.StackSummary.from_list(frames)
    file, line = (frames[-1].filename, frames[-1].lineno) if frames else (None, None)
    if isinstance(exc, SyntaxError) and exc.filename:
        path = Path(exc.filename)
        if path.is_relative_to(root):
            file, line = path.relative_to(root).as_posix(), exc.lineno
            trace.filename = file
    return {"ok": False, "error": "".join(trace.format(chain=False)), "file": file, "line": line}


def _activate(files_json: str, new_conn=None):
    """Load a candidate before releasing the previous revision and its imports."""
    LAB.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="run-", dir=LAB))
    old_root = S["root"]
    old_path = sys.path.copy()
    old_modules = _purge(old_root)
    try:
        files = json.loads(files_json)
        if "app.py" not in files:
            raise ValueError("O projeto precisa ter um app.py na raiz")
        _write(root, files)
        sys.path[:] = [str(root), *(p for p in old_path if p != str(old_root))]
        importlib.invalidate_caches()
        with contextlib.chdir(root):
            app = _import_app()
            if new_conn is not None and hasattr(app, "setup"):
                app.setup(LabDB(new_conn, stress=False))
                new_conn.commit()
    except Exception as exc:
        error = _activation_error(exc, root)
        _purge(root)
        sys.modules.update(old_modules)
        sys.path[:] = old_path
        shutil.rmtree(root)
        return None, error
    S.update(app=app, root=root)
    if old_root is not None:
        shutil.rmtree(old_root)
    return app, None


def start(files_json: str, seed: int = 7) -> str:
    """Write the project, import app.py, create a fresh database and run setup(db)."""
    conn = sqlite3.connect(":memory:")
    try:
        rng = np.random.default_rng(seed)
        app, error = _activate(files_json, new_conn=conn)
        if error is not None:
            conn.close()
            return json.dumps(error)
        if S["conn"] is not None:
            S["conn"].close()
        S.update(conn=conn, rng=rng)
        return json.dumps({"ok": True, "has_bad": hasattr(app, "make_bad_request"), "has_gen": hasattr(app, "make_request")})
    except Exception:  # noqa: BLE001 - shown to the user
        conn.close()
        return json.dumps({"ok": False, "error": traceback.format_exc(limit=6)})


def reload(files_json: str) -> str:
    """Hot deploy: replace the code, keep the database and the traffic running."""
    try:
        _, error = _activate(files_json)
        return json.dumps(error or {"ok": True})
    except Exception:  # noqa: BLE001
        return json.dumps({"ok": False, "error": traceback.format_exc(limit=6)})


def set_stress(rate: int, slow_ms: float, lock_rate: float, bad_rate: float) -> str:
    S.update(rate=int(rate), slow_ms=float(slow_ms), lock_rate=float(lock_rate), bad_rate=float(bad_rate))
    return "ok"


def window(i: int) -> str:
    """One logical window of traffic against the project; returns features, logs and new tracebacks."""
    with contextlib.chdir(S["root"]):
        return _window(i)


def _window(i: int) -> str:
    app, rng = S["app"], S["rng"]
    root = S["root"]
    n = int(rng.poisson(S["rate"])) + 1
    logs, tracebacks = [], {}
    for k in range(n):
        bad = S["bad_rate"] and rng.random() < S["bad_rate"]
        try:
            if bad and hasattr(app, "make_bad_request"):
                req = app.make_bad_request(rng)
            elif hasattr(app, "make_request"):
                req = app.make_request(i * 10000 + k, rng)
            else:
                req = {}
        except Exception as exc:  # noqa: BLE001
            req = {"erro_ao_gerar_acesso": repr(exc)}
        db = LabDB(S["conn"])
        t0 = time.perf_counter()
        err = None
        try:
            resp = app.handle(db, req)
            status = int(resp.get("status", 200)) if isinstance(resp, dict) else 200
        except Exception as exc:  # noqa: BLE001 - becomes HTTP 500
            status, err = 500, f"{type(exc).__name__}: {exc}"[:200]
            if err not in tracebacks:
                frames = [fr for fr in traceback.extract_tb(exc.__traceback__) if Path(fr.filename).is_relative_to(root)]
                for fr in frames:
                    fr.filename = Path(fr.filename).relative_to(root).as_posix()
                tb = "".join(traceback.format_list(frames))
                tracebacks[err] = {"error": err, "traceback": tb + err,
                                   "request": json.dumps(req, default=str, ensure_ascii=False)[:300]}
        lat = (time.perf_counter() - t0) * 1000 + db.queries * (QUERY_COST_MS + S["slow_ms"])
        rec = {"status": status, "latency_ms": round(lat, 3), "db_queries": db.queries,
               "acao": str(req.get("acao", "")) if isinstance(req, dict) else ""}
        if err:
            rec["error"] = err
        logs.append(rec)
    with contextlib.suppress(Exception):
        S["conn"].commit()
    lat = np.array([r["latency_ms"] for r in logs])
    f = {"latency_mean_ms": float(lat.mean()), "latency_p95_ms": float(np.percentile(lat, 95)),
         "error_rate": float(np.mean([r["status"] >= 500 for r in logs])),
         "db_queries_mean": float(np.mean([r["db_queries"] for r in logs])), "request_count": float(len(logs))}
    return json.dumps({"features": f, "logs": logs, "tracebacks": list(tracebacks.values())})


def test_files(files_json: str) -> str:
    """Run the project's own tests (test_*.py) on a STAGED copy of the files, without touching the
    running project. Used before applying a change: a change that breaks the tests is not applied."""
    files = json.loads(files_json)
    if not any(Path(n).match("test_*.py") or Path(n).match("*_test.py") for n in files):
        return json.dumps({"none": True, "passed": True, "summary": "sem arquivos test_*.py", "output_tail": ""})
    import pytest

    buf = io.StringIO()
    LAB.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="tests-", dir=LAB) as tmp:
        stage = Path(tmp)
        saved = _purge(S["root"])
        old_path = sys.path.copy()
        sys.path[:] = [tmp, *(p for p in old_path if p != str(S["root"]))]
        try:
            _write(stage, files)
            with contextlib.chdir(stage), contextlib.redirect_stdout(buf):
                rc = pytest.main([".", "-q", "-p", "no:cacheprovider", "--capture=sys", "--color=no", "-rf",
                                  "--rootdir", tmp, "--confcutdir", tmp, "--import-mode=prepend"])
        except Exception:
            return json.dumps({"none": False, "passed": False, "summary": "Erro ao testar o projeto.",
                               "output_tail": traceback.format_exc(limit=6)})
        finally:
            _purge(stage)
            sys.path[:] = old_path
            sys.modules.update(saved)
    lines = [ln for ln in buf.getvalue().splitlines() if ln.strip()]
    return json.dumps({"none": False, "passed": int(rc) == 0, "summary": lines[-1] if lines else "",
                       "output_tail": "\n".join(lines[-40:])})
