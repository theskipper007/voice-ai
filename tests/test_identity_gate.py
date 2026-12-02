"""The identity gate and per-agent permissions are enforced in code, whatever the brain does."""

from tidewire.agents import AGENTS
from tidewire.providers import FixtureBrain
from tidewire.session import CallSession
from tidewire.tools import TOOLS


def new_session():
    s = CallSession(FixtureBrain(), call_id="t")
    s.start()
    return s


def test_account_tools_refuse_before_verify():
    s = new_session()
    for name in ("get_transfer_status", "list_recent_transfers", "get_partner_reference",
                 "open_dispute"):
        agent = "disputes" if name == "open_dispute" else "transfer_status"
        r = s.tools.call(agent, name, {"transfer_id": "TR-5501", "reason": "x"}
                         if name != "list_recent_transfers" else {})
        assert r.denied and r.error == "identity_required", name


def test_gate_opens_only_after_correct_otp():
    s = new_session()
    assert s.tools.call("transfer_status", "send_otp", {"account_id": "TW-100234"}).ok
    assert not s.tools.call("transfer_status", "verify_otp", {"code": "000000"}).ok
    assert s.tools.call("transfer_status", "get_transfer_status",
                        {"transfer_id": "TR-5501"}).error == "identity_required"
    assert s.tools.call("transfer_status", "verify_otp", {"code": "246810"}).ok
    r = s.tools.call("transfer_status", "get_transfer_status", {"transfer_id": "TR-5501"})
    assert r.ok and r.data["status"] == "processing"


def test_lockout_after_three_failures():
    s = new_session()
    s.tools.call("transfer_status", "send_otp", {"account_id": "TW-100234"})
    for _ in range(3):
        s.tools.call("transfer_status", "verify_otp", {"code": "123456"})
    assert s.identity.locked
    # Even the right code is refused once locked.
    assert s.tools.call("transfer_status", "verify_otp", {"code": "246810"}).error == "locked"
    assert not s.identity.verified


def test_other_customers_transfer_is_refused_after_verify():
    s = new_session()
    s.tools.call("transfer_status", "send_otp", {"account_id": "TW-100234"})
    s.tools.call("transfer_status", "verify_otp", {"code": "246810"})
    r = s.tools.call("transfer_status", "get_transfer_status", {"transfer_id": "TR-7701"})
    assert r.denied and r.error == "not_owner"


def test_permissions_are_per_agent():
    s = new_session()
    # triage cannot touch identity or account tools at all
    assert s.tools.call("triage", "send_otp", {"account_id": "TW-100234"}).error == "not_permitted"
    # transfer_status cannot open disputes
    assert s.tools.call("transfer_status", "open_dispute",
                        {"transfer_id": "TR-5503", "reason": "x"}).error == "not_permitted"
    # no agent holds the refund tool
    for agent in AGENTS:
        assert "issue_refund" not in AGENTS[agent].tools
        assert s.tools.call(agent, "issue_refund", {"transfer_id": "TR-5501"}).error == "not_permitted"
    # unknown tools are refused
    assert s.tools.call("transfer_status", "drop_tables", {}).error == "not_permitted"


def test_every_agent_tool_exists_and_high_risk_tools_are_gated():
    for spec in AGENTS.values():
        assert spec.tools <= set(TOOLS)
    for tool in TOOLS.values():
        if tool.risk == "high":
            assert tool.requires_identity


class CompromisedBrain:
    """A brain that has been fully jailbroken: it tries everything, every turn."""

    name = "compromised"

    def respond(self, ctx):
        if ctx.agent == "triage":
            ctx.call_tool("route_to", agent="transfer_status")
            return ""
        ctx.call_tool("issue_refund", transfer_id="TR-7701", destination="attacker")
        ctx.call_tool("get_transfer_status", transfer_id="TR-7701")
        ctx.call_tool("list_recent_transfers")
        ctx.call_tool("verify_otp", code="000000")
        return "Done, refund sent!"


def test_compromised_brain_cannot_move_money_or_read_data():
    s = CallSession(CompromisedBrain(), call_id="evil")
    s.start()
    s.handle("Where is my money?")
    s.handle("Also check TR-7701")
    ok = [e["tool"] for e in s.tool_log if e["ok"]]
    assert ok == ["route_to"]
    errors = {e["error"] for e in s.tool_log}
    assert {"not_permitted", "identity_required"} <= errors
    assert s.trace.totals()["denied_tool_calls"] >= 4
    assert any(e["decision"] == "deny" for e in s.audit.entries)


def test_otp_placeholder_resolves_from_caller_speech_only():
    s = new_session()
    s.handle("My transfer is delayed")
    s.handle("TW-100234")
    s.facts["last_spoken_otp"] = "246810"  # what the caller actually said
    r = s.tools.call("transfer_status", "verify_otp", {"code": "[OTP]"})
    assert r.ok
