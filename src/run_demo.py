"""End-to-end local run of AEGIS on one production scenario.

  python -m src.run_demo --scenario growth            # live agent if `claude` CLI exists; asks for approval
  python -m src.run_demo --scenario gift --agent replay
  python -m src.run_demo --scenario dblock --decision approve --approver "nome"

Scenarios (bugs that appear while the system is running, no deploy):
  growth  usage growth (promotion)          -> repeated queries per order (N+1) slow the summary down
  gift    unexpected data (gift, no price)   -> HTTP 500 on the summary
  dblock  unstable database (backup lock)    -> part of the requests fail with "database is locked"

Writes the evidence to artifacts/scenarios/<scenario>/ (run.json + recorded proposal for replay).
"""
from __future__ import annotations

import argparse
import json
import shutil
import time

from src.agent import SERVICE, ClaudeCodeAgent, ReplayAgent
from src.pipeline import ROOT, Pipeline, State, run_suite
from src.scenarios import SCENARIOS

ART = ROOT / "artifacts" / "scenarios"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", choices=list(SCENARIOS), default="growth")
    ap.add_argument("--agent", choices=["auto", "live", "replay"], default="auto")
    ap.add_argument("--decision", choices=["ask", "approve", "reject"], default="ask")
    ap.add_argument("--approver", default="operador-local")
    ap.add_argument("--refine", default="", help="pedido do revisor ao agente depois da primeira proposta")
    a = ap.parse_args()
    out = ART / a.scenario
    out.mkdir(parents=True, exist_ok=True)

    live = ClaudeCodeAgent()
    agent = live if a.agent == "live" or (a.agent == "auto" and live.available()) else ReplayAgent(out / "proposal")
    p = Pipeline(ROOT / "runtime" / a.scenario, agent, a.scenario)
    p.reset()
    sc = SCENARIOS[a.scenario]
    print(f"Cenário: {sc['title']}")

    print("[1] Sistema em produção, uso normal")
    for _ in range(3):
        p.monitor_window("normal")
    print(f"[2] Evento em produção: {p.trigger()}")
    t_event = time.time()
    if not p.run_until_incident():
        print("Nenhum incidente aberto; fim."); return
    t_detect = time.time()
    inc = p.incident
    print(f"    {inc['id']} score={inc['anomaly_score']:.3f}; HTTP {inc['http_status_observed']}; erros: {inc['error_messages']}")

    print("[3] Suíte fixa contra a versão em produção")
    before = run_suite(p.active_file())
    print("   ", before["summary"])

    print(f"[4] Agente: {agent.name}")
    p.investigate_and_validate()
    print("   ", p.state.value, p.validation["summary"] if p.validation else "")
    if p.proposal:
        print(p.proposal.diff)
    record = p.proposal and p.proposal.mode == "live" and p.validation and p.validation["passed"]
    if record:
        save(out, "proposal", p, inc)

    if a.refine and p.state == State.AWAITING_APPROVAL and hasattr(agent, "refine"):
        print(f"[4b] Revisor pede ao agente: {a.refine}")
        p.request_change(a.refine, a.approver)
        p.validate()
        print("   ", p.state.value, p.validation["summary"])
        if record and p.validation["passed"]:
            save(out, "refined", p, inc, request=a.refine)

    decision = a.decision
    if p.state == State.AWAITING_APPROVAL and decision == "ask":
        sha = p.validation["service_sha256"]
        decision = "approve" if input(f"Aprovar candidato sha256={sha[:12]}? [s/N] ").strip().lower() == "s" else "reject"
    if p.state == State.AWAITING_APPROVAL:
        if decision == "approve":
            p.approve(p.validation["service_sha256"], a.approver)
            p.promote("2.4.1")
        else:
            p.reject(a.approver, "rejeitado na revisão")
    t_end = time.time()
    print("[5] Estado final:", p.state.value, "| versão ativa:", p.active()["version"])

    rep = p.report()
    rep["validation_before_fix"] = before
    rep["timings_s"] = {"event_to_detection": round(t_detect - t_event, 2), "detection_to_end": round(t_end - t_detect, 2)}
    (out / "run.json").write_text(json.dumps(rep, indent=2, default=str), encoding="utf-8")
    if record:
        print(f"Propostas reais gravadas em {out.relative_to(ROOT)} (replay).")


def save(out, kind: str, p, inc, request: str | None = None):
    """Record a real agent proposal (code, diagnosis, debug trace) so the Space can replay it."""
    d = out / kind
    d.mkdir(parents=True, exist_ok=True)
    shutil.copy2(p.candidate_file, d / SERVICE)
    (d / "DIAGNOSIS.md").write_text(p.proposal.diagnosis, encoding="utf-8")
    (d / "meta.json").write_text(json.dumps({"recorded_from": p.proposal.agent, "incident": inc["id"], "request": request,
                                             "duration_s": p.proposal.duration_s, "tests": p.validation["summary"],
                                             "diff": p.proposal.diff, "raw": p.proposal.raw}, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
