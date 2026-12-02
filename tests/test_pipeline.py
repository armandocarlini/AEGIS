"""Orchestrator policy tests (deterministic stub agents; no LLM involved)."""
import shutil
from pathlib import Path

import pytest

from src.agent import SERVICE, Proposal
from src.detector import Detector
from src.pipeline import ROOT, Pipeline, PolicyError, State, sha256

GOOD = ROOT / "artifacts" / "scenarios" / "growth" / "proposal" / SERVICE  # recorded real agent fix (growth)


class StubAgent:
    def __init__(self, source: Path | None):
        self.name, self.source, self.calls = "stub", source, 0

    def propose_patch(self, incident, workspace, feedback=None):
        self.calls += 1
        f = workspace / SERVICE
        if self.source:
            shutil.copy2(self.source, f)
        else:  # a "patch" that changes nothing relevant -> the incident test keeps failing
            f.write_text(f.read_text(encoding="utf-8") + "\n# cosmetic change\n", encoding="utf-8")
        return Proposal("stub", "test", "stub diagnosis", "", [SERVICE])


def make(tmp_path, source, scenario="growth"):
    p = Pipeline(tmp_path / "rt", StubAgent(source), scenario)
    p.reset()
    for _ in range(3):
        p.monitor_window("normal")
    assert p.state == State.MONITORING, "normal usage must not open an incident"
    p.trigger()
    assert p.run_until_incident()
    return p


@pytest.mark.parametrize("scenario", ["growth", "gift", "dblock"])
def test_incident_appears_during_production_without_deploy(tmp_path, scenario):
    p = make(tmp_path, GOOD, scenario)
    assert p.active()["version"] == "2.4.0"            # no deploy happened
    assert not any(w["is_anomaly"] for w in p.windows if w["phase"] == "normal")
    if scenario != "growth":
        assert 500 in p.incident["http_status_observed"] and p.incident["error_messages"]


def test_failed_validation_blocks_promotion_and_limits_retries(tmp_path):
    p = make(tmp_path, None)
    assert p.investigate_and_validate() == State.FAILED
    assert p.agent.calls == 2
    with pytest.raises(PolicyError):
        p.approve(sha256(p.candidate_file), "prof")
    with pytest.raises(PolicyError):
        p.promote("2.4.1")
    assert p.active()["version"] == "2.4.0"


def test_rejection_keeps_active_version(tmp_path):
    p = make(tmp_path, GOOD)
    assert p.investigate_and_validate() == State.AWAITING_APPROVAL
    p.reject("prof", "quero revisar depois")
    assert p.state == State.REJECTED and p.active()["version"] == "2.4.0"
    with pytest.raises(PolicyError):
        p.promote("2.4.1")


def test_human_edit_requires_new_validation(tmp_path):
    p = make(tmp_path, GOOD)
    p.investigate_and_validate()
    old = p.validation["service_sha256"]
    new = p.edit_candidate(p.candidate_file.read_text(encoding="utf-8") + "\n# revisado pelo humano\n", "prof")
    assert new != old and p.state == State.PATCH_PROPOSED and p.validation is None
    with pytest.raises(PolicyError):
        p.approve(new, "prof")                         # must be tested again first
    assert p.validate() == State.AWAITING_APPROVAL
    p.approve(new, "prof")
    assert p.promote("2.4.1") == State.VERIFIED


def test_human_edit_that_breaks_the_fix_is_caught(tmp_path):
    p = make(tmp_path, GOOD)
    p.investigate_and_validate()
    broken = (ROOT / "src/scenarios/growth" / SERVICE).read_text(encoding="utf-8")  # reintroduces the N+1 loop
    p.edit_candidate(broken, "prof")
    assert p.validate() == State.TESTS_FAILED
    with pytest.raises(PolicyError):
        p.approve(sha256(p.candidate_file), "prof")


def test_approval_bound_to_validated_hash(tmp_path):
    p = make(tmp_path, GOOD)
    p.investigate_and_validate()
    with pytest.raises(PolicyError):
        p.approve("0" * 64, "prof")
    p.approve(p.validation["service_sha256"], "prof")
    p.candidate_file.write_text(p.candidate_file.read_text(encoding="utf-8") + "\n# tampered\n", encoding="utf-8")
    with pytest.raises(PolicyError):
        p.promote("2.4.1")
    assert p.approval is None and p.active()["version"] == "2.4.0"


def test_valid_approval_promotes_and_verifies(tmp_path):
    p = make(tmp_path, GOOD)
    p.investigate_and_validate()
    with pytest.raises(PolicyError):
        p.promote("2.4.1")
    p.approve(p.validation["service_sha256"], "prof")
    assert p.promote("2.4.1") == State.VERIFIED
    act = p.active()
    assert act["version"] == "2.4.1" and act["previous"] == "2.4.0" and act["sha256"] == p.approval["sha256"]
    assert (p.prod / "releases" / "2.4.0" / SERVICE).exists()
    after = [w for w in p.windows if w["phase"] == "after_fix"]
    assert max(w["db_queries_mean"] for w in after) <= 3


def test_detector_threshold_semantics():
    d = Detector.load()
    assert d.classify({"latency_mean_ms": 8, "latency_p95_ms": 11, "error_rate": 0, "db_queries_mean": 2, "request_count": 30})["is_anomaly"] is False
    assert d.classify({"latency_mean_ms": 28, "latency_p95_ms": 31, "error_rate": 0, "db_queries_mean": 26, "request_count": 30})["is_anomaly"] is True


def test_slow_fix_is_rolled_back_after_publication(tmp_path):
    """dblock: the agent's first fix removes the errors but waits too long between retries; the
    post-deploy verification sees the slowdown and the orchestrator restores the previous version."""
    p = make(tmp_path, ROOT / "artifacts/scenarios/dblock/proposal" / SERVICE, "dblock")
    assert p.investigate_and_validate() == State.AWAITING_APPROVAL   # it passes the tests...
    p.approve(p.validation["service_sha256"], "prof")
    assert p.promote("2.4.1") == State.ROLLED_BACK                    # ...but not production
    assert p.active()["version"] == "2.4.0"
