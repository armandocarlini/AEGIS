"""Runtime used by the Hugging Face Space through Pyodide (Python compiled to WebAssembly).

It runs, inside the visitor's browser, the SAME code as the local project: the store database and
traffic (src/scenarios, src/demo_api.py), the production code of each scenario and the fixed pytest
suite (tests/service). The orchestration rules (states, approval bound to sha256, human edit,
promotion, rollback) are mirrored in space/aegis.js. Every function returns text/JSON.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import sys
from pathlib import Path

from src.demo_api import build_db, load_service
from src.scenarios import SCENARIOS, Production

_prod: Production | None = None


def sha256(path: str) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def start(scenario: str, seed: int = 2026) -> str:
    global _prod
    _prod = Production(scenario, seed=seed, cost_mode="add")
    return json.dumps(SCENARIOS[scenario])


def trigger() -> str:
    return _prod.trigger()


def serve_window(service_path: str, window: int, version: str) -> str:
    """Serve one logical 10 s window of real requests against the active code."""
    features, logs = _prod.serve_window(service_path, window, version)
    return json.dumps({"features": features, "logs": logs, "orders": _prod.orders()})


def run_tests(service_path: str) -> str:
    """Run the fixed pytest suite against one service file, in-process."""
    import pytest

    os.environ["AEGIS_SERVICE_FILE"] = service_path
    for name in [m for m in sys.modules if "test_orders_service" in m]:
        del sys.modules[name]
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = pytest.main(["tests/service", "-q", "-p", "no:cacheprovider", "--capture=sys",
                          "--import-mode=importlib", "--color=no", "-rf"])
    lines = [ln for ln in buf.getvalue().splitlines() if ln.strip()]
    failed = [ln.split("::")[-1].split(" ")[0] for ln in lines if ln.startswith("FAILED ")]
    return json.dumps({"returncode": int(rc), "passed": int(rc) == 0, "summary": lines[-1] if lines else "",
                       "output_tail": "\n".join(lines[-30:]), "failed": failed, "service_sha256": sha256(service_path)})


def smoke_test(service_path: str) -> str:
    try:
        body = load_service(Path(service_path)).get_orders_summary(build_db())
        ok = isinstance(body, list) and len(body) > 0 and "items" in body[0]
        return json.dumps({"ok": ok, "orders": len(body)})
    except Exception as exc:  # noqa: BLE001
        return json.dumps({"ok": False, "error": repr(exc)})


def write_file(path: str, text: str) -> str:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(text, encoding="utf-8")
    return sha256(path)


def read_file(path: str) -> str:
    return Path(path).read_text(encoding="utf-8")
