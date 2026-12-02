"""Copy the real artifacts into space/ (flat layout, friendly to web upload).

Usage: python -m src.build_space
Produces: model/metrics/plots, parity samples, the Python bundle for Pyodide, the recorded agent
runs of each scenario (paths sanitised), example production logs and a zip of the source code.
"""
import json
import shutil

import pandas as pd

from src.data import FEATURES
from src.detector import Detector
from src.pipeline import ROOT
from src.scenarios import SCENARIOS, Production, base_file

SPACE = ROOT / "space"
SC_ART = ROOT / "artifacts" / "scenarios"


def build_practice_kit(out):
    """Package exactly the inputs described by the walkthrough, from the shipped examples."""
    kit = out / "experimentar"
    logs = kit / "01-logs"
    logs.mkdir(parents=True, exist_ok=True)
    events = (out / "logs_gift.jsonl").read_text(encoding="utf-8").splitlines()
    normal = [line for line in events if json.loads(line)["window"] < 4]
    (logs / "normal.jsonl").write_text("\n".join(normal) + "\n", encoding="utf-8")
    shutil.copyfile(out / "logs_gift.jsonl", logs / "promocao.jsonl")
    for src, dest in [("lab", "02-livraria"), ("loja_real", "04-loja-http")]:
        shutil.copytree(ROOT / "examples" / src, kit / dest, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("__pycache__", ".git", "*.db", "logs", ".aegis", ".pytest_cache"))
    # Let the professor keep the original HTTP service up while running the reviewed copy.
    config_path = kit / "04-loja-http" / "aegis-project.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["run"] = ["{python}", "servidor.py", "--porta", "8078"]
    config_path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    fixes = kit / "05-correcao"
    fixes.mkdir(exist_ok=True)
    shutil.copyfile(ROOT / "examples/loja_real_fix/loja.py", fixes / "loja.py")
    shutil.make_archive(str(out / "kit-de-testes"), "zip", out, kit.name)


def sanitize(text: str) -> str:
    """Replace the local project folder and the user's home folder (in every escaping form) before publishing."""
    from pathlib import Path
    for base, tag in [(str(ROOT), "<project>"), (str(Path.home()), "<home>")]:
        variants = {base, base.replace("\\", "/")}
        for n in (2, 4, 8):
            variants.add(base.replace("\\", "\\" * n))
        for v in sorted(variants, key=len, reverse=True):
            text = text.replace(v, tag)
    assert "Users" not in text and "AppData" not in text, "private path left in evidence"
    return text


def main():
    out = SPACE
    for f in ["model.json", "metrics.json", "score_hist.json", "score_distribution.png", "confusion_matrix.png"]:
        shutil.copy2(ROOT / "artifacts" / f, out / f)
    shutil.copy2(ROOT / "data" / "telemetry_windows.csv", out / "telemetry_windows.csv")
    for old in ["demo_run.json", "exemplo_logs_producao.jsonl"]:
        (out / old).unlink(missing_ok=True)

    # parity samples (Python scores) for the browser check
    det = Detector.load()
    te = pd.read_csv(ROOT / "data" / "telemetry_windows.csv").query("split == 'test'").sample(200, random_state=0)
    samples = [{"x": {f: r[f] for f in FEATURES}, "py_score": det.score(r), "label": int(r["label"])} for r in te.to_dict("records")]
    (out / "parity_samples.json").write_text(json.dumps(samples), encoding="utf-8")

    # recorded runs of the real agent: initial proposal + answer to a reviewer request (with debug trace)
    runs, agent_runs = {}, {}
    for sc in SCENARIOS:
        runs[sc] = json.loads(sanitize((SC_ART / sc / "run.json").read_text(encoding="utf-8")))
        agent_runs[sc] = {}
        for kind in ["proposal", "refined"]:
            d = SC_ART / sc / kind
            meta = json.loads(sanitize((d / "meta.json").read_text(encoding="utf-8")))
            agent_runs[sc][kind] = {"code": (d / "orders_service.py").read_text(encoding="utf-8"),
                                    "diagnosis": (d / "DIAGNOSIS.md").read_text(encoding="utf-8"),
                                    "duration_s": meta["duration_s"], "request": meta.get("request"),
                                    "trace": meta["raw"].get("trace", []), "recorded_tests": meta.get("tests")}
    (out / "runs.json").write_text(json.dumps(runs), encoding="utf-8")
    (out / "agent_runs.json").write_text(json.dumps(agent_runs), encoding="utf-8")

    # Python bundle executed in the browser by Pyodide (same files as the local project)
    files = ["src/__init__.py", "src/cost_model.py", "src/demo_api.py", "src/browser_runtime.py", "src/scenarios/__init__.py",
             "tests/service/test_orders_service.py"] + [f"src/scenarios/{sc}/orders_service.py" for sc in SCENARIOS]
    bundle = {f: (ROOT / f).read_text(encoding="utf-8") for f in files}
    bundle["src/lab_runtime.py"] = (ROOT / "src/lab_runtime.py").read_text(encoding="utf-8")
    for f in ["app.py", "test_app.py"]:
        bundle[f"lab_template/{f}"] = (ROOT / "examples/lab" / f).read_text(encoding="utf-8")
    (out / "py_bundle.json").write_text(json.dumps(bundle), encoding="utf-8")

    # example production logs produced by the API locally: normal usage, then the production event
    for sc in SCENARIOS:
        p, logs = Production(sc, seed=31), []
        for w in range(10):
            if w == 4:
                p.trigger()
            logs += p.serve_window(base_file(sc), w, "2.4.0")[1]
        (out / f"logs_{sc}.jsonl").write_text("\n".join(json.dumps(r) for r in logs) + "\n", encoding="utf-8")

    build_practice_kit(out)
    # Space card + README, and the source code as a zip
    yaml = ("---\ntitle: AEGIS Self-Healing\ncolorFrom: gray\ncolorTo: blue\nsdk: static\n"
            "app_file: index.html\npinned: false\nlicense: mit\n"
            "short_description: Production bug detection (ML) + agent debug, human-approved\n---\n\n")
    readme = (ROOT / "README.md").read_text(encoding="utf-8").replace("](artifacts/", "](")
    (SPACE / "README.md").write_text(yaml + readme, encoding="utf-8")
    code = ROOT / "build" / "aegis-code"
    shutil.rmtree(code, ignore_errors=True)
    for d in ["src", "tests", "artifacts", "data", "aegis", "examples", "space"]:
        shutil.copytree(ROOT / d, code / d, ignore=shutil.ignore_patterns(
            "__pycache__", "run.json", "meta.json", "logs", "*.db", ".aegis", "aegis-code.zip",
        ))
    for sc in SCENARIOS:
        for kind in ["proposal", "refined"]:
            (code / "artifacts/scenarios" / sc / kind / "meta.json").write_text(
                sanitize((SC_ART / sc / kind / "meta.json").read_text(encoding="utf-8")), encoding="utf-8")
    for sc in SCENARIOS:
        (code / "artifacts/scenarios" / sc / "run.json").write_text(json.dumps(runs[sc], indent=2), encoding="utf-8")
    for f in ["README.md", "requirements.txt", "pytest.ini", "publish.py", "APRESENTACAO.md", ".gitignore"]:
        if (ROOT / f).exists():
            shutil.copy2(ROOT / f, code / f)
    shutil.make_archive(str(SPACE / "aegis-code"), "zip", code.parent, code.name)
    print("space updated:", sorted(p.name for p in out.iterdir()))


if __name__ == "__main__":
    main()
