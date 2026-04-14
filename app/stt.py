"""
Speech-to-Text via Deepgram's streaming WebSocket API.

Why Deepgram over OpenAI Whisper?
  - Whisper is batch-only: you record the full utterance, upload it,
    wait for transcription. Round-trip adds 1–3 seconds of latency.
  - Deepgram streams transcription in real time as the caller speaks,
    giving us interim results (for UI feedback) and final results
    (for sending to the LLM) with ~300ms latency.
  - Deepgram includes built-in endpointing (detects when the caller
    stops speaking) so we know exactly when to trigger the LLM.

Audio format expected: linear16 PCM, 16 kHz, mono.
"""

import json
import logging
from typing import AsyncGenerator

import websockets

from app.config import settings

logger = logging.getLogger(__name__)

# Domain-specific terms that Deepgram should boost recognition for.
# Without this, "Wise" might be heard as "wise" (adjective), "why's", etc.
# "UTR" and "pacs" are jargon that general models struggle with.
KEYWORDS = [
    "Wise:2",           # Company name — high boost
    "TransferWise:1",   # Old company name
    "SWIFT:1.5",        # Payment network
    "UTR:2",            # Unique Transaction Reference (India)
    "pacs:1.5",         # SWIFT message format (pacs.008)
]


async def connect() -> websockets.WebSocketClientProtocol:
    """
    Open a streaming STT connection to Deepgram.

    Query parameters configure the transcription:
    - encoding=linear16&sample_rate=16000  → matches our browser audio
    - channels=1                           → mono
    - punctuate=true                       → adds punctuation to transcript
    - interim_results=true                 → sends partial results as user speaks
    - endpointing=300                      → 300ms silence triggers final result
    - vad_events=true                      → voice activity detection events
    - smart_format=true                    → formats numbers, dates, currency
    - keywords=...                         → boost domain-specific vocabulary
    """
    keywords_param = "&".join(f"keywords={kw}" for kw in KEYWORDS)

    url = (
        f"{settings.deepgram_url}"
        f"?encoding=linear16"
        f"&sample_rate=16000"
        f"&channels=1"
        f"&punctuate=true"
        f"&interim_results=true"
        f"&endpointing=300"
        f"&vad_events=true"
        f"&smart_format=true"
        f"&{keywords_param}"
    )

    headers = {"Authorization": f"Token {settings.deepgram_api_key}"}

    ws = await websockets.connect(url, additional_headers=headers)
    logger.info("Connected to Deepgram STT")
    return ws


async def listen(ws: websockets.WebSocketClientProtocol) -> AsyncGenerator[dict, None]:
    """
    Yield parsed transcript events from the Deepgram WebSocket.

    Each yielded dict has:
    - "transcript": the transcribed text
    - "is_final": True if this is the final version of this segment
    - "speech_final": True if endpointing detected (user stopped speaking)
    - "confidence": float 0-1, how confident Deepgram is in this transcript

    The caller should trigger the LLM when speech_final is True.
    """
    try:
        async for message in ws:
            data = json.loads(message)
            msg_type = data.get("type", "")

            if msg_type == "Results":
                alt = data["channel"]["alternatives"][0]
                transcript = alt.get("transcript", "").strip()
                confidence = alt.get("confidence", 0.0)

                if transcript:
                    yield {
                        "transcript": transcript,
                        "is_final": data.get("is_final", False),
                        "speech_final": data.get("speech_final", False),
                        "confidence": confidence,
                    }

    except websockets.exceptions.ConnectionClosed:
        logger.info("Deepgram connection closed")


async def close(ws: websockets.WebSocketClientProtocol):
    """Send the close signal to Deepgram and close the WebSocket."""
    try:
        await ws.send(json.dumps({"type": "CloseStream"}))
        await ws.close()
    except Exception:
        pass
