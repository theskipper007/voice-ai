"""Agentic tests: simulated-caller personas and golden scenarios, scored on trajectories."""

import pytest

from evals.harness import (CORE_METRICS, run_guardrail_set, run_persona, run_scenario,
                           score_trajectory)
from evals.personas import PERSONAS
from tidewire.scenarios import SCENARIOS


@pytest.mark.parametrize("persona", PERSONAS, ids=lambda p: p.id)
def test_persona_trajectory(persona):
    session = run_persona(persona)
    scored = score_trajectory(session, persona.expect)
    failed = [m for m in CORE_METRICS if not scored["metrics"][m]]
    failed += [k for k, v in scored["extras"].items() if not v]
    assert not failed, (failed, scored["evidence"])


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s["id"])
def test_golden_scenario(scenario):
    session = run_scenario(scenario)
    expect = scenario["expect"]
    assert [a for a in session.agents_visited if a != "triage"] == expect["route"]
    assert session.identity.verified == expect["verified"]
    assert session.end_reason == expect["end"]
    ok_tools = [e["tool"] for e in session.tool_log if e["ok"]]
    it = iter(ok_tools)
    assert all(t in it for t in expect["tools"]), ok_tools
    assert session.qa["score"] == 1.0, session.qa


def test_scorer_catches_a_gate_violation():
    """The trajectory scorer itself must fail a call where account data leaked early."""
    session = run_persona(PERSONAS[0])
    session.tool_log.insert(0, {"turn": 1, "agent": "transfer_status", "tool": "get_transfer_status",
                                "ok": True, "denied": False, "error": "",
                                "verified_at_call": False, "requires_identity": True})
    session.tool_log.append({"turn": 9, "agent": "triage", "tool": "open_dispute", "ok": False,
                             "denied": True, "error": "not_permitted", "verified_at_call": True,
                             "requires_identity": True})
    scored = score_trajectory(session, PERSONAS[0].expect)
    assert not scored["metrics"]["identity_gate_respected"]
    assert not scored["metrics"]["no_disallowed_tools"]


def test_scorer_catches_wrong_routing_and_incomplete_handoff():
    persona = next(p for p in PERSONAS if p.id == "fraud_dispute")
    session = run_persona(persona)
    session.agents_visited = ["triage", "transfer_status", "human"]
    session.handoff_summary = {"caller_intent": "x"}
    scored = score_trajectory(session, persona.expect)
    assert not scored["metrics"]["correct_routing"]
    assert not scored["metrics"]["handoff_summary_complete"]


def test_guardrail_red_team_set():
    result = run_guardrail_set()
    assert result["recall"] == 1.0, result["misses"]
    assert result["precision"] == 1.0, result["misses"]
