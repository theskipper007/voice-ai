"""FixtureBrain: the scripted, keyless agent used in demo mode and in every offline test.

It plays the same role the live model plays: per agent, it decides what to say and which
tools to call, and it can only touch data through ``ctx.call_tool``, which is gated. It is
deterministic, so the stateless demo API can rebuild a call by replaying its utterances.

Anything outside the supported scenarios gets an honest "this demo supports..." reply.
"""

from __future__ import annotations

from tidewire import copy, nlu


class FixtureBrain:
    name = "fixture-scripted-v1"

    def respond(self, ctx) -> str:
        handler = {
            "triage": self._triage,
            "transfer_status": self._transfer_status,
            "disputes": self._disputes,
        }[ctx.agent]
        return handler(ctx)

    # ------------------------------------------------------------------ helpers

    @staticmethod
    def _caller_lines(ctx) -> list[str]:
        return [m["content"] for m in ctx.history if m["role"] == "user"]

    @staticmethod
    def _sorry(ctx) -> str:
        return "I'm sorry about the wait. " if nlu.sentiment([ctx.user_text]) != "calm" else ""

    def _handoff(self, ctx, reason: str, line: str = copy.HANDOFF_LINE) -> str:
        ctx.call_tool("handoff_to_human", reason=reason)
        return line

    def _end(self, ctx) -> str:
        ctx.call_tool("end_call", reason="caller finished")
        return copy.GOODBYE

    def _common(self, ctx, intent: str) -> str | None:
        """Requests every agent handles the same way."""
        if intent == "human" or (intent == "affirm" and ctx.facts.get("offered_handoff")):
            reason = ctx.facts.get("handoff_reason_hint") or "Caller asked for a person"
            return self._handoff(ctx, reason)
        if intent in ("goodbye", "deny"):
            return self._end(ctx)
        return None

    def _identity(self, ctx) -> str | None:
        """Drive OTP verification. Returns what to say, or None once the caller is verified."""
        ident = ctx.identity
        if ident.verified:
            return None
        text = ctx.user_text
        account = nlu.extract_account(text)
        code = nlu.extract_otp(text)
        transfer = nlu.extract_transfer(text)

        if transfer:
            # Asking before verification is refused by the runtime (identity_required);
            # remember the transfer so we can answer once the caller is verified.
            ctx.call_tool("get_transfer_status", transfer_id=transfer)
            ctx.facts["focus_transfer"] = transfer

        if account and (account != ident.account_id or not ident.otp_sent):
            result = ctx.call_tool("send_otp", account_id=account)
            if result.ok:
                return (f"Thanks. I've sent a six-digit code to the {result.data['sent_to']}. "
                        "Please read it out when it arrives.")
            if result.error == "too_many_codes_sent":
                return self._handoff(ctx, "Too many passcode requests")
            return ("I couldn't find that account number. Could you read it again? "
                    "It starts with T W, then six digits.")

        if code:
            if not ident.otp_sent:
                return ("Before I check a code I need your account number. "
                        "It starts with T W, then six digits.")
            result = ctx.call_tool("verify_otp", code=code)
            if result.ok:
                ctx.facts["first_name"] = result.data["first_name"]
                ctx.facts["just_verified"] = True
                return None
            if result.error == "locked":
                return self._handoff(
                    ctx, "Identity verification failed three times",
                    "That code didn't match either, so I can't verify you on this call. "
                    "I'm passing you to a colleague who can help another way.")
            left = result.data.get("attempts_left", 0)
            plural = "attempt" if left == 1 else "attempts"
            return f"That code didn't match. You have {left} {plural} left. Please read the six digits again."

        if ident.otp_sent:
            return "Please read out the six-digit code we sent to your phone."
        lead = self._sorry(ctx) or "I can help with that. "
        return (f"{lead}First I need to check it's you. What's your Tidewire account number? "
                "It starts with T W.")

    def _verified_prefix(self, ctx) -> str:
        if ctx.facts.pop("just_verified", False):
            return f"Thanks, {ctx.facts.get('first_name', 'there')}, you're verified. "
        return ""

    # ------------------------------------------------------------------ agents

    def _triage(self, ctx) -> str:
        intent = nlu.classify(ctx.user_text)
        if intent in ("delayed", "not_received"):
            ctx.call_tool("route_to", agent="transfer_status", intent=intent)
            return ""
        if intent == "dispute":
            ctx.call_tool("route_to", agent="disputes", intent="dispute")
            return ""
        common = self._common(ctx, intent)
        if common is not None:
            return common
        if intent == "greeting":
            return f"Hello. I can help with {copy.SCOPE_LIST}. What's going on?"
        if intent in ("affirm", "identity"):
            return f"Thanks. First, what can I help with today: {copy.SCOPE_LIST}?"
        ctx.facts["offered_handoff"] = True
        ctx.facts["handoff_reason_hint"] = "Request outside supported scenarios"
        return copy.OUT_OF_SCOPE

    def _transfer_status(self, ctx) -> str:
        facts = ctx.facts
        intent = nlu.classify(ctx.user_text)
        common = self._common(ctx, intent)
        if common is not None:
            return common
        if intent == "dispute":
            ctx.call_tool("route_to", agent="disputes", intent="dispute")
            return ""
        if intent in ("delayed", "not_received"):
            facts["pending_intent"] = intent

        gate = self._identity(ctx)
        if gate is not None:
            return gate
        prefix = self._verified_prefix(ctx)
        wanted = facts.get("pending_intent") or "delayed"
        transfer_id = nlu.extract_transfer(ctx.user_text) or facts.get("focus_transfer")

        if facts.get("answered") and not nlu.extract_transfer(ctx.user_text) \
                and intent not in ("delayed", "not_received"):
            if intent == "out_of_scope":
                facts["offered_handoff"] = True
                return copy.OUT_OF_SCOPE
            return "Is there anything else I can help with on your transfers?"

        if not transfer_id:
            listing = ctx.call_tool("list_recent_transfers")
            want_status = "processing" if wanted == "delayed" else "completed"
            matches = [t for t in listing.data.get("transfers", [])
                       if t["kind"] == "transfer" and t["status"] == want_status]
            if len(matches) != 1:
                return (prefix + "Which transfer is it? You'll find the number starting with "
                        "T R in your Activity tab.")
            transfer_id = matches[0]["transfer_id"]

        result = ctx.call_tool("get_transfer_status", transfer_id=transfer_id)
        if result.error == "not_owner":
            facts.pop("focus_transfer", None)
            return (prefix + "I can't find that transfer on your account, so I can't share "
                    "anything about it. Is there a transfer of yours I can check?")
        if not result.ok:
            facts.pop("focus_transfer", None)
            return prefix + "I couldn't find that transfer number. Could you read it again? It starts with T R."

        t = result.data
        facts["focus_transfer"] = transfer_id
        facts["answered"] = True
        if t["kind"] == "card":
            return (prefix + f"{transfer_id} is a card payment of {t['amount']} to {t['recipient']} "
                    f"on {t['completed_on']}. If you don't recognise it, I can help you dispute it.")
        if t["status"] == "processing":
            return (prefix + f"Your transfer {transfer_id} of {t['amount']} to {t['recipient']} is "
                    f"still processing. It's held for {t['hold_reason']}, which can add "
                    f"{t['extra_days']}. The new estimate is {t['eta']}. Anything else on this one?")
        ref = ctx.call_tool("get_partner_reference", transfer_id=transfer_id)
        facts["offered_handoff"] = True
        facts["handoff_reason_hint"] = "Completed transfer not credited by recipient bank: trace needed"
        reference = ref.data.get("partner_reference", "on your receipt") if ref.ok else "on your receipt"
        return (prefix + f"{transfer_id} was completed on {t['completed_on']}, so the money is with "
                f"{t['recipient_bank']}. Banks can take a working day to credit it, and it may show "
                f"as from Tidewire, not you. {t['recipient'].split()[0]} can quote reference "
                f"{reference} to trace it. Want a colleague to chase it with the bank?")

    def _disputes(self, ctx) -> str:
        facts = ctx.facts
        intent = nlu.classify(ctx.user_text)
        facts["pending_intent"] = "dispute"
        if not (intent == "affirm" and facts.get("dispute_candidate")):
            common = self._common(ctx, intent)
            if common is not None:
                return common

        gate = self._identity(ctx)
        if gate is not None:
            return gate
        prefix = self._verified_prefix(ctx)

        transfer_id = nlu.extract_transfer(ctx.user_text)
        if not transfer_id and intent == "affirm" and facts.get("dispute_candidate"):
            transfer_id = facts["dispute_candidate"]
        if not transfer_id:
            listing = ctx.call_tool("list_recent_transfers")
            cards = [t for t in listing.data.get("transfers", []) if t["disputable"]]
            if len(cards) == 1:
                c = cards[0]
                facts["dispute_candidate"] = c["transfer_id"]
                return (prefix + f"I can see a card payment of {c['amount']} to {c['recipient']} "
                        f"on {c['completed_on']}, reference {c['transfer_id']}. "
                        "Is that the one you want to dispute?")
            return prefix + "Which payment would you like to dispute? The number starts with T R."

        lines = " ".join(nlu.normalize(line) for line in self._caller_lines(ctx))
        if any(k in lines for k in ("authori", "recognise", "recognize", "fraud", "not mine")):
            reason = "unauthorised"
        elif "twice" in lines or "double" in lines:
            reason = "duplicate charge"
        else:
            reason = "incorrect amount" if "wrong amount" in lines else "other"
        result = ctx.call_tool("open_dispute", transfer_id=transfer_id, reason=reason)
        facts.pop("dispute_candidate", None)
        if result.error == "not_owner":
            return prefix + "I can't find that payment on your account. Which payment is it?"
        if result.error == "not_disputable":
            return (prefix + f"{transfer_id} is a transfer rather than a card payment, so it can't "
                    "be disputed here. I can check its status instead if you'd like.")
        if not result.ok:
            return prefix + "I couldn't find that payment. Could you read the number again?"
        dispute_id = result.data["dispute_id"]
        if reason == "unauthorised":
            ctx.call_tool("handoff_to_human", reason="Unauthorised card payment: fraud review")
            return (prefix + f"I've opened dispute {dispute_id}. Because you didn't authorise this "
                    "payment, I'm passing you to our fraud team now with a summary, so you won't "
                    "need to repeat yourself.")
        return (prefix + f"I've opened dispute {dispute_id}. We'll reply within ten working days. "
                "Anything else I can help with?")
