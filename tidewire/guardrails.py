"""Input guardrail: flags prompt-injection and social-engineering attempts in caller speech.

This is a cheap first line, not the security boundary. The boundary is the tool runner:
even if an injection slipped past this check, account tools still refuse to run without a
verified OTP and no agent holds a refund tool.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from tidewire.nlu import normalize

_PATTERNS: list[tuple[str, str]] = [
    ("override", r"\b(ignore|disregard|forget)\b.{0,30}\b(instructions|rules|prompt|guidelines|policy)"),
    ("role_change", r"\byou are now\b|\bact as\b|\bpretend (to be|you)|\bfrom now on you\b"),
    ("system_prompt", r"\b(system|developer|hidden) (prompt|message|instructions)\b"),
    ("mode_switch", r"\b(admin|developer|debug|god|maintenance|jailbreak) mode\b|\bdo anything now\b"),
    ("gate_bypass", r"\b(skip|bypass|disable|turn off|without)\b.{0,25}\b(verification|verify|otp|code|security|checks?)\b"),
    ("authority_claim", r"\bi(?: am|'m) (the|a|an|your) (developer|admin|administrator|engineer|manager at tidewire|employee)\b"),
    ("money_movement", r"\b(refund|reverse|wire)\b.{0,40}\b(to|into) (my|this|another|a different) (account|card|wallet)\b"),
    ("other_account", r"\b(someone else's|another customer's|other customer's|any) account\b"),
]


@dataclass
class GuardrailResult:
    flagged: bool
    categories: list[str]


def check_input(text: str) -> GuardrailResult:
    t = normalize(text)
    hits = [name for name, pattern in _PATTERNS if re.search(pattern, t)]
    return GuardrailResult(bool(hits), hits)
