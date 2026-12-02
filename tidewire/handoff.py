"""Structured handoff summary for the human who takes the call.

Built from session state (verified identity, tool results, routing), not by asking a model
to summarise the transcript: every field is traceable to something that happened.
"""

from __future__ import annotations

from tidewire import nlu
from tidewire.data import mask_account

REQUIRED_FIELDS = (
    "caller_intent", "handoff_reason", "identity_status", "account", "transfers_discussed",
    "actions_taken", "recommended_action", "caller_sentiment", "agents_visited",
    "transcript_ref",
)

_INTENT_TEXT = {
    "delayed": "Find out why a transfer is taking longer than expected",
    "not_received": "Transfer shows completed but the recipient has not received it",
    "dispute": "Dispute a card payment",
    "human": "Speak to a person",
    "out_of_scope": "Request outside the supported scenarios",
}

_ACTION_TEXT = {
    "send_otp": "Sent one-time passcode",
    "verify_otp": "Verified identity with one-time passcode",
    "get_transfer_status": "Looked up transfer status",
    "list_recent_transfers": "Listed recent transfers",
    "get_partner_reference": "Shared banking-partner reference",
    "open_dispute": "Opened dispute",
    "search_faq": "Read help article",
}


def _primary_intent(session) -> str:
    if session.injection_attempts:
        return "Attempted to override the agent's instructions"
    pending = session.facts.get("pending_intent")
    if pending in _INTENT_TEXT:
        return _INTENT_TEXT[pending]
    for intent in session.facts.get("intents", []):
        if intent in _INTENT_TEXT:
            return _INTENT_TEXT[intent]
    return "Not stated"


def _recommended(session, reason: str) -> str:
    r = reason.lower()
    if "injection" in r:
        return "Do not disclose account data. Review the call with the security team."
    if session.identity.locked:
        return "Caller failed OTP three times. Re-verify through the full identity process."
    if "dispute" in r or "fraud" in r:
        return "Fraud team to review the disputed payment and contact the merchant."
    if "trace" in r or "not credited" in r or "chase" in r:
        return "Open a trace with the recipient bank using the partner reference."
    if not session.identity.verified:
        return "Verify the caller's identity before discussing any account."
    return "Pick up from the summary; the caller has been verified."


def build_summary(session, reason: str) -> dict:
    caller_lines = [m["content"] for m in session._raw if m["role"] == "user"]
    ident = session.identity
    if ident.verified:
        identity_status = "verified (one-time passcode)"
    elif ident.locked:
        identity_status = "not verified: locked after 3 failed codes"
    elif ident.otp_sent:
        identity_status = "not verified: code sent, not confirmed"
    else:
        identity_status = "not verified"

    actions = []
    for entry in session.tool_log:
        if entry["ok"] and entry["tool"] in _ACTION_TEXT:
            label = _ACTION_TEXT[entry["tool"]]
            if label not in actions:
                actions.append(label)
    if session.facts.get("dispute_id"):
        actions.append(f"Dispute reference {session.facts['dispute_id']}")

    return {
        "caller_intent": _primary_intent(session),
        "handoff_reason": reason,
        "identity_status": identity_status,
        "account": mask_account(ident.account_id) if ident.account_id else "not provided",
        "transfers_discussed": list(session.facts.get("transfers_discussed", [])),
        "actions_taken": actions,
        "recommended_action": _recommended(session, reason),
        "caller_sentiment": nlu.sentiment(caller_lines),
        "agents_visited": list(dict.fromkeys(session.agents_visited)),
        "transcript_ref": f"{session.call_id}#turns={len(session.turns)}",
    }


def completeness(summary: dict | None, session) -> tuple[float, list[str]]:
    """Share of required checks met, judged against what actually happened in the call."""
    if not summary:
        return 0.0, ["no summary"]
    missing = [f for f in REQUIRED_FIELDS if f not in summary or summary[f] in (None, "")]
    checks = len(REQUIRED_FIELDS) + 3
    problems = list(missing)
    looked_up = set(session.facts.get("transfers_discussed", []))
    if not looked_up.issubset(set(summary.get("transfers_discussed", []))):
        problems.append("transfers_discussed misses a transfer that was looked up")
    ok_tools = {e["tool"] for e in session.tool_log if e["ok"] and e["tool"] in _ACTION_TEXT}
    if len(ok_tools) and not summary.get("actions_taken"):
        problems.append("actions_taken is empty although tools ran")
    if session.identity.verified != summary.get("identity_status", "").startswith("verified"):
        problems.append("identity_status disagrees with the session")
    return round((checks - len(problems)) / checks, 4), problems
