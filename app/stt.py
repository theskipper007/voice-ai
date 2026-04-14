"""
Speech-to-Text via Deepgram's streaming WebSocket API.

Streams transcription in real time (~300ms latency) with interim results
for live captions and final results with endpointing for LLM triggering.

Audio format: linear16 PCM, 16 kHz, mono.
"""

import json
import logging
from typing import AsyncGenerator

import websockets

from app.config import settings

logger = logging.getLogger(__name__)

# Boost domain-specific terms that general models mishear
KEYWORDS = [
    "Wise:2",           # Company name
    "TransferWise:1",   # Old company name
    "SWIFT:1.5",        # Payment network
    "UTR:2",            # Unique Transaction Reference (India)
    "pacs:1.5",         # SWIFT message format (pacs.008)
]


async def connect() -> websockets.WebSocketClientProtocol:
    """Open a streaming STT connection to Deepgram with domain-tuned parameters."""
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

    ws = await websockets.connect(url, additional_headers={
        "Authorization": f"Token {settings.deepgram_api_key}",
    })
    logger.info("Connected to Deepgram STT")
    return ws


async def listen(ws: websockets.WebSocketClientProtocol) -> AsyncGenerator[dict, None]:
    """Yield transcript events: {transcript, is_final, speech_final, confidence}."""
    try:
        async for message in ws:
            data = json.loads(message)

            if data.get("type") == "Results":
                alt = data["channel"]["alternatives"][0]
                transcript = alt.get("transcript", "").strip()

                if transcript:
                    yield {
                        "transcript": transcript,
                        "is_final": data.get("is_final", False),
                        "speech_final": data.get("speech_final", False),
                        "confidence": alt.get("confidence", 0.0),
                    }

    except websockets.exceptions.ConnectionClosed:
        logger.info("Deepgram connection closed")


async def close(ws: websockets.WebSocketClientProtocol):
    """Gracefully close the Deepgram WebSocket."""
    try:
        await ws.send(json.dumps({"type": "CloseStream"}))
        await ws.close()
    except Exception:
        pass
