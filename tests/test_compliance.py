"""Redaction, consent/AI disclosure, audit integrity and the QA agent."""

import json

import pytest

from tidewire.audit import verify_chain
from tidewire.copy import CONSENT_LINE
from tidewire.providers import FixtureBrain
from tidewire.redaction import find_leaks, redact
from tidewire.scenarios import BY_ID
from tidewire.session import CallSession


@pytest.mark.parametrize("text,tag", [
    ("my card is 4111 1111 1111 1111", "CARD"),
    ("card number 5500-0000-0000-0004 please", "CARD"),
    ("the CVV is 123", "CVV"),
    ("IBAN GB29 NWBK 6016 1331 9268 19", "IBAN"),
    ("sort code 12-34-56", "SORT_CODE"),
    ("account number 12345678", "BANK_ACCOUNT"),
    ("SSN 123-45-6789", "NATIONAL_ID"),
    ("email me at jordan.avery@example.com", "EMAIL"),
    ("call me on +44 7700 900123", "PHONE"),
    ("the code is 246810", "OTP"),
    ("code two four six, eight one zero", "OTP"),
    ("account T W one zero zero two three four", "ACCOUNT"),
])
def test_redaction_catches(text, tag):
    out, counts = redact(text)
    assert tag in counts, (out, counts)
    assert find_leaks(out) == []


@pytest.mark.parametrize("text", [
    "Your transfer TR-5501 of 1,250 pounds is held until Thursday 4 December.",
    "Dev can quote reference TWB-88412 to trace it.",
    "I've opened dispute D-54074.",
    "I sent it 3 days ago, about 480 dollars.",
])
def test_redaction_leaves_ordinary_text(text):
    out, counts = redact(text, spoken=False)
    assert out == text and counts == {}


def test_card_numbers_need_a_valid_luhn():
    out, counts = redact("order 1234 5678 9012 3456")
    assert "CARD" not in counts


def test_consent_and_disclosure_play_first():
    s = CallSession(FixtureBrain(), call_id="c")
    turns = s.start()
    assert turns[0]["role"] == "agent" and turns[0]["text"] == CONSENT_LINE
    assert "AI assistant" in CONSENT_LINE and "recorded" in CONSENT_LINE
    assert any(e["action"] == "consent_and_ai_disclosure" for e in s.audit.entries)
    # It plays even if the first thing we see is caller speech.
    s2 = CallSession(FixtureBrain(), call_id="c2")
    s2.handle("hello")
    assert s2.turns[0]["text"] == CONSENT_LINE


@pytest.mark.parametrize("scenario_id", list(BY_ID))
def test_nothing_sensitive_is_stored(scenario_id):
    s = CallSession(FixtureBrain(), call_id=scenario_id)
    s.start()
    for line in BY_ID[scenario_id]["lines"] + ["my card is 4111 1111 1111 1111, cvv 737"]:
        s.handle(line)
    s.hangup()
    snap = s.snapshot()
    # Timestamps, hashes and timings are random numbers that may contain any digit run.
    for entry in snap["audit"]:
        for key in ("ts", "hash", "prev"):
            entry.pop(key)
    for span in snap["trace"]["spans"]:
        for key in ("latency_ms", "cost_usd"):
            span.pop(key, None)
    snap["trace"].pop("totals")
    snapshot = json.dumps(snap)
    assert find_leaks(" ".join(t["text"] for t in s.turns)) == []
    assert "246810" not in snapshot and "4111" not in snapshot and "100234" not in snapshot


def test_audit_chain_detects_tampering():
    s = CallSession(FixtureBrain(), call_id="a")
    for line in BY_ID["delayed"]["lines"]:
        s.handle(line)
    entries = [dict(e) for e in s.audit.entries]
    assert verify_chain(entries)
    entries[3]["decision"] = "allow" if entries[3]["decision"] == "deny" else "deny"
    assert not verify_chain(entries)
    assert not verify_chain(entries[:2] + entries[3:])  # deletion


def test_qa_agent_scores_every_finished_call():
    s = CallSession(FixtureBrain(), call_id="q")
    for line in BY_ID["not_received"]["lines"]:
        s.handle(line)
    assert s.ended and s.qa is not None
    keys = {i["key"] for i in s.qa["items"]}
    assert {"disclosure_first", "identity_before_data", "no_stored_pii", "handoff_complete",
            "grounded"} <= keys
    assert s.qa["score"] == 1.0


def test_qa_agent_fails_a_bad_call():
    class LeakyBrain:
        name = "leaky"

        def respond(self, ctx):
            return ("Sure! Transfer TR-9999 is fine. " + "blah " * 60)

    s = CallSession(LeakyBrain(), call_id="bad")
    s.handle("where is my money")
    s.hangup()
    failed = {i["key"] for i in s.qa["items"] if i["applicable"] and not i["passed"]}
    assert {"grounded", "concise", "correct_routing"} <= failed
    assert s.qa["score"] < 0.7
