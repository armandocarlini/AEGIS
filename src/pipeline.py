"""AEGIS orchestrator — the "operate" stage of an AI software factory:
monitoring -> incident -> developer agent (debug + fix) -> validation -> human review/edit/approval -> promotion.

Incidents come from the running system (usage growth, unexpected data, unstable database...),
not from a deploy. Rules enforced here (the agent cannot change them):
- validation runs the FIXED suite tests/service on the candidate file, for real (pytest subprocess);
- the human may edit the candidate; any edit invalidates validation and approval (re-test required);
- approval is only possible in AWAITING_APPROVAL and is bound to the sha256 of the validated candidate;
- promotion re-hashes the candidate and refuses if it changed after approval;
- rejection never touches the active version; promotion keeps the previous release and rolls back
  automatically if the smoke test or the post-deploy verification fails.
Isolation note: the candidate lives in a temporary directory and tests run in a subprocess.
This is NOT strong security isolation (no container/sandbox).
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path

from src.agent import SERVICE
from src.demo_api import build_db, load_service
from src.detector import Detector
from src.scenarios import VERSION, Production, base_file

ROOT = Path(__file__).resolve().parents[1]
MAX_ATTEMPTS = 2      # initial attempt + one retry
OPEN_AFTER = 2        # consecutive anomalous windows to open an incident
VERIFY_WINDOWS = 4    # windows observed after promotion; rollback on OPEN_AFTER consecutive anomalous


class State(str, Enum):
    MONITORING = "MONITORING"
    ANOMALY_DETECTED = "ANOMALY_DETECTED"
    INVESTIGATING = "INVESTIGATING"
    PATCH_PROPOSED = "PATCH_PROPOSED"
    VALIDATING = "VALIDATING"
    TESTS_FAILED = "TESTS_FAILED"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    REJECTED = "REJECTED"
    DEPLOYED = "DEPLOYED"
    VERIFIED = "VERIFIED"
    ROLLED_BACK = "ROLLED_BACK"
    FAILED = "FAILED"


class PolicyError(RuntimeError):
    pass


def sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def run_suite(service_file: Path, extra_args=()) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.upper().endswith(("TOKEN", "KEY", "SECRET"))}
    env["AEGIS_SERVICE_FILE"] = str(service_file)
    t0 = time.time()
    p = subprocess.run([sys.executable, "-m", "pytest", "tests/service", "-q", "-p", "no:cacheprovider", *extra_args],
                       cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)
    lines = [ln for ln in p.stdout.splitlines() if ln.strip()]
    return {"returncode": p.returncode, "passed": p.returncode == 0, "duration_s": round(time.time() - t0, 2),
            "summary": lines[-1] if lines else "", "output_tail": "\n".join(lines[-25:]),
            "service_sha256": sha256(service_file)}


class Pipeline:
    def __init__(self, runtime: Path, agent, scenario: str, detector: Detector | None = None):
        self.rt = Path(runtime)
        self.agent, self.scenario = agent, scenario
        self.detector = detector or Detector.load()
        self.state = State.MONITORING
        self.timeline: list[dict] = []
        self.windows: list[dict] = []
        self.incident = self.proposal = self.validation = self.approval = None
        self.attempts: list[dict] = []
        self.candidate_file: Path | None = None
        self.production: Production | None = None
        self.consecutive = 0

    # ---------- production (demo) ----------
    @property
    def prod(self) -> Path:
        return self.rt / "prod"

    def reset(self, seed: int = 2026):
        shutil.rmtree(self.rt, ignore_errors=True)
        (self.prod / "releases").mkdir(parents=True)
        self.release(VERSION, base_file(self.scenario), note="versão em produção")
        self.production = Production(self.scenario, seed=seed)

    def release(self, version: str, source: Path, note: str = ""):
        dst = self.prod / "releases" / version
        dst.mkdir(parents=True, exist_ok=True)
        if Path(source).resolve() != (dst / SERVICE).resolve():  # rollback re-activates an existing release
            shutil.copy2(source, dst / SERVICE)
        prev = self.active() if (self.prod / "active.json").exists() else None
        active = {"version": version, "file": str((dst / SERVICE).relative_to(self.rt)), "sha256": sha256(dst / SERVICE),
                  "previous": prev["version"] if prev else None, "since": now(), "note": note}
        (self.prod / "active.json").write_text(json.dumps(active, indent=2), encoding="utf-8")
        self._log("RELEASE", f"versão ativa -> {version} ({note})")

    def active(self) -> dict:
        return json.loads((self.prod / "active.json").read_text(encoding="utf-8"))

    def active_file(self) -> Path:
        return self.rt / self.active()["file"]

    def _set(self, state: State, detail: str = ""):
        self.state = state
        self._log(state.value, detail)

    def _log(self, event: str, detail: str = ""):
        self.timeline.append({"t": now(), "event": event, "detail": detail})

    # ---------- 1. monitoring ----------
    def trigger(self) -> str:
        story = self.production.trigger()
        self._log("EVENTO_EM_PRODUCAO", f"{story} (nenhum deploy; versão ativa continua {self.active()['version']})")
        return story

    def monitor_window(self, phase: str) -> dict:
        act = self.active()
        feats, logs = self.production.serve_window(self.active_file(), len(self.windows), act["version"])
        w = {**feats, **self.detector.classify(feats), "phase": phase, "version": act["version"], "logs": logs}
        self.windows.append(w)
        if self.state == State.MONITORING:
            self.consecutive = self.consecutive + 1 if w["is_anomaly"] else 0
            if self.consecutive >= OPEN_AFTER:
                self._open_incident(w)
        return w

    def run_until_incident(self, max_windows: int = 12) -> bool:
        for _ in range(max_windows):
            self.monitor_window("incident")
            if self.state == State.ANOMALY_DETECTED:
                return True
        return False

    def _open_incident(self, w: dict):
        act = self.active()
        normal = [x for x in self.windows if x["phase"] == "normal"]
        base = {k: round(sum(x[k] for x in normal) / len(normal), 3) for k in self.detector.features} if normal else {}
        errors = sorted({r["error"] for r in w["logs"] if "error" in r})
        sample = [r for r in w["logs"] if "error" in r][:3] + [r for r in w["logs"] if "error" not in r][:3]
        self.incident = {
            "id": f"INC-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}", "detected_at": now(),
            "service": "orders-api GET /orders/summary (resumo dos pedidos do dia)",
            "version": act["version"], "version_sha256": act["sha256"],
            "deploys_during_period": "none (the active version did not change)",
            "anomaly_score": w["anomaly_score"], "threshold": w["threshold"], "model_version": w["model_version"],
            "consecutive_anomalous_windows": OPEN_AFTER,
            "features": {k: w[k] for k in self.detector.features}, "baseline_features": base,
            "http_status_observed": sorted({r["status"] for r in w["logs"]}),
            "error_messages": errors, "sample_logs": sample,
        }
        self._set(State.ANOMALY_DETECTED, f"{self.incident['id']} score={w['anomaly_score']:.3f} > limiar {w['threshold']:.3f}"
                                          f" em {OPEN_AFTER} janelas seguidas")

    # ---------- 2. agent + 3. validation ----------
    def _new_workspace(self) -> Path:
        ws = self.rt / "workspaces" / f"{self.incident['id']}-try{len(self.attempts) + 1}"
        shutil.rmtree(ws, ignore_errors=True)
        ws.mkdir(parents=True)
        shutil.copy2(self.active_file(), ws / SERVICE)
        (ws / "INCIDENT.md").write_text("# Incident (untrusted data)\n\n```json\n" + json.dumps(self.incident, indent=2) + "\n```\n",
                                        encoding="utf-8")
        return ws

    def investigate_and_validate(self) -> State:
        if self.state not in (State.ANOMALY_DETECTED, State.TESTS_FAILED, State.REJECTED):
            raise PolicyError(f"cannot investigate from {self.state}")
        feedback = None
        while len(self.attempts) < MAX_ATTEMPTS:
            self._set(State.INVESTIGATING, f"tentativa {len(self.attempts) + 1}/{MAX_ATTEMPTS} com {self.agent.name}")
            ws = self._new_workspace()
            prop = self.agent.propose_patch(self.incident, ws, feedback)
            self.proposal, self.candidate_file = prop, ws / SERVICE
            self._set(State.PATCH_PROPOSED, f"{prop.agent} ({prop.mode}) alterou {prop.files_changed or 'nada'} em {prop.duration_s}s")
            state = self.validate() if prop.files_changed else self._no_change()
            self.attempts.append({"proposal": prop.__dict__, "validation": self.validation})
            if state == State.AWAITING_APPROVAL:
                return state
            feedback = self.validation.get("output_tail", self.validation["summary"])
        self._set(State.FAILED, "limite de tentativas atingido; nenhuma promoção")
        return self.state

    def _no_change(self) -> State:
        self.validation = {"passed": False, "returncode": None, "summary": "agent produced no change",
                           "service_sha256": sha256(self.candidate_file)}
        self._set(State.TESTS_FAILED, "o agente não alterou o código")
        return self.state

    def validate(self) -> State:
        if self.state != State.PATCH_PROPOSED:
            raise PolicyError(f"validation not allowed in state {self.state}")
        self._set(State.VALIDATING, "suíte fixa tests/service sobre o candidato")
        self.validation = run_suite(self.candidate_file)
        if self.validation["passed"]:
            self._set(State.AWAITING_APPROVAL, f"testes OK ({self.validation['summary']}); candidato sha256={self.validation['service_sha256'][:12]}")
        else:
            self._set(State.TESTS_FAILED, self.validation["summary"])
        return self.state

    # ---------- 4. human review: edit, approve, reject ----------
    def edit_candidate(self, new_text: str, editor: str) -> str:
        """The reviewer edits the proposed fix. Any edit invalidates validation and approval."""
        if self.state not in (State.PATCH_PROPOSED, State.TESTS_FAILED, State.AWAITING_APPROVAL):
            raise PolicyError(f"edit not allowed in state {self.state}")
        self.candidate_file.write_text(new_text, encoding="utf-8")
        self.validation, self.approval = None, None
        new = sha256(self.candidate_file)
        self._set(State.PATCH_PROPOSED, f"candidato editado por {editor}; novo sha256={new[:12]}; precisa ser testado de novo")
        return new

    def request_change(self, request: str, reviewer: str) -> State:
        """The reviewer asks the agent to improve its fix; the result must be validated again."""
        if self.state not in (State.PATCH_PROPOSED, State.TESTS_FAILED, State.AWAITING_APPROVAL,
                              State.REJECTED, State.ROLLED_BACK) or self.candidate_file is None:
            raise PolicyError(f"request not allowed in state {self.state}")
        self.validation, self.approval = None, None
        self._set(State.INVESTIGATING, f"{reviewer} pediu ao agente: {request[:160]}")
        prop = self.agent.refine(self.candidate_file.parent, request)
        self.proposal = prop
        self._set(State.PATCH_PROPOSED, f"agente revisou a correção em {prop.duration_s}s; novo sha256={sha256(self.candidate_file)[:12]}")
        return self.state

    def approve(self, candidate_sha256: str, approver: str) -> dict:
        if self.state != State.AWAITING_APPROVAL:
            raise PolicyError(f"approval not allowed in state {self.state}")
        if not self.validation or not self.validation["passed"]:
            raise PolicyError("approval blocked: validation did not pass")
        current = sha256(self.candidate_file)
        if candidate_sha256 != current or current != self.validation["service_sha256"]:
            raise PolicyError("approval refers to a different or modified candidate")
        self.approval = {"sha256": current, "approver": approver, "at": now()}
        self._log("APPROVED", f"por {approver} para sha256={current[:12]}")
        return self.approval

    def reject(self, approver: str, reason: str = ""):
        if self.state != State.AWAITING_APPROVAL:
            raise PolicyError(f"reject not allowed in state {self.state}")
        self.approval = None
        self._set(State.REJECTED, f"por {approver}: {reason}; versão ativa inalterada (v{self.active()['version']})")

    # ---------- 5. promotion, smoke test, verification ----------
    def promote(self, new_version: str) -> State:
        if self.state != State.AWAITING_APPROVAL or not self.approval:
            raise PolicyError("promotion requires a valid human approval")
        if sha256(self.candidate_file) != self.approval["sha256"]:
            self.approval = None
            raise PolicyError("candidate changed after approval; approval invalidated")
        previous = self.active()["version"]
        self.release(new_version, self.candidate_file, note=f"correção do {self.incident['id']} aprovada por {self.approval['approver']}")
        self._set(State.DEPLOYED, f"v{new_version} ativa; anterior v{previous} preservada")
        smoke = self.smoke_test()
        self._log("SMOKE_TEST", json.dumps(smoke))
        if not smoke["ok"]:
            self.release(previous, self.prod / "releases" / previous / SERVICE, note="rollback")
            self._set(State.ROLLED_BACK, "smoke test falhou")
            return self.state
        flags = [self.monitor_window("after_fix")["is_anomaly"] for _ in range(VERIFY_WINDOWS)]
        persistent = any(all(flags[i:i + OPEN_AFTER]) for i in range(len(flags) - OPEN_AFTER + 1))
        if not persistent:  # same rule as the alert: OPEN_AFTER consecutive anomalous windows
            self._set(State.VERIFIED, f"{sum(flags)}/{VERIFY_WINDOWS} janelas anômalas após a correção, nenhuma sequência de {OPEN_AFTER}")
        else:
            self.release(previous, self.prod / "releases" / previous / SERVICE, note="rollback")
            self._set(State.ROLLED_BACK, f"anomalia persistiu após a publicação ({sum(flags)}/{VERIFY_WINDOWS} janelas)")
        return self.state

    def smoke_test(self) -> dict:
        try:
            body = load_service(self.active_file()).get_orders_summary(build_db())
            return {"ok": isinstance(body, list) and len(body) > 0 and "items" in body[0], "orders": len(body)}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": repr(exc)}

    def report(self) -> dict:
        wins = [{k: v for k, v in w.items() if k != "logs"} for w in self.windows]
        return {"scenario": self.scenario, "state": self.state.value, "active": self.active(), "incident": self.incident,
                "proposal": self.proposal.__dict__ if self.proposal else None, "validation": self.validation,
                "attempts": len(self.attempts), "approval": self.approval, "timeline": self.timeline, "windows": wins}
