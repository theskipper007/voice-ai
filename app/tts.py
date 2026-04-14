"""
Text-to-Speech via OpenAI's TTS API.

Converts the agent's text response into spoken audio and streams it
back as raw PCM bytes.

Why OpenAI TTS?
  - Natural-sounding voices (especially "nova" and "shimmer")
  - Streaming support — audio starts playing before full generation
  - Simple API — one HTTP call, no session management
  - Same API key as the LLM, no extra signup

Audio output: 24 kHz, 16-bit PCM, mono — sent directly to the browser
which plays it through the Web Audio API.

Alternative: ElevenLabs offers even more natural voices but requires a
separate API key. Swap this module if you want to upgrade.
"""

import logging
import time
from typing import AsyncGenerator

from openai import AsyncOpenAI

from app.config import settings

logger = logging.getLogger(__name__)

client = AsyncOpenAI(api_key=settings.openai_api_key)

# PCM chunk size sent to the browser.
# Larger chunks = smoother playback (fewer buffer boundaries = less artifact).
# 16384 bytes = 4096 samples = ~170ms at 24kHz. Good balance between
# smooth audio and low latency.
CHUNK_SIZE = 16384


async def synthesize(text: str) -> AsyncGenerator[bytes, None]:
    """
    Convert text to speech and yield PCM audio chunks.

    Args:
        text: The text to speak.

    Yields:
        Bytes of raw PCM audio (24 kHz, 16-bit signed, little-endian, mono).
    """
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
                    latency = (time.monotonic() - t0) * 1000
                    logger.info("TTS first-chunk (%.0fms): %.40s...", latency, text)
                    first_chunk = False
                yield chunk

    except Exception as e:
        logger.error("TTS failed for '%.40s...': %s", text, e)
        # No audio is better than crashing — the text transcript
        # is already shown in the UI as a fallback.
