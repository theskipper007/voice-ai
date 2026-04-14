"""
FastAPI server — bridges browser audio to the AI pipeline.

Flow: Browser Mic → WebSocket → Deepgram STT → GPT-4o-mini → OpenAI TTS → WebSocket → Browser Speaker

Four concurrent tasks per call session:
  1. handle_transcripts  — listens for Deepgram results, detects barge-in, queues LLM responses
  2. process_responses   — consumes the queue, streams TTS, handles transfers
  3. forward_audio       — relays browser mic PCM to Deepgram
  4. silence_watchdog    — nudges or disconnects idle callers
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

SILENCE_TIMEOUT = 30.0  # seconds before nudging a silent caller


@app.get("/")
async def index():
    return FileResponse("static/index.html")


@app.websocket("/ws/audio")
async def audio_ws(ws: WebSocket):
    """Bidirectional audio session with barge-in, silence detection, and transfer support."""
    await ws.accept()
    logger.info("WebSocket connected")

    conversation: list[dict] = []
    dg_ws = await stt.connect()

    # --- Shared state across tasks ---
    call_active = True
    agent_speaking = False
    greeting_playing = True
    barge_in_event = asyncio.Event()
    last_speech_time = time.monotonic()
    active_tts_task: asyncio.Task | None = None
    tts_lock = asyncio.Lock()
    response_queue: asyncio.Queue = asyncio.Queue()

    # --- TTS helpers ---

    async def _speak_impl(text: str):
        """Stream TTS audio to browser, interruptible via barge_in_event."""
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
            logger.error("TTS error: %s", e)
        finally:
            agent_speaking = False

    async def speak(text: str):
        """Acquire TTS lock, speak text, then release."""
        nonlocal active_tts_task
        async with tts_lock:
            barge_in_event.clear()
            active_tts_task = asyncio.create_task(_speak_impl(text))
            await active_tts_task
            active_tts_task = None

    async def speak_and_signal(text: str):
        """Speak text then notify browser that audio is complete."""
        await speak(text)
        await ws.send_json({"type": "audio_end"})

    async def cancel_speech():
        """Immediately stop any active TTS playback."""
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

    # --- Task 1: Listen for Deepgram transcripts ---

    async def handle_transcripts():
        """Process STT results: detect barge-in, accumulate speech, trigger LLM."""
        nonlocal call_active, last_speech_time
        accumulated = ""

        async for result in stt.listen(dg_ws):
            if not call_active:
                break

            # Discard speech that arrives during greeting
            if greeting_playing:
                continue

            last_speech_time = time.monotonic()

            # Barge-in: only on final transcripts with real words (3+ chars)
            # Interim results are too noisy (echoes, ambient sound)
            if (agent_speaking and result["is_final"]
                    and len(result["transcript"].strip()) >= 3):
                logger.info("Barge-in detected: %s", result["transcript"].strip())
                await cancel_speech()
                await ws.send_json({"type": "status", "text": "Listening..."})

            if result["is_final"]:
                accumulated += " " + result["transcript"]

                if result["speech_final"] and accumulated.strip():
                    caller_text = accumulated.strip()
                    accumulated = ""

                    if result.get("confidence", 1.0) < 0.4:
                        logger.info("Low confidence (%.2f): %s", result["confidence"], caller_text)
                        await response_queue.put({
                            "type": "low_confidence",
                            "text": "Sorry, I didn't quite catch that. Could you say that again?",
                        })
                        continue

                    logger.info("Caller: %s", caller_text)
                    await ws.send_json({"type": "transcript", "role": "user", "text": caller_text})
                    await ws.send_json({"type": "status", "text": "Thinking..."})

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

                    await response_queue.put({
                        "type": "speak",
                        "text": response.text,
                        "should_transfer": response.should_transfer,
                        "transfer_reason": response.transfer_reason,
                        "latency_ms": response.latency_ms,
                        "turn_start": turn_start,
                    })
            else:
                await ws.send_json({"type": "interim", "text": result["transcript"]})

    # --- Task 2: Process response queue (TTS + transfers) ---

    async def process_responses():
        """Play greeting, then consume queued responses for TTS and transfer handling."""
        nonlocal call_active, last_speech_time, greeting_playing

        # Play greeting after all tasks are running (so forward_audio captures mic)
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
                await ws.send_json({"type": "transcript", "role": "assistant", "text": item["text"]})
                conversation.append({"role": "assistant", "content": item["text"]})
                await ws.send_json({"type": "status", "text": "Speaking..."})
                await speak_and_signal(item["text"])
                await ws.send_json({"type": "status", "text": "Listening..."})
                continue

            if item["type"] == "speak":
                await ws.send_json({"type": "status", "text": "Speaking..."})
                barge_in_event.clear()

                for sentence in _split_sentences(item["text"]):
                    if barge_in_event.is_set():
                        break
                    await speak(sentence)
                await ws.send_json({"type": "audio_end"})

                total_ms = (time.monotonic() - item["turn_start"]) * 1000
                logger.info(
                    "Turn — LLM: %.0fms | Total: %.0fms | Transfer: %s",
                    item["latency_ms"], total_ms, item["should_transfer"],
                )

                if item["should_transfer"]:
                    await _handle_transfer(item, conversation, ws)
                    call_active = False
                    return

                await ws.send_json({"type": "status", "text": "Listening..."})

    # --- Task 3: Forward browser audio to Deepgram ---

    async def forward_audio():
        """Relay PCM audio chunks from browser WebSocket to Deepgram STT."""
        try:
            while call_active:
                data = await ws.receive()
                if "bytes" in data:
                    await dg_ws.send(data["bytes"])
                elif "text" in data:
                    msg = json.loads(data["text"])
                    if msg.get("type") == "end_call":
                        return
        except WebSocketDisconnect:
            logger.info("Browser disconnected")

    # --- Task 4: Silence watchdog ---

    async def silence_watchdog():
        """Nudge after SILENCE_TIMEOUT, disconnect after 2x timeout."""
        nonlocal call_active, last_speech_time
        nudge_count = 0

        while call_active:
            await asyncio.sleep(2)
            if agent_speaking:
                continue

            elapsed = time.monotonic() - last_speech_time

            if elapsed > SILENCE_TIMEOUT and nudge_count == 0:
                nudge = "Are you still there? I'm here if you have any questions about your transfer."
                logger.info("Silence timeout — nudging")
                await ws.send_json({"type": "transcript", "role": "assistant", "text": nudge})
                conversation.append({"role": "assistant", "content": nudge})
                await ws.send_json({"type": "status", "text": "Speaking..."})
                await speak_and_signal(nudge)
                await ws.send_json({"type": "status", "text": "Listening..."})
                last_speech_time = time.monotonic()
                nudge_count += 1

            elif elapsed > SILENCE_TIMEOUT * 2 and nudge_count >= 1:
                goodbye = "It seems like you might have stepped away. I'll end the call for now. Feel free to call back anytime!"
                logger.info("Extended silence — ending call")
                await ws.send_json({"type": "transcript", "role": "assistant", "text": goodbye})
                await ws.send_json({"type": "status", "text": "Speaking..."})
                await speak_and_signal(goodbye)
                await asyncio.sleep(1)
                await ws.send_json({"type": "call_ended", "reason": "Ended due to inactivity"})
                call_active = False
                return

    # --- Run all tasks concurrently ---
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
        logger.info("Session cleaned up")


async def _handle_transfer(item: dict, conversation: list[dict], ws: WebSocket):
    """Generate handoff summary and send transfer event to browser."""
    logger.info("Transfer reason: %s", item["transfer_reason"])
    summary = await llm.summarize_for_handoff(conversation, item["transfer_reason"])
    logger.info("Handoff summary: %s", summary)
    await asyncio.sleep(1.0)
    await ws.send_json({
        "type": "transfer",
        "reason": item["transfer_reason"],
        "summary": summary,
        "transcript": [{"role": m["role"], "text": m["content"]} for m in conversation],
    })
    await ws.send_json({
        "type": "call_ended",
        "reason": f"Transferred to human: {item['transfer_reason']}",
    })


def _split_sentences(text: str) -> list[str]:
    """Split text into sentences for incremental TTS. Short text (<100 chars) is returned as-is."""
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
