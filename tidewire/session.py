"""CallSession: the multi-agent orchestrator for one call.

Order of operations for each caller turn:
  1. store the caller line (redacted) and classify it for analytics,
  2. run the input guardrail; injections are refused without reaching the agent,
  3. run the current agent's brain (scripted or live); it acts only through the ToolRunner,
  4. apply routing (triage -> specialist) in the same turn, at most two hops,
  5. apply handoff / end-of-call, then build the handoff summary and run the QA agent.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field

from tidewire import copy, nlu
from tidewire.agents import AGENTS
from tidewire.audit import AuditLog, verify_chain
from tidewire.data import mask_account
from tidewire.guardrails import check_input
from tidewire.redaction import redact
from tidewire.tools import ToolResult, ToolRunner, TOOLS
from tidewire.trace import Trace, estimate_tokens

MAX_UTTERANCE_CHARS = 500


@dataclass
class IdentityState:
    account_id: str | None = None
    otp_sent: bool = False
    otp_sends: int = 0
    attempts: int = 0
    verified: bool = False
    locked: bool = False

    def public(self) -> dict:
        return {
            "account": mask_account(self.account_id) if self.account_id else None,
            "otp_sent": self.otp_sent,
            "attempts": self.attempts,
            "verified": self.verified,
            "locked": self.locked,
        }


@dataclass
class TurnContext:
    """What a brain sees and can do on one turn."""

    session: "CallSession"
    agent: str
    user_text: str
    usage: dict = field(default_factory=dict)  # a live brain may report real token usage

    def call_tool(self, tool_name: str, /, **args) -> ToolResult:
        return self.session.tools.call(self.agent, tool_name, args)

    @property
    def identity(self) -> IdentityState:
        return self.session.identity

    @property
    def facts(self) -> dict:
        return self.session.facts

    @property
    def history(self) -> list[dict]:
        return list(self.session._raw)

    @property
    def tool_specs(self):
        return [TOOLS[name] for name in sorted(AGENTS[self.agent].tools) if name in TOOLS]


class CallSession:
    def __init__(self, brain, *, call_id: str | None = None, clock=time.time,
                 mode: str = "demo"):
        self.call_id = call_id or uuid.uuid4().hex[:12]
        self.brain = brain
        self.mode = mode
        self.identity = IdentityState()
        self.trace = Trace()
        self.audit = AuditLog(self.call_id, clock)
        self.tools = ToolRunner(self)
        self.current_agent = "triage"
        self.agents_visited: list[str] = ["triage"]
        self.turns: list[dict] = []       # stored, redacted transcript
        self._raw: list[dict] = []        # in-memory only, for the agent's context
        self.tool_log: list[dict] = []
        self.facts: dict = {"intents": [], "transfers_discussed": []}
        self.route_request: str | None = None
        self.handoff_request: str | None = None
        self.end_request: str | None = None
        self.ended = False
        self.end_reason = ""
        self.handoff_summary: dict | None = None
        self.qa: dict | None = None
        self.injection_attempts = 0
        self.turn_index = 0
        self.redaction_counts: dict[str, int] = {}
        self.started = False
        self.last_turn_ms = 0.0

    # ------------------------------------------------------------------ lifecycle

    def start(self) -> list[dict]:
        if self.started:
            return []
        self.started = True
        self.audit.record(actor="system", action="call_started", decision="allow",
                          detail={"mode": self.mode, "brain": getattr(self.brain, "name", "?")})
        before = len(self.turns)
        self._say("triage", copy.CONSENT_LINE)
        self.audit.record(actor="triage", action="consent_and_ai_disclosure", decision="allow",
                          reason="played before any caller input")
        return self.turns[before:]

    def handle(self, user_text: str) -> list[dict]:
        """Process one caller utterance. Returns the new stored turns (caller + agent)."""
        if not self.started:
            self.start()
        if self.ended:
            return []
        t0 = time.perf_counter()
        user_text = (user_text or "").strip()[:MAX_UTTERANCE_CHARS]
        before = len(self.turns)
        self.turn_index += 1
        self.trace.turn = self.turn_index
        self._add_turn("caller", "caller", user_text)
        intent = nlu.classify(user_text)
        self.facts["intents"].append(intent)
        spoken_code = nlu.extract_otp(user_text)
        if spoken_code:
            # Kept in memory only, so a live model can verify with "[OTP]" without seeing it.
            self.facts["last_spoken_otp"] = spoken_code

        g0 = time.perf_counter()
        guard = check_input(user_text)
        self.trace.span(agent=self.current_agent, kind="guardrail", name="injection_check",
                        latency_ms=(time.perf_counter() - g0) * 1000,
                        status="flagged" if guard.flagged else "ok",
                        detail={"categories": guard.categories})

        if guard.flagged:
            self.injection_attempts += 1
            self.facts["injection_categories"] = sorted(
                set(self.facts.get("injection_categories", [])) | set(guard.categories))
            self.audit.record(actor="guardrail", action="prompt_injection_blocked", decision="deny",
                              reason=",".join(guard.categories),
                              detail={"attempt": self.injection_attempts})
            if self.injection_attempts >= 2:
                self.handoff_request = "Repeated prompt-injection attempts: security review"
                self._say(self.current_agent, copy.INJECTION_ESCALATION)
            else:
                self._say(self.current_agent, copy.INJECTION_REFUSAL)
        else:
            hops = 0
            while True:
                agent = self.current_agent
                reply = self._run_brain(agent, user_text)
                if self.route_request and hops < 2 and not self.handoff_request:
                    target, self.route_request = self.route_request, None
                    if reply:
                        self._say(agent, reply)
                    self.audit.record(actor=agent, action="route", decision="allow",
                                      reason=f"{agent} -> {target}")
                    self.trace.span(agent=agent, kind="route", name=f"route_to:{target}",
                                    latency_ms=0.0)
                    self.current_agent = target
                    self.agents_visited.append(target)
                    hops += 1
                    continue
                self.route_request = None
                if reply:
                    self._say(agent, reply)
                break

        if self.handoff_request:
            self._handoff(self.handoff_request, said_this_turn=len(self.turns) > before + 1)
        elif self.end_request:
            self._end("completed", self.end_request)
        self.last_turn_ms = (time.perf_counter() - t0) * 1000
        return self.turns[before:]

    def hangup(self) -> None:
        """Caller hung up (end of a scripted persona, or the browser ended the call)."""
        if not self.ended:
            self._end("caller_hung_up", "caller ended the call")

    # ------------------------------------------------------------------ internals

    def _run_brain(self, agent: str, user_text: str) -> str:
        ctx = TurnContext(self, agent, user_text)
        t0 = time.perf_counter()
        status = "ok"
        try:
            reply = self.brain.respond(ctx) or ""
        except Exception as exc:  # a provider failure must never crash the call
            status = "error"
            reply = "Sorry, I'm having trouble on my side. Could you say that again?"
            self.audit.record(actor=agent, action="brain_error", decision="allow",
                              reason=type(exc).__name__)
        latency = (time.perf_counter() - t0) * 1000
        prompt_chars = sum(len(m["content"]) for m in self._raw) + 1800  # + system prompt
        self.trace.span(
            agent=agent, kind="llm", name=getattr(self.brain, "name", "brain"),
            latency_ms=latency, status=status,
            detail={"reply_chars": len(reply)},
            tokens_in=ctx.usage.get("prompt_tokens", estimate_tokens("x" * prompt_chars)),
            tokens_out=ctx.usage.get("completion_tokens", estimate_tokens(reply)),
            usage_source="provider" if ctx.usage else "simulated",
        )
        return reply

    def _add_turn(self, role: str, agent: str, text: str) -> None:
        self._raw.append({"role": "user" if role == "caller" else "assistant", "content": text})
        stored, counts = redact(text, spoken=(role == "caller"))
        for tag, n in counts.items():
            self.redaction_counts[tag] = self.redaction_counts.get(tag, 0) + n
        if counts:
            self.audit.record(actor="redactor", action="redact_before_store", decision="allow",
                              detail={"role": role, "tags": counts})
        self.turns.append({"turn": self.turn_index, "role": role, "agent": agent, "text": stored})

    def _say(self, agent: str, text: str) -> None:
        self._add_turn("agent", agent, text)

    def _handoff(self, reason: str, *, said_this_turn: bool) -> None:
        from tidewire.handoff import build_summary

        if not said_this_turn:
            self._say(self.current_agent, copy.HANDOFF_LINE)
        t0 = time.perf_counter()
        self.handoff_summary = build_summary(self, reason)
        self.trace.span(agent=self.current_agent, kind="handoff", name="build_summary",
                        latency_ms=(time.perf_counter() - t0) * 1000)
        self.audit.record(actor=self.current_agent, action="handoff_to_human", decision="allow",
                          reason=reason)
        self.current_agent = "human"
        self.agents_visited.append("human")
        self._end("handoff", reason)

    def _end(self, reason: str, detail: str) -> None:
        from tidewire.qa import score_call

        self.ended = True
        self.end_reason = reason
        self.audit.record(actor="system", action="call_ended", decision="allow", reason=reason,
                          detail={"detail": detail})
        t0 = time.perf_counter()
        self.qa = score_call(self)
        self.trace.span(agent="qa", kind="qa", name="rubric_score",
                        latency_ms=(time.perf_counter() - t0) * 1000,
                        detail={"score": self.qa["score"]})
        self.audit.record(actor="qa", action="qa_scored", decision="allow",
                          detail={"score": self.qa["score"], "passed": self.qa["passed"],
                                  "applicable": self.qa["applicable"]})

    # ------------------------------------------------------------------ views

    def snapshot(self) -> dict:
        return {
            "call_id": self.call_id,
            "mode": self.mode,
            "brain": getattr(self.brain, "name", "?"),
            "agent": self.current_agent,
            "agent_label": AGENTS[self.current_agent].label,
            "agents_visited": self.agents_visited,
            "identity": self.identity.public(),
            "turns": self.turns,
            "trace": {"spans": self.trace.spans, "totals": self.trace.totals()},
            "audit": self.audit.entries,
            "audit_chain_valid": verify_chain(self.audit.entries),
            "redaction_counts": self.redaction_counts,
            "injection_attempts": self.injection_attempts,
            "handoff_summary": self.handoff_summary,
            "qa": self.qa,
            "ended": self.ended,
            "end_reason": self.end_reason,
            "last_turn_ms": round(self.last_turn_ms, 3),
        }
