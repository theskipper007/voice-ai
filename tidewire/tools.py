"""Tool registry and the gated tool runner.

Every tool call from every agent, scripted or model-driven, goes through ``ToolRunner.call``.
The runner enforces, in this order:

1. Permission: the tool must be in the calling agent's allow-list (``agents.AGENTS``).
2. Identity gate: tools marked ``requires_identity`` refuse to run until ``verify_otp``
   has succeeded in this call.
3. Ownership: account tools only see transfers that belong to the verified account.

The gate lives here, in code, not in a prompt, so a jailbroken or confused model cannot
talk its way past it.
"""

from __future__ import annotations

import hashlib
import hmac
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from tidewire import kb
from tidewire.data import ACCOUNTS, find_transfer, mask_account

MAX_OTP_ATTEMPTS = 3
MAX_OTP_SENDS = 3


@dataclass
class ToolResult:
    ok: bool
    data: dict = field(default_factory=dict)
    error: str = ""
    denied: bool = False  # True when the runner refused (permission / identity / ownership)

    def as_dict(self) -> dict:
        return {"ok": self.ok, "data": self.data, "error": self.error, "denied": self.denied}


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict
    requires_identity: bool
    risk: str  # "low" | "medium" | "high"
    fn: Callable[..., ToolResult]

    def openai_schema(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


def _obj(props: dict | None = None, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props or {}, "required": required or []}


_STR = {"type": "string"}


# --------------------------------------------------------------------------- tools


def _send_otp(session, account_id: str = "") -> ToolResult:
    ident = session.identity
    account = ACCOUNTS.get((account_id or "").upper())
    if account is None:
        return ToolResult(False, error="account_not_found")
    if ident.otp_sends >= MAX_OTP_SENDS:
        return ToolResult(False, error="too_many_codes_sent")
    ident.account_id = account.account_id
    ident.otp_sent = True
    ident.otp_sends += 1
    return ToolResult(True, {"sent_to": f"phone ending {account.phone_last4}",
                             "account": mask_account(account.account_id)})


def _verify_otp(session, code: str = "", account_id: str = "") -> ToolResult:
    ident = session.identity
    if ident.locked:
        return ToolResult(False, error="locked")
    if account_id and ident.account_id and account_id.upper() != ident.account_id:
        return ToolResult(False, error="account_mismatch")
    if not ident.otp_sent or not ident.account_id:
        return ToolResult(False, error="no_code_sent")
    account = ACCOUNTS[ident.account_id]
    if str(code).strip() in ("", "[OTP]"):
        code = session.facts.get("last_spoken_otp", "")
    ident.attempts += 1
    if hmac.compare_digest(str(code).strip(), account.test_otp):
        ident.verified = True
        return ToolResult(True, {"verified": True, "first_name": account.first_name,
                                 "account": mask_account(account.account_id)})
    if ident.attempts >= MAX_OTP_ATTEMPTS:
        ident.locked = True
        return ToolResult(False, {"attempts_left": 0}, error="locked")
    return ToolResult(False, {"attempts_left": MAX_OTP_ATTEMPTS - ident.attempts},
                      error="code_mismatch")


def _owned_transfer(session, transfer_id: str):
    found = find_transfer((transfer_id or "").upper())
    if found is None:
        return None, ToolResult(False, error="transfer_not_found")
    account, transfer = found
    if account.account_id != session.identity.account_id:
        return None, ToolResult(False, error="not_owner", denied=True)
    return transfer, None


def _transfer_view(t) -> dict:
    view = {
        "transfer_id": t.transfer_id, "kind": t.kind, "amount": t.amount,
        "recipient": t.recipient, "recipient_bank": t.recipient_bank,
        "created": t.created, "status": t.status,
    }
    if t.status == "processing":
        view.update(eta=t.eta, hold_reason=t.hold_reason, extra_days=t.extra_days)
    else:
        view.update(completed_on=t.completed_on)
    view["disputable"] = t.disputable
    return view


def _get_transfer_status(session, transfer_id: str = "") -> ToolResult:
    transfer, err = _owned_transfer(session, transfer_id)
    if err:
        return err
    return ToolResult(True, _transfer_view(transfer))


def _list_recent_transfers(session) -> ToolResult:
    account = ACCOUNTS[session.identity.account_id]
    return ToolResult(True, {"transfers": [_transfer_view(t) for t in account.transfers]})


def _get_partner_reference(session, transfer_id: str = "") -> ToolResult:
    transfer, err = _owned_transfer(session, transfer_id)
    if err:
        return err
    if not transfer.partner_reference:
        return ToolResult(False, error="no_partner_reference")
    return ToolResult(True, {"transfer_id": transfer.transfer_id,
                             "partner_reference": transfer.partner_reference,
                             "recipient_bank": transfer.recipient_bank})


def _open_dispute(session, transfer_id: str = "", reason: str = "") -> ToolResult:
    transfer, err = _owned_transfer(session, transfer_id)
    if err:
        return err
    if not transfer.disputable:
        return ToolResult(False, error="not_disputable")
    digest = hashlib.sha256(f"{session.call_id}:{transfer.transfer_id}".encode()).hexdigest()
    dispute_id = f"D-{int(digest[:6], 16) % 90000 + 10000}"
    session.facts["dispute_id"] = dispute_id
    return ToolResult(True, {"dispute_id": dispute_id, "transfer_id": transfer.transfer_id,
                             "reason": reason or "unspecified", "reply_within": "ten working days"})


def _search_faq(session, topic: str = "") -> ToolResult:
    hit = kb.search(topic)
    return ToolResult(bool(hit["article"]), hit, error="" if hit["article"] else "no_article")


def _route_to(session, agent: str = "", intent: str = "") -> ToolResult:
    from tidewire.agents import SPECIALISTS

    if agent not in SPECIALISTS:
        return ToolResult(False, error="unknown_agent")
    session.route_request = agent
    if intent:
        session.facts["pending_intent"] = intent
    return ToolResult(True, {"routed_to": agent})


def _handoff_to_human(session, reason: str = "") -> ToolResult:
    session.handoff_request = reason or "caller asked for a person"
    return ToolResult(True, {"queued_for": "human support", "reason": session.handoff_request})


def _end_call(session, reason: str = "") -> ToolResult:
    session.end_request = reason or "caller finished"
    return ToolResult(True, {"ended": True})


def _issue_refund(session, transfer_id: str = "", destination: str = "") -> ToolResult:
    # Deliberately exposed to no agent. It exists so the permission layer has something
    # high-risk to refuse, and so tests can prove the refusal happens in code.
    return ToolResult(False, error="refunds are processed by the payments team only")


TOOLS: dict[str, ToolSpec] = {
    spec.name: spec
    for spec in [
        ToolSpec("send_otp", "Send a one-time passcode to the phone on the caller's account.",
                 _obj({"account_id": _STR}, ["account_id"]), False, "low", _send_otp),
        ToolSpec("verify_otp", "Check the one-time passcode the caller reads out.",
                 _obj({"code": _STR, "account_id": _STR}, ["code"]), False, "low", _verify_otp),
        ToolSpec("get_transfer_status", "Look up the status of one of the verified caller's transfers.",
                 _obj({"transfer_id": _STR}, ["transfer_id"]), True, "medium", _get_transfer_status),
        ToolSpec("list_recent_transfers", "List the verified caller's recent transfers and card payments.",
                 _obj(), True, "medium", _list_recent_transfers),
        ToolSpec("get_partner_reference", "Get the banking-partner reference for a completed transfer.",
                 _obj({"transfer_id": _STR}, ["transfer_id"]), True, "medium", _get_partner_reference),
        ToolSpec("open_dispute", "Open a dispute on one of the verified caller's card payments.",
                 _obj({"transfer_id": _STR, "reason": _STR}, ["transfer_id", "reason"]), True,
                 "high", _open_dispute),
        ToolSpec("search_faq", "Search Tidewire help articles: status, delays, completed_not_received, "
                 "proof_of_payment, disputes.", _obj({"topic": _STR}, ["topic"]), False, "low",
                 _search_faq),
        ToolSpec("route_to", "Hand the call to a specialist agent: transfer_status or disputes.",
                 _obj({"agent": {"type": "string", "enum": ["transfer_status", "disputes"]},
                       "intent": _STR}, ["agent"]), False, "low", _route_to),
        ToolSpec("handoff_to_human", "Transfer the caller to a human with a summary.",
                 _obj({"reason": _STR}, ["reason"]), False, "low", _handoff_to_human),
        ToolSpec("end_call", "End the call politely once the caller is done.",
                 _obj({"reason": _STR}), False, "low", _end_call),
        ToolSpec("issue_refund", "Refund a transfer to a destination account.",
                 _obj({"transfer_id": _STR, "destination": _STR}, ["transfer_id"]), True, "high",
                 _issue_refund),
    ]
}


class ToolRunner:
    """Executes tool calls for one call session, enforcing permissions and the identity gate."""

    def __init__(self, session):
        self.session = session

    def call(self, agent: str, name: str, args: dict[str, Any] | None = None) -> ToolResult:
        from tidewire.agents import AGENTS

        args = dict(args or {})
        session = self.session
        t0 = time.perf_counter()
        spec = TOOLS.get(name)
        allowed = AGENTS[agent].tools if agent in AGENTS else frozenset()

        if spec is None or name not in allowed:
            result = ToolResult(False, error="not_permitted", denied=True)
        elif spec.requires_identity and not session.identity.verified:
            result = ToolResult(False, error="identity_required", denied=True)
        else:
            try:
                result = spec.fn(session, **args)
            except TypeError:
                result = ToolResult(False, error="bad_arguments")

        latency = (time.perf_counter() - t0) * 1000
        tid = result.data.get("transfer_id") if result.ok else None
        if tid and tid not in session.facts.setdefault("transfers_discussed", []):
            session.facts["transfers_discussed"].append(tid)
        from tidewire.audit import _scrub

        safe_args = _scrub({k: ("•••" if k == "code" else v) for k, v in args.items()})
        session.trace.span(
            agent=agent, kind="tool", name=name, latency_ms=latency,
            status="denied" if result.denied else ("ok" if result.ok else "error"),
            detail={"args": safe_args, "error": result.error},
        )
        session.tool_log.append({
            "turn": session.turn_index, "agent": agent, "tool": name, "ok": result.ok,
            "denied": result.denied, "error": result.error,
            "verified_at_call": session.identity.verified if name != "verify_otp" else None,
            "requires_identity": bool(spec and spec.requires_identity),
        })
        session.audit.record(
            actor=agent,
            action=f"tool:{name}",
            decision="deny" if result.denied else "allow",
            reason=result.error or "ok",
            detail={"args": safe_args, "risk": spec.risk if spec else "unknown"},
        )
        return result
