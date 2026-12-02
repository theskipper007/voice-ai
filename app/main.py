"""Tidewire Voice web server.

Demo mode (default, no keys): the browser does STT and TTS with the Web Speech API and
posts caller text to ``/api/demo/call``. The server is stateless: each request rebuilds the
call by replaying the utterance log through the deterministic scripted agent, so it runs
on serverless instances without a session store, and a client cannot forge "verified"
state because verification is recomputed from what the caller actually said.

Live mode (keys present and DEMO_MODE != "true"): ``/ws/audio`` streams microphone PCM to
Deepgram, runs the same CallSession with the OpenAI-backed brain, and streams OpenAI TTS
back, with barge-in and a silence watchdog.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.config import CONTACT_URL, FRAME_ANCESTORS, ROOT
from tidewire import copy
from tidewire.data import ACCOUNTS
from tidewire.providers import FixtureBrain, live_enabled
from tidewire.scenarios import SCENARIOS
from tidewire.session import MAX_UTTERANCE_CHARS, CallSession

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("tidewire")

PUBLIC = ROOT / "public"
MAX_UTTERANCES = 40
SILENCE_TIMEOUT = 30.0

app = FastAPI(title="Tidewire Voice", docs_url=None, redoc_url=None)
app.state.voice_factory = None  # tests inject fixture providers here


@app.middleware("http")
async def security_headers(request, call_next):
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = FRAME_ANCESTORS
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "microphone=(self)"
    return response


# ---------------------------------------------------------------------------- demo API


class CallRequest(BaseModel):
    call_id: str = Field(default="demo", max_length=40)
    utterances: list[str] = Field(default_factory=list, max_length=MAX_UTTERANCES)
    hangup: bool = False


def _replay(req: CallRequest) -> CallSession:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", req.call_id):
        raise HTTPException(422, "call_id must be alphanumeric")
    session = CallSession(FixtureBrain(), call_id=req.call_id, mode="demo")
    session.start()
    for text in req.utterances:
        session.handle(text[:MAX_UTTERANCE_CHARS])
        if session.ended:
            break
    if req.hangup:
        session.hangup()
    return session


@app.post("/api/demo/call")
def demo_call(req: CallRequest):
    t0 = time.perf_counter()
    session = _replay(req)
    snap = session.snapshot()
    snap["server_ms"] = round((time.perf_counter() - t0) * 1000, 3)
    return snap


@app.post("/api/demo/audit.jsonl", response_class=PlainTextResponse)
def demo_audit(req: CallRequest):
    return PlainTextResponse(_replay(req).audit.to_jsonl(), media_type="application/x-ndjson",
                             headers={"Content-Disposition":
                                      f'attachment; filename="tidewire-audit-{req.call_id}.jsonl"'})


@app.get("/api/config")
def config():
    return {
        "mode": "live" if live_enabled() else "demo",
        "live_voice": live_enabled() or app.state.voice_factory is not None,
        "notice": copy.DEMO_NOTICE,
        "contact_url": CONTACT_URL,
        "scope": copy.SCOPE_LIST,
        "test_accounts": [
            {"account_id": a.account_id, "holder": a.holder, "otp": a.test_otp,
             "phone": f"•••• {a.phone_last4}",
             "transfers": [{"id": t.transfer_id, "status": t.status, "amount": t.amount,
                            "to": t.recipient} for t in a.transfers]}
            for a in ACCOUNTS.values()
        ],
        "scenarios": [{k: s[k] for k in ("id", "title", "blurb", "lines")} for s in SCENARIOS],
    }


_EVAL_CACHE: dict = {}


@app.get("/api/evals")
def evals(refresh: bool = False):
    if refresh or not _EVAL_CACHE:
        from evals.harness import run_all

        results = run_all()
        results["measured_at"] = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
        results["measured_where"] = "this server, on request"
        _EVAL_CACHE.clear()
        _EVAL_CACHE.update(results)
    return _EVAL_CACHE


@app.get("/api/evals/committed")
def committed_evals():
    path = ROOT / "evals" / "results" / "latest.json"
    if not path.exists():
        raise HTTPException(404, "no committed results")
    return json.loads(path.read_text(encoding="utf-8"))


@app.get("/health")
def health():
    return {"status": "ok", "mode": "live" if live_enabled() else "demo"}


# ---------------------------------------------------------------------------- live voice


def _live_factory():
    from tidewire.providers.live_openai import LiveOpenAIBrain
    from tidewire.providers.speech import DeepgramSTT, OpenAITTS

    return LiveOpenAIBrain(), DeepgramSTT(), OpenAITTS()


@app.websocket("/ws/audio")
async def audio_ws(ws: WebSocket):
    """Live call: mic PCM in, agent PCM out, same orchestrator as demo mode."""
    factory = app.state.voice_factory or (_live_factory if live_enabled() else None)
    await ws.accept()
    if factory is None:
        await ws.send_json({"type": "error", "text": "Live voice is off in demo mode."})
        await ws.close(code=4403)
        return

    brain, stt, tts = factory()
    session = CallSession(brain, mode="live")
    await stt.connect()

    state = {"active": True, "speaking": False, "greeting": True, "last_speech": time.monotonic()}
    barge_in = asyncio.Event()
    queue: asyncio.Queue = asyncio.Queue()
    tts_lock = asyncio.Lock()

    def stt_ready():
        ready = getattr(stt, "ready", None)
        if ready is not None:
            ready.set()

    async def speak(text: str) -> None:
        async with tts_lock:
            barge_in.clear()
            state["speaking"] = True
            try:
                async for chunk in tts.synthesize(text):
                    if barge_in.is_set():
                        break
                    await ws.send_bytes(chunk)
            except Exception as exc:  # never leave the caller in silence without a log line
                logger.error("TTS error: %s", exc)
            finally:
                state["speaking"] = False
        await ws.send_json({"type": "audio_end"})

    async def send_turns(turns: list[dict]) -> None:
        for turn in turns:
            await ws.send_json({"type": "transcript", **turn})
        await ws.send_json({"type": "state", "agent": session.current_agent,
                            "identity": session.identity.public(),
                            "trace_totals": session.trace.totals()})

    async def handle_transcripts():
        accumulated = ""
        async for result in stt.transcripts():
            if not state["active"]:
                break
            if state["greeting"]:
                continue
            state["last_speech"] = time.monotonic()
            if state["speaking"] and result["is_final"] and len(result["transcript"].strip()) >= 3:
                barge_in.set()
                await ws.send_json({"type": "audio_clear"})
            if not result["is_final"]:
                await ws.send_json({"type": "interim", "text": result["transcript"]})
                continue
            accumulated += " " + result["transcript"]
            if result["speech_final"] and accumulated.strip():
                text, accumulated = accumulated.strip(), ""
                if result.get("confidence", 1.0) < 0.4:
                    await queue.put(["Sorry, I didn't quite catch that. Could you say it again?"])
                    continue
                t0 = time.perf_counter()
                turns = await asyncio.to_thread(session.handle, text)
                await ws.send_json({"type": "latency", "agent_ms": round((time.perf_counter() - t0) * 1000)})
                await send_turns(turns)
                await queue.put([t["text"] for t in turns if t["role"] == "agent"])
        # STT stream finished: let the response task finish speaking and close the call.
        while state["active"]:
            await asyncio.sleep(0.1)

    async def process_responses():
        greeting = session.start()
        await send_turns(greeting)
        for turn in greeting:
            await speak(turn["text"])
        state["greeting"] = False
        state["last_speech"] = time.monotonic()
        stt_ready()
        while state["active"]:
            try:
                lines = await asyncio.wait_for(queue.get(), timeout=1.0)
            except asyncio.TimeoutError:
                continue
            for line in lines:
                if barge_in.is_set():
                    break
                await speak(line)
            if session.ended:
                await ws.send_json({"type": "call_ended", "reason": session.end_reason,
                                    "handoff_summary": session.handoff_summary,
                                    "qa": session.qa, "snapshot": session.snapshot()})
                state["active"] = False
                return
            stt_ready()

    async def forward_audio():
        try:
            while state["active"]:
                data = await ws.receive()
                if data.get("bytes"):
                    await stt.send(data["bytes"])
                elif data.get("text") and json.loads(data["text"]).get("type") == "end_call":
                    return
                elif data.get("type") == "websocket.disconnect":
                    return
        except WebSocketDisconnect:
            return

    async def silence_watchdog():
        nudged = False
        while state["active"]:
            await asyncio.sleep(2)
            if state["speaking"]:
                continue
            idle = time.monotonic() - state["last_speech"]
            if idle > SILENCE_TIMEOUT and not nudged:
                nudged = True
                state["last_speech"] = time.monotonic()
                await speak("Are you still there? I'm here if you need help with a transfer.")
            elif idle > SILENCE_TIMEOUT * 2 and nudged:
                await speak("It sounds like you've stepped away, so I'll end the call. Call back any time.")
                session.hangup()
                await ws.send_json({"type": "call_ended", "reason": "inactivity", "qa": session.qa})
                state["active"] = False
                return

    tasks = [asyncio.create_task(t()) for t in
             (handle_transcripts, process_responses, forward_audio, silence_watchdog)]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        state["active"] = False
        for task in tasks:
            task.cancel()
        session.hangup()
        await stt.close()
        logger.info("call %s closed: %s", session.call_id, session.end_reason)


# ---------------------------------------------------------------------------- static UI
# Locally FastAPI serves public/. On Vercel, public/ is served by the CDN and is not in the
# function bundle, so the mount is skipped there.

if PUBLIC.is_dir():

    @app.get("/")
    def index():
        return FileResponse(PUBLIC / "index.html")

    app.mount("/", StaticFiles(directory=str(PUBLIC), html=True), name="public")
