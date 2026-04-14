"""
FastAPI application — entry point for the voice agent.

Serves two things:
1. A browser UI (static HTML) where the user clicks "Start Call" to
   talk to the agent through their microphone.
2. A WebSocket endpoint that bridges the browser's audio to the AI
   pipeline (Deepgram STT → OpenAI LLM → OpenAI TTS).

Key behaviours:
  - Streaming sentence-level TTS: LLM output is split into sentences
    and each is sent to TTS immediately.
  - Barge-in: if the caller speaks while the agent is talking, playback
    stops instantly and the agent listens. This works because TTS runs
    in a separate async task from the transcript listener.
  - Silence timeout: if no speech is detected for 30s, the agent
    nudges the caller.
  - Per-stage latency logging: every STT→LLM→TTS cycle is timed.
"""

import json
import asyncio
import logging
import time

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app import stt, llm, tts
from app.knowledge_base import FAQ_TITLES

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

app = FastAPI(title="Wise Voice Agent")

app.mount("/static", StaticFiles(directory="static"), name="static")

# How long to wait (seconds) before nudging a silent caller.
SILENCE_TIMEOUT = 30.0


@app.get("/")
async def index():
    return FileResponse("static/index.html")


@app.websocket("/ws/audio")
async def audio_ws(ws: WebSocket):
    """
    Bidirectional audio WebSocket with barge-in and silence detection.

    The key architectural decision: TTS playback runs in a SEPARATE
    async task from the Deepgram transcript listener. This means:

      - handle_transcripts() NEVER blocks on TTS — it's always
        listening for new Deepgram events
      - When the caller speaks during TTS, handle_transcripts()
        sees the interim transcript immediately, sets barge_in_event,
        and the TTS task stops within one chunk (~170ms)

    Previous bug: speak() was called inline inside handle_transcripts(),
    blocking the async for loop from receiving new transcripts. Barge-in
    detection was dead code.
    """
    await ws.accept()
    logger.info("Browser WebSocket connected")

    conversation: list[dict] = []
    dg_ws = await stt.connect()

    # Shared state
    call_active = True
    agent_speaking = False
    greeting_playing = True  # Suppress barge-in during greeting
    barge_in_event = asyncio.Event()
    last_speech_time = time.monotonic()

    # Active TTS task — tracked so we can cancel it on barge-in
    active_tts_task: asyncio.Task | None = None

    # Lock to prevent overlapping TTS (e.g., silence nudge + response)
    tts_lock = asyncio.Lock()

    # ── Helper: stream TTS (runs as a separate task) ─────────────
    async def _speak_impl(text: str):
        """Stream TTS audio to browser, interruptible by barge-in."""
        nonlocal agent_speaking
        barge_in_event.clear()
        agent_speaking = True
        try:
            async for chunk in tts.synthesize(text):
                if barge_in_event.is_set():
                    logger.info("TTS interrupted by barge-in")
                    break
                await ws.send_bytes(chunk)
        except asyncio.CancelledError:
            logger.info("TTS task cancelled")
        except Exception as e:
            logger.error("TTS streaming error: %s", e)
        finally:
            agent_speaking = False

    async def speak(text: str):
        """Speak text as a background task. Returns immediately."""
        nonlocal active_tts_task
        async with tts_lock:
            barge_in_event.clear()
            active_tts_task = asyncio.create_task(_speak_impl(text))
            await active_tts_task
            active_tts_task = None

    async def speak_and_signal(text: str):
        """Speak, then send audio_end. Used for standalone utterances."""
        await speak(text)
        await ws.send_json({"type": "audio_end"})

    async def cancel_speech():
        """Cancel any active TTS immediately."""
        nonlocal agent_speaking
        barge_in_event.set()
        if active_tts_task and not active_tts_task.done():
            active_tts_task.cancel()
            try:
                await active_tts_task
            except (asyncio.CancelledError, Exception):
                pass
        agent_speaking = False
        await ws.send_json({"type": "audio_clear"})

    # ── Task: Listen for Deepgram transcripts ────────────────────
    # This task NEVER calls speak() directly — it only sets events
    # and puts responses on a queue. This keeps it non-blocking so
    # barge-in detection always works.
    response_queue: asyncio.Queue = asyncio.Queue()

    async def handle_transcripts():
        nonlocal call_active, last_speech_time

        accumulated = ""

        async for result in stt.listen(dg_ws):
            if not call_active:
                break

            last_speech_time = time.monotonic()

            # ── Barge-in detection ──────────────────────────────
            # This runs IMMEDIATELY when Deepgram sends any result,
            # because this task is never blocked by TTS.
            if agent_speaking and not greeting_playing and result["transcript"].strip():
                logger.info("Barge-in detected — cancelling TTS")
                await cancel_speech()
                await ws.send_json({"type": "status", "text": "Listening..."})

            if result["is_final"]:
                accumulated += " " + result["transcript"]

                if result["speech_final"] and accumulated.strip():
                    caller_text = accumulated.strip()
                    accumulated = ""

                    # Low confidence — ask to repeat
                    if result.get("confidence", 1.0) < 0.4:
                        logger.info("Low confidence (%.2f): %s", result["confidence"], caller_text)
                        await response_queue.put({
                            "type": "low_confidence",
                            "text": "Sorry, I didn't quite catch that. Could you say that again?",
                        })
                        continue

                    logger.info("Caller: %s", caller_text)
                    await ws.send_json({
                        "type": "transcript", "role": "user", "text": caller_text,
                    })
                    await ws.send_json({"type": "status", "text": "Thinking..."})

                    # Get LLM response (this is fast, OK to await here)
                    conversation.append({"role": "user", "content": caller_text})
                    turn_start = time.monotonic()
                    response = await llm.get_response(conversation)
                    conversation.append({"role": "assistant", "content": response.text})

                    logger.info("Agent: %s", response.text)
                    await ws.send_json({
                        "type": "transcript",
                        "role": "assistant",
                        "text": response.text,
                        "cited_faqs": response.cited_faqs,
                        "cited_faq_titles": response.cited_faq_titles,
                    })

                    # Queue the response for the TTS task
                    await response_queue.put({
                        "type": "speak",
                        "text": response.text,
                        "should_transfer": response.should_transfer,
                        "transfer_reason": response.transfer_reason,
                        "latency_ms": response.latency_ms,
                        "turn_start": turn_start,
                    })

            else:
                # Interim result — live caption
                await ws.send_json({
                    "type": "interim", "text": result["transcript"],
                })

    # ── Task: Process response queue (TTS + post-actions) ────────
    # This task consumes responses from the queue and speaks them.
    # It runs separately so handle_transcripts() is always free
    # to detect barge-in.
    async def process_responses():
        nonlocal call_active, last_speech_time, greeting_playing

        # Send greeting now that all tasks (including forward_audio) are running
        greeting = (
            "Hey there! Thanks for calling Wise support. "
            "I can help with questions about your transfer status. "
            "What's going on?"
        )
        await ws.send_json({"type": "transcript", "role": "assistant", "text": greeting})
        conversation.append({"role": "assistant", "content": greeting})
        await ws.send_json({"type": "status", "text": "Speaking..."})
        await speak_and_signal(greeting)
        greeting_playing = False
        await ws.send_json({"type": "status", "text": "Listening..."})
        last_speech_time = time.monotonic()

        while call_active:
            try:
                item = await asyncio.wait_for(response_queue.get(), timeout=1.0)
            except asyncio.TimeoutError:
                continue

            if item["type"] == "low_confidence":
                await ws.send_json({
                    "type": "transcript", "role": "assistant", "text": item["text"],
                })
                conversation.append({"role": "assistant", "content": item["text"]})
                await ws.send_json({"type": "status", "text": "Speaking..."})
                await speak_and_signal(item["text"])
                await ws.send_json({"type": "status", "text": "Listening..."})
                continue

            if item["type"] == "speak":
                await ws.send_json({"type": "status", "text": "Speaking..."})

                # Clear any stale barge-in from previous turn
                barge_in_event.clear()

                # Speak sentence-by-sentence
                sentences = _split_sentences(item["text"])
                for sentence in sentences:
                    if barge_in_event.is_set():
                        break
                    await speak(sentence)
                await ws.send_json({"type": "audio_end"})

                # Latency summary
                total_ms = (time.monotonic() - item["turn_start"]) * 1000
                logger.info(
                    "Turn complete — LLM: %.0fms | Total: %.0fms | Transfer: %s",
                    item["latency_ms"], total_ms, item["should_transfer"],
                )

                # If deflecting, generate handoff summary and end the call
                if item["should_transfer"]:
                    logger.info("Transfer reason: %s", item["transfer_reason"])

                    # Generate a structured summary for the human agent
                    # while the goodbye audio is still playing
                    summary = await llm.summarize_for_handoff(
                        conversation, item["transfer_reason"]
                    )
                    logger.info("Handoff summary generated: %s", summary)

                    await asyncio.sleep(1.0)

                    # Send the transfer event with full context
                    await ws.send_json({
                        "type": "transfer",
                        "reason": item["transfer_reason"],
                        "summary": summary,
                        "transcript": [
                            {"role": m["role"], "text": m["content"]}
                            for m in conversation
                        ],
                    })
                    await ws.send_json({
                        "type": "call_ended",
                        "reason": f"Transferred to human: {item['transfer_reason']}",
                    })
                    call_active = False
                    return

                await ws.send_json({"type": "status", "text": "Listening..."})

    # ── Task: Forward browser audio → Deepgram ───────────────────
    async def forward_audio():
        audio_chunks_received = 0
        try:
            while call_active:
                data = await ws.receive()
                if "bytes" in data:
                    audio_chunks_received += 1
                    if audio_chunks_received == 1:
                        logger.info("First audio chunk from browser (%d bytes)", len(data["bytes"]))
                    elif audio_chunks_received % 100 == 0:
                        logger.info("Audio chunks received: %d", audio_chunks_received)
                    await dg_ws.send(data["bytes"])
                elif "text" in data:
                    msg = json.loads(data["text"])
                    if msg.get("type") == "end_call":
                        return
        except WebSocketDisconnect:
            logger.info("Browser disconnected (received %d audio chunks)", audio_chunks_received)

    # ── Task: Nudge caller if silent for too long ────────────────
    async def silence_watchdog():
        nonlocal call_active, last_speech_time
        nudge_count = 0

        while call_active:
            await asyncio.sleep(2)
            if agent_speaking:
                continue

            elapsed = time.monotonic() - last_speech_time
            if elapsed > SILENCE_TIMEOUT and nudge_count == 0:
                nudge = "Are you still there? I'm here if you have any questions about your transfer."
                logger.info("Silence timeout — nudging caller")
                await ws.send_json({
                    "type": "transcript", "role": "assistant", "text": nudge,
                })
                conversation.append({"role": "assistant", "content": nudge})
                await ws.send_json({"type": "status", "text": "Speaking..."})
                await speak_and_signal(nudge)
                await ws.send_json({"type": "status", "text": "Listening..."})
                last_speech_time = time.monotonic()
                nudge_count += 1

            elif elapsed > SILENCE_TIMEOUT * 2 and nudge_count >= 1:
                goodbye = "It seems like you might have stepped away. I'll end the call for now. Feel free to call back anytime!"
                logger.info("Extended silence — ending call")
                await ws.send_json({
                    "type": "transcript", "role": "assistant", "text": goodbye,
                })
                await ws.send_json({"type": "status", "text": "Speaking..."})
                await speak_and_signal(goodbye)
                await asyncio.sleep(1)
                await ws.send_json({
                    "type": "call_ended", "reason": "Ended due to inactivity",
                })
                call_active = False
                return

    # ── Run all tasks concurrently ────────────────────────────────
    try:
        done, pending = await asyncio.wait(
            [
                asyncio.create_task(handle_transcripts()),
                asyncio.create_task(process_responses()),
                asyncio.create_task(forward_audio()),
                asyncio.create_task(silence_watchdog()),
            ],
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in pending:
            task.cancel()
    finally:
        call_active = False
        await stt.close(dg_ws)
        logger.info("Call session cleaned up")


def _split_sentences(text: str) -> list[str]:
    """
    Split text into sentences for incremental TTS.

    For short text (under 100 chars), return as-is — splitting a
    two-sentence response adds overhead without benefit.
    """
    if len(text) < 100:
        return [text]

    sentences = []
    current = ""
    for char in text:
        current += char
        if char in ".!?" and len(current.strip()) > 10:
            sentences.append(current.strip())
            current = ""
    if current.strip():
        sentences.append(current.strip())
    return sentences if sentences else [text]


@app.get("/api/faqs")
async def get_faqs():
    """Return FAQ titles for the knowledge base panel."""
    return {"faqs": [{"id": k, "title": v} for k, v in FAQ_TITLES.items()]}


@app.get("/health")
async def health():
    return {"status": "ok"}
