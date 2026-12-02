import json
import sys

from src import lab_runtime


def test_start_reports_project_path_and_line_for_syntax_error(tmp_path, monkeypatch):
    monkeypatch.setattr(lab_runtime, "LAB", tmp_path)
    files = {
        "app.py": "from support.loja import handle\n",
        "support/__init__.py": "",
        "support/loja.py": 'def handle(db, request):\n    db.execute("INSERT INTO livros VALUES)\n',
    }
    result = json.loads(lab_runtime.start(json.dumps(files)))

    assert not result["ok"]
    assert result["file"] == "support/loja.py"
    assert result["line"] == 2
    assert "SyntaxError: unterminated string literal" in result["error"]
    assert str(tmp_path) not in result["error"]


def test_nested_project_preserves_active_code_and_database(tmp_path, monkeypatch):
    monkeypatch.setattr(lab_runtime, "LAB", tmp_path)
    monkeypatch.setattr(lab_runtime, "S", lab_runtime.S.copy())
    monkeypatch.setattr(sys, "path", sys.path.copy())
    files = {
        "app.py": (
            "def setup(db):\n    db.execute('CREATE TABLE counter (n INTEGER)')\n"
            "def handle(db, request):\n"
            "    from support.counting import record\n"
            "    record(db)\n"
            "    return {'status': 200}\n"
        ),
        "support/__init__.py": "",
        "support/counting.py": "def record(db):\n    db.execute('INSERT INTO counter VALUES (1)')\n",
        "tests/test_project.py": "from app import handle\n\ndef test_handler_exists():\n    assert callable(handle)\n",
    }
    try:
        assert json.loads(lab_runtime.start(json.dumps(files)))["ok"]
        assert json.loads(lab_runtime.test_files(json.dumps(files)))["passed"]
        conn = lab_runtime.S["conn"]
        assert json.loads(lab_runtime.window(0))["features"]["error_rate"] == 0
        count = conn.execute("SELECT COUNT(*) FROM counter").fetchone()[0]

        broken = {**files, "app.py": "def handle("}
        assert not json.loads(lab_runtime.test_files(json.dumps(broken)))["passed"]
        assert not json.loads(lab_runtime.reload(json.dumps(broken)))["ok"]
        assert json.loads(lab_runtime.window(1))["features"]["error_rate"] == 0
        assert conn.execute("SELECT COUNT(*) FROM counter").fetchone()[0] > count

        patched = {**files, "support/counting.py": "def record(db):\n    raise ValueError('nested failure')\n"}
        assert json.loads(lab_runtime.reload(json.dumps(patched)))["ok"]
        assert lab_runtime.S["conn"] is conn
        result = json.loads(lab_runtime.window(2))
        assert 'File "support/counting.py", line 2' in result["tracebacks"][0]["traceback"]
    finally:
        lab_runtime._purge(lab_runtime.S["root"])
        if lab_runtime.S["conn"] is not None:
            lab_runtime.S["conn"].close()
