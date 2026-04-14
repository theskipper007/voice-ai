"""
Text-to-Speech via OpenAI's TTS API.

Streams PCM audio (24 kHz, 16-bit, mono) back to the browser.
Uses TTS-HD for natural-sounding voice with the "nova" voice preset.
"""

import logging
import time
from typing import AsyncGenerator

from openai import AsyncOpenAI

from app.config import settings

logger = logging.getLogger(__name__)

client = AsyncOpenAI(api_key=settings.openai_api_key)

# 16384 bytes = ~170ms at 24kHz — balances smooth playback with low latency
CHUNK_SIZE = 16384


async def synthesize(text: str) -> AsyncGenerator[bytes, None]:
    """Convert text to speech, yielding raw PCM audio chunks."""
    if not text.strip():
        return

    t0 = time.monotonic()
    first_chunk = True

    try:
        async with client.audio.speech.with_streaming_response.create(
            model=settings.tts_model,
            voice=settings.tts_voice,
            input=text,
            response_format="pcm",
        ) as response:
            async for chunk in response.iter_bytes(chunk_size=CHUNK_SIZE):
                if first_chunk:
                    logger.info("TTS first-chunk (%.0fms): %.40s...",
                                (time.monotonic() - t0) * 1000, text)
                    first_chunk = False
                yield chunk

    except Exception as e:
        logger.error("TTS failed for '%.40s...': %s", text, e)
