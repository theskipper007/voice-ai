"""Speech providers.

Live: Deepgram streaming STT and OpenAI streaming TTS (server-side, used by /ws/audio).
Fixture: scripted transcripts in, no audio out. In the deployed demo the browser's own
Web Speech API does STT and TTS, so no audio ever touches a paid API.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from typing import AsyncIterator

logger = logging.getLogger(__name__)

# Boost domain terms that general STT models mishear.
KEYWORDS = ["Tidewire:2", "SWIFT:1.5", "OTP:1.5", "dispute:1"]


class DeepgramSTT:
    name = "deepgram-nova"

    def __init__(self, api_key: str | None = None,
                 url: str = "wss://api.deepgram.com/v1/listen"):
        self.api_key = api_key or os.environ["DEEPGRAM_API_KEY"]
        self.url = url
        self.ws = None

    async def connect(self) -> None:
        import websockets

        params = ("?encoding=linear16&sample_rate=16000&channels=1&punctuate=true"
                  "&interim_results=true&endpointing=300&vad_events=true&smart_format=true&"
                  + "&".join(f"keywords={kw}" for kw in KEYWORDS))
        self.ws = await websockets.connect(
            self.url + params, additional_headers={"Authorization": f"Token {self.api_key}"})

    async def send(self, audio: bytes) -> None:
        await self.ws.send(audio)

    async def transcripts(self) -> AsyncIterator[dict]:
        import websockets

        try:
            async for message in self.ws:
                data = json.loads(message)
                if data.get("type") != "Results":
                    continue
                alt = data["channel"]["alternatives"][0]
                text = alt.get("transcript", "").strip()
                if text:
                    yield {"transcript": text, "is_final": data.get("is_final", False),
                           "speech_final": data.get("speech_final", False),
                           "confidence": alt.get("confidence", 0.0)}
        except websockets.exceptions.ConnectionClosed:
            logger.info("Deepgram connection closed")

    async def close(self) -> None:
        try:
            await self.ws.send(json.dumps({"type": "CloseStream"}))
            await self.ws.close()
        except Exception:
            pass


class OpenAITTS:
    name = "openai-tts"
    # 16384 bytes of 24 kHz 16-bit mono PCM is about 341 ms of audio per chunk.
    CHUNK_SIZE = 16384

    def __init__(self, api_key: str | None = None, model: str | None = None,
                 voice: str | None = None):
        from openai import AsyncOpenAI

        self.client = AsyncOpenAI(api_key=api_key or os.environ["OPENAI_API_KEY"])
        self.model = model or os.environ.get("TTS_MODEL", "tts-1")
        self.voice = voice or os.environ.get("TTS_VOICE", "nova")

    async def synthesize(self, text: str) -> AsyncIterator[bytes]:
        if not text.strip():
            return
        t0 = time.monotonic()
        first = True
        async with self.client.audio.speech.with_streaming_response.create(
            model=self.model, voice=self.voice, input=text, response_format="pcm",
        ) as response:
            async for chunk in response.iter_bytes(chunk_size=self.CHUNK_SIZE):
                if first:
                    logger.info("TTS first chunk %.0f ms", (time.monotonic() - t0) * 1000)
                    first = False
                yield chunk


class FixtureSTT:
    """Yields a scripted list of final transcripts, one after each agent reply."""

    name = "fixture-stt"

    def __init__(self, lines: list[str], gap_s: float = 0.0):
        self.lines = list(lines)
        self.gap_s = gap_s
        self.ready = asyncio.Event()

    async def connect(self) -> None:
        return None

    async def send(self, audio: bytes) -> None:
        return None

    async def transcripts(self) -> AsyncIterator[dict]:
        for line in self.lines:
            await self.ready.wait()
            self.ready.clear()
            await asyncio.sleep(self.gap_s)
            yield {"transcript": line, "is_final": True, "speech_final": True, "confidence": 0.99}

    async def close(self) -> None:
        return None


class FixtureTTS:
    """Produces no audio. The browser speaks with speechSynthesis in demo mode."""

    name = "fixture-tts"

    async def synthesize(self, text: str) -> AsyncIterator[bytes]:
        if False:  # pragma: no cover - makes this an async generator
            yield b""
