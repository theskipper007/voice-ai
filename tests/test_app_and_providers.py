"""HTTP API, live-voice WebSocket loop (with fixture speech), provider selection, NLU."""

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.main import app
from tidewire import nlu
from tidewire.providers import FixtureBrain, get_brain, live_enabled
from tidewire.providers.live_openai import LiveOpenAIBrain
from tidewire.providers.speech import FixtureSTT, FixtureTTS
from tidewire.session import CallSession

client = TestClient(app)
LINES = ["My transfer is delayed", "TW-100234", "246810", "no thanks, bye"]


def test_security_headers_allow_only_arun_site_to_frame():
    r = client.get("/")
    assert r.status_code == 200 and "Tidewire Voice" in r.text
    csp = r.headers["content-security-policy"]
    assert "frame-ancestors 'self' https://www.arun-mv.com https://arun-mv.com" in csp
    assert "x-frame-options" not in {k.lower() for k in r.headers}
    assert client.get("/app.js").status_code == 200


def test_demo_call_is_stateless_replay():
    first = client.post("/api/demo/call", json={"call_id": "x1", "utterances": LINES[:2]}).json()
    assert first["agent"] == "transfer_status" and not first["identity"]["verified"]
    full = client.post("/api/demo/call", json={"call_id": "x1", "utterances": LINES}).json()
    assert full["identity"]["verified"] and full["ended"] and full["qa"]["score"] == 1.0
    assert full["audit_chain_valid"]
    stored = json.dumps(full)
    assert "246810" not in stored and "100234" not in stored


def test_client_cannot_forge_verification():
    # Extra fields are ignored; verification is recomputed from what was said.
    r = client.post("/api/demo/call", json={
        "call_id": "x2", "utterances": ["where is my money? TR-5501"],
        "identity": {"verified": True}, "verified": True,
    }).json()
    assert not r["identity"]["verified"]
    assert "processing" not in json.dumps(r["turns"])


def test_demo_call_validation():
    assert client.post("/api/demo/call", json={"call_id": "../etc", "utterances": []}).status_code == 422
    too_many = {"call_id": "x3", "utterances": ["hi"] * 41}
    assert client.post("/api/demo/call", json=too_many).status_code == 422


def test_audit_export_and_config_and_evals():
    r = client.post("/api/demo/audit.jsonl", json={"call_id": "x4", "utterances": LINES})
    rows = [json.loads(line) for line in r.text.strip().splitlines()]
    assert rows[0]["action"] == "call_started" and rows[-1]["action"] == "qa_scored"
    cfg = client.get("/api/config").json()
    assert cfg["mode"] == "demo" and len(cfg["scenarios"]) >= 4
    assert "Demo mode: synthetic test data and recorded model responses" in cfg["notice"]
    ev = client.get("/api/evals").json()
    assert ev["summary"]["personas_passed"] == ev["summary"]["personas_total"]


def test_live_ws_refused_in_demo_mode():
    with client.websocket_connect("/ws/audio") as ws:
        msg = ws.receive_json()
        assert msg["type"] == "error"


def test_voice_loop_end_to_end_with_fixture_speech():
    """The real /ws/audio task graph, driven by scripted STT and silent TTS."""
    app.state.voice_factory = lambda: (FixtureBrain(), FixtureSTT(LINES), FixtureTTS())
    try:
        with client.websocket_connect("/ws/audio") as ws:
            events = []
            while True:
                msg = ws.receive_json()
                events.append(msg)
                if msg["type"] == "call_ended":
                    break
        transcripts = [e for e in events if e["type"] == "transcript"]
        assert "AI assistant" in transcripts[0]["text"]
        assert events[-1]["reason"] == "completed"
        assert events[-1]["qa"]["score"] == 1.0
        assert any(e["type"] == "state" and e["identity"]["verified"] for e in events)
    finally:
        app.state.voice_factory = None


def test_provider_selection():
    assert not live_enabled({})
    assert not live_enabled({"OPENAI_API_KEY": "k", "DEEPGRAM_API_KEY": "k", "DEMO_MODE": "true"})
    assert not live_enabled({"OPENAI_API_KEY": "k"})
    assert live_enabled({"OPENAI_API_KEY": "k", "DEEPGRAM_API_KEY": "k", "DEMO_MODE": "false"})
    assert isinstance(get_brain({}), FixtureBrain)


# ------------------------------------------------------------------ live brain, offline


def _msg(content=None, tool_calls=None):
    calls = [SimpleNamespace(id=f"c{i}", function=SimpleNamespace(name=n, arguments=json.dumps(a)))
             for i, (n, a) in enumerate(tool_calls or [])]
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
        content=content, tool_calls=calls or None))],
        usage=SimpleNamespace(prompt_tokens=100, completion_tokens=20))


class FakeOpenAI:
    """Replays a script of model responses and records what the model was shown."""

    def __init__(self, script):
        self.script = list(script)
        self.requests = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.requests.append(kw)
        return self.script.pop(0)


def test_live_brain_tool_loop_goes_through_the_gate():
    fake = FakeOpenAI([
        _msg(tool_calls=[("route_to", {"agent": "transfer_status", "intent": "delayed"})]),
        # specialist tries to read data before verifying: runtime refuses
        _msg(tool_calls=[("get_transfer_status", {"transfer_id": "TR-5501"}),
                         ("issue_refund", {"transfer_id": "TR-5501"})]),
        _msg("I need to verify you first. What's your account number?"),
    ])
    s = CallSession(LiveOpenAIBrain(client=fake, model="test"), call_id="live")
    s.start()
    s.handle("where's my money")
    errors = [e["error"] for e in s.tool_log]
    assert errors == ["", "identity_required", "not_permitted"]
    # The specialist was only shown its own tools.
    shown = {t["function"]["name"] for t in fake.requests[1]["tools"]}
    assert "issue_refund" not in shown and "open_dispute" not in shown
    llm = [sp for sp in s.trace.spans if sp["kind"] == "llm"]
    assert llm[-1]["usage_source"] == "provider"


def test_live_brain_never_sees_the_otp():
    fake = FakeOpenAI([_msg(tool_calls=[("verify_otp", {"code": "[OTP]"})]), _msg("Verified.")])
    s = CallSession(LiveOpenAIBrain(client=fake, model="test"), call_id="otp")
    s.start()
    s.current_agent = "transfer_status"
    s.tools.call("transfer_status", "send_otp", {"account_id": "TW-100234"})
    s.handle("it's two four six eight one zero")
    assert s.identity.verified
    assert "246810" not in json.dumps(fake.requests)


# ------------------------------------------------------------------ NLU


@pytest.mark.parametrize("text,intent", [
    ("Where is my money?", "delayed"),
    ("It says completed but she hasn't received it", "not_received"),
    ("I want to dispute a charge", "dispute"),
    ("Can I talk to a real person", "human"),
    ("What's the weather in Lisbon?", "out_of_scope"),
    ("No thanks", "deny"),
    ("yes please", "affirm"),
    ("TW 100234", "identity"),
])
def test_classify(text, intent):
    assert nlu.classify(text) == intent


def test_spoken_number_extraction():
    assert nlu.extract_account("T W one zero zero two three four") == "TW-100234"
    assert nlu.extract_otp("two four six eight one zero") == "246810"
    assert nlu.extract_otp("TW-100234") is None
    assert nlu.extract_transfer("transfer t r five five zero one") == "TR-5501"
