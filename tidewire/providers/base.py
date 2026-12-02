"""Provider interfaces. Everything model-, STT- or TTS-shaped goes through one of these."""

from __future__ import annotations

from typing import AsyncIterator, Protocol, runtime_checkable


@runtime_checkable
class Brain(Protocol):
    """Decides what an agent says on one turn. Acts on the world only via ctx.call_tool."""

    name: str

    def respond(self, ctx) -> str: ...


@runtime_checkable
class SpeechToText(Protocol):
    name: str

    async def transcripts(self) -> AsyncIterator[dict]:
        """Yield {transcript, is_final, speech_final, confidence}."""
        ...


@runtime_checkable
class TextToSpeech(Protocol):
    name: str

    async def synthesize(self, text: str) -> AsyncIterator[bytes]:
        """Yield audio chunks (24 kHz 16-bit mono PCM for the live provider)."""
        ...
