import json
import sys
import threading
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from src.project_lab import ProjectLab
from src.studio import create_server


def wait_until(fn, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if result := fn():
            return result
        time.sleep(0.1)
    pytest.fail("resultado não chegou antes do limite")


def test_project_lab_imports_validates_runs_and_monitors_a_project(tmp_path):
    entry = tmp_path / "main.py"
    entry.write_text("VALUE = 1\n", encoding="utf-8")
    launcher = "import main, time; print(main.VALUE, flush=True); time.sleep(30)"
    tests = "import main; assert main.VALUE in {2, 3, 4}"
    lab = ProjectLab(tmp_path, "access.jsonl", [sys.executable, "-c", launcher], [sys.executable, "-c", tests], 1)
    try:
        assert "main.py" in lab.import_project()["files"]
        assert not lab.run_project()["tests"]["passed"]
        assert lab.read_file("main.py")["code"] == "VALUE = 1\n"
        lab.save_file("main.py", "VALUE = 2\n")
        assert lab.run_project()["running"]
        assert wait_until(lambda: "2" in lab.status()["output"])
        lab.save_file("main.py", "VALUE = 3\n")
        assert "2" in lab.status()["output"]
        with pytest.raises(ValueError, match="aprovação"):
            lab.publish()
        assert lab.run_tests()["passed"]
        lab.approve()
        lab.save_file("main.py", "VALUE = 4\n")
        with pytest.raises(ValueError, match="aprovação"):
            lab.publish()
        assert lab.run_tests()["passed"]
        lab.approve()
        assert lab.publish()["running"]
        assert wait_until(lambda: "4" in lab.status()["output"])
        lab.stop_project()
        assert not lab.status()["running"]
        assert entry.read_text(encoding="utf-8") == "VALUE = 1\n"
        with pytest.raises(ValueError):
            lab.save_file("../main.py", "outside")

        log = tmp_path / "access.jsonl"
        first = int(time.time()) - 100
        with log.open("w", encoding="utf-8") as stream:
            for w in range(30):
                for i in range(5):
                    stream.write(json.dumps({"ts": first + w + i / 10, "latency_ms": 6 + w % 5, "status": 200}) + "\n")
        assert lab.learn("live")["source"] == "live"
        wait_until(lambda: lab.status()["monitor"]["watching"])
        with log.open("a", encoding="utf-8") as stream:
            for w in range(30, 34):
                for i in range(5):
                    stream.write(json.dumps({"ts": first + w + i / 10, "latency_ms": 60, "status": 500, "error": "bug"}) + "\n")
        incident = wait_until(lambda: lab.status()["monitor"]["incident"])
        assert incident["features"]["error_rate"] == 1
        assert incident["error_messages"][0]["message"] == "bug"
    finally:
        lab.close()


def test_project_bridge_requires_pairing_and_an_allowed_origin(tmp_path):
    lab = ProjectLab(tmp_path, "access.jsonl")
    allowed = "https://armandocarlini-aegis-self-healing.static.hf.space"
    try:
        with create_server(0, lab) as server:
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            url = f"http://127.0.0.1:{server.server_port}/api/project/status"
            auth = f"Bearer {server.project_token}"
            try:
                with pytest.raises(HTTPError) as missing:
                    urlopen(Request(url, headers={"Origin": allowed}))
                assert missing.value.code == 401
                with pytest.raises(HTTPError) as other:
                    urlopen(Request(url, headers={"Origin": "https://example.org", "Authorization": auth}))
                assert other.value.code == 403
                with urlopen(Request(url, headers={"Origin": allowed}, method="OPTIONS")) as preflight:
                    assert preflight.status == 204
                    assert preflight.headers["Access-Control-Allow-Origin"] == allowed
                with urlopen(Request(url, headers={"Origin": allowed, "Authorization": auth})) as response:
                    assert json.load(response)["project"] == tmp_path.name
            finally:
                server.shutdown()
                thread.join()
    finally:
        lab.close()
