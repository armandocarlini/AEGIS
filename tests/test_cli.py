"""Tests of the real-project tool (python -m aegis): learn from a log, watch it, open an incident,
and apply a reviewed fix to a project (git branch) only when the project's tests pass."""
import json
import random
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from aegis.fix import changes, fix
from aegis.model import learn
from aegis.watch import watch

ROOT = Path(__file__).resolve().parents[1]


def write_log(path: Path, windows: int, errors_from: int | None = None, start=None):
    rnd = random.Random(3)
    t = start or datetime(2026, 11, 26, 10, 0, tzinfo=timezone.utc)
    lines = []
    for w in range(windows):
        for i in range(rnd.randint(25, 35)):
            ts = t + timedelta(seconds=w * 10 + i * 0.3)
            bad = errors_from is not None and w >= errors_from and rnd.random() < 0.5
            rec = {"ts": ts.isoformat(), "status": 500 if bad else 200, "latency_ms": rnd.uniform(5, 12), "db_queries": 2}
            if bad:
                rec["error"] = "TypeError: unsupported operand type(s) for *: 'int' and 'NoneType'"
            lines.append(json.dumps(rec))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_learn_and_watch_open_incident(tmp_path):
    normal, prod = tmp_path / "normal.jsonl", tmp_path / "prod.jsonl"
    write_log(normal, 40)
    model = learn(normal, tmp_path / "model.json", window=10)
    assert model["features"][3] == "db_queries_mean" and model["threshold"] > 0
    write_log(prod, 12, errors_from=6, start=datetime(2026, 11, 26, 11, 0, tzinfo=timezone.utc))
    inc = watch(prod, model, out_dir=tmp_path / "inc", from_start=True, once=True, verbose=False)
    assert inc is not None and inc.exists()
    data = json.loads(inc.read_text(encoding="utf-8"))
    assert data["features"]["error_rate"] > 0.2 and "NoneType" in data["error_messages"][0]["message"]


def test_learn_refuses_too_little_data(tmp_path):
    write_log(tmp_path / "x.jsonl", 5)
    with pytest.raises(SystemExit):
        learn(tmp_path / "x.jsonl", tmp_path / "m.json", window=10)


@pytest.mark.skipif(not shutil.which("git"), reason="git not installed")
def test_fix_applies_on_branch_only_when_tests_pass(tmp_path):
    proj = tmp_path / "loja"
    shutil.copytree(ROOT / "examples/loja_real", proj, ignore=shutil.ignore_patterns("__pycache__", "logs", "*.db"))
    for cmd in (["git", "init", "-q"], ["git", "add", "."], ["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "v1"]):
        subprocess.run(cmd, cwd=proj, check=True, capture_output=True)
    inc = tmp_path / "inc.json"
    inc.write_text(json.dumps({"id": "INC-TESTE"}), encoding="utf-8")
    # a "recorded" fix that breaks the tests must be rejected, nothing applied
    bad = tmp_path / "bad"; bad.mkdir()
    (bad / "loja.py").write_text((proj / "loja.py").read_text(encoding="utf-8").replace("round(sum(", "round(2 * sum("), encoding="utf-8")
    assert fix(proj, inc, f'"{sys.executable}" -m pytest -q', agent="none", auto_approve=True, recorded=bad) is False
    assert subprocess.run(["git", "branch", "--show-current"], cwd=proj, capture_output=True, text=True).stdout.strip() in ("master", "main")
    # a good fix is applied on a new branch with a commit
    good = tmp_path / "good"; good.mkdir()
    (good / "loja.py").write_text((proj / "loja.py").read_text(encoding="utf-8").replace('i["qtd"] * i["preco"]', '(i["qtd"] or 0) * (i["preco"] or 0)'), encoding="utf-8")
    assert fix(proj, inc, f'"{sys.executable}" -m pytest -q', agent="none", auto_approve=True, recorded=good) is True
    assert subprocess.run(["git", "branch", "--show-current"], cwd=proj, capture_output=True, text=True).stdout.strip() == "aegis/inc-teste"
    assert changes(proj, good)[0] == [] or "(i[\"qtd\"] or 0)" in (proj / "loja.py").read_text(encoding="utf-8")
