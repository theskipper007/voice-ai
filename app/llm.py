"""
LLM interaction via OpenAI Chat Completions.

Sends conversation history to GPT-4o-mini and returns a structured response
with text, transfer intent, and FAQ citations. Uses function calling for
deterministic deflection and citation tracking.
"""

import json
import logging
import time
from dataclasses import dataclass
from typing import AsyncGenerator

from openai import AsyncOpenAI

from app.config import settings
from app.knowledge_base import SYSTEM_PROMPT, TRANSFER_TOOL, CITE_TOOL, FAQ_TITLES

logger = logging.getLogger(__name__)

client = AsyncOpenAI(api_key=settings.openai_api_key)

SENTENCE_ENDS = {".", "!", "?"}

# Keywords per FAQ for fallback citation inference
_FAQ_KEYWORDS = {
    1: ["transfer status", "activity list", "being processed", "money received", "transfer sent", "check your transfer", "track"],
    2: ["arrive", "due today", "name typo", "recipient", "get pdf receipt", "when will", "estimated"],
    3: ["complete", "completed", "receiving bank", "banking partner", "reference number", "still processing"],
    4: ["taking longer", "delay", "security check", "swift", "working days", "payment method", "card payment"],
    5: ["proof of payment", "bank statement", "screenshot", "pacs.008", "verification"],
    6: ["banking partner reference", "utr", "transfer number", "unique transaction"],
}


@dataclass
class LLMResponse:
    """Structured response from the LLM with transfer and citation metadata."""
    text: str
    should_transfer: bool
    transfer_reason: str
    latency_ms: float
    cited_faqs: list[int] = None

    def __post_init__(self):
        if self.cited_faqs is None:
            self.cited_faqs = []

    @property
    def cited_faq_titles(self) -> list[str]:
        """Map FAQ IDs to human-readable titles."""
        return [FAQ_TITLES.get(fid, f"FAQ {fid}") for fid in self.cited_faqs]


def _infer_citations(text: str) -> list[int]:
    """Fallback: match response text against FAQ keywords when LLM doesn't call cite_faq."""
    text_lower = text.lower()
    return [faq_id for faq_id, keywords in _FAQ_KEYWORDS.items()
            if any(kw in text_lower for kw in keywords)]


def _parse_tool_calls(tool_calls) -> tuple[bool, str, list[int]]:
    """Extract transfer intent and FAQ citations from LLM tool calls."""
    should_transfer = False
    transfer_reason = ""
    cited_faqs = []

    for tool_call in tool_calls:
        fn_name = tool_call.function.name
        try:
            args = json.loads(tool_call.function.arguments)
        except json.JSONDecodeError:
            args = {}

        if fn_name == "transfer_to_human":
            should_transfer = True
            transfer_reason = args.get("reason", "out of scope question")
        elif fn_name == "cite_faq":
            cited_faqs = args.get("faq_ids", [])

    return should_transfer, transfer_reason, cited_faqs


async def get_response(conversation: list[dict]) -> LLMResponse:
    """Send conversation to LLM. Returns structured response with transfer/citation metadata."""
    messages = [{"role": "system", "content": SYSTEM_PROMPT}] + conversation
    t0 = time.monotonic()

    try:
        response = await client.chat.completions.create(
            model=settings.llm_model,
            messages=messages,
            tools=[TRANSFER_TOOL, CITE_TOOL],
            temperature=0.3,
            max_tokens=300,
        )
    except Exception as e:
        latency = (time.monotonic() - t0) * 1000
        logger.error("LLM request failed (%.0fms): %s", latency, e)
        return LLMResponse(
            text="I'm having a bit of trouble on my end. Could you repeat that?",
            should_transfer=False, transfer_reason="", latency_ms=latency,
        )

    latency = (time.monotonic() - t0) * 1000
    message = response.choices[0].message

    should_transfer, transfer_reason, cited_faqs = (
        _parse_tool_calls(message.tool_calls) if message.tool_calls else (False, "", [])
    )

    if should_transfer:
        logger.info("LLM triggered transfer (%.0fms): %s", latency, transfer_reason)
        text = message.content or (
            "Ah, that's not something I can help with directly, "
            "but let me get you to someone who can. "
            "One moment please... Thank you for calling, take care!"
        )
        return LLMResponse(text=text, should_transfer=True,
                           transfer_reason=transfer_reason, latency_ms=latency,
                           cited_faqs=cited_faqs)

    text = message.content or "Sorry, could you say that again?"

    if not cited_faqs:
        cited_faqs = _infer_citations(text)
        if cited_faqs:
            logger.info("Inferred FAQ citations: %s", cited_faqs)
    else:
        logger.info("LLM cited FAQs: %s", cited_faqs)

    logger.info("LLM response (%.0fms): %.80s...", latency, text)
    return LLMResponse(text=text, should_transfer=False, transfer_reason="",
                       latency_ms=latency, cited_faqs=cited_faqs)


async def stream_sentences(conversation: list[dict]) -> AsyncGenerator[str, None]:
    """Stream LLM response sentence-by-sentence for low-latency TTS. Does not support tool calls."""
    messages = [{"role": "system", "content": SYSTEM_PROMPT}] + conversation
    buffer = ""
    t0 = time.monotonic()
    first_sentence = True

    try:
        stream = await client.chat.completions.create(
            model=settings.llm_model,
            messages=messages,
            temperature=0.3,
            max_tokens=200,
            stream=True,
        )

        async for chunk in stream:
            delta = chunk.choices[0].delta
            if delta.content:
                buffer += delta.content

                while True:
                    earliest = -1
                    for end_char in SENTENCE_ENDS:
                        idx = buffer.find(end_char)
                        if idx != -1 and (earliest == -1 or idx < earliest):
                            earliest = idx

                    if earliest == -1:
                        break

                    sentence = buffer[:earliest + 1].strip()
                    buffer = buffer[earliest + 1:]

                    if sentence:
                        if first_sentence:
                            logger.info("First sentence (%.0fms): %s",
                                        (time.monotonic() - t0) * 1000, sentence)
                            first_sentence = False
                        yield sentence

        if buffer.strip():
            yield buffer.strip()

    except Exception as e:
        logger.error("LLM stream failed: %s", e)
        yield "Sorry, I'm having a bit of trouble. Could you repeat that?"


async def summarize_for_handoff(conversation: list[dict], transfer_reason: str) -> dict:
    """Generate a structured JSON summary for the human agent receiving the transfer."""
    transcript_text = "\n".join(
        f"{'Caller' if m['role'] == 'user' else 'Agent'}: {m['content']}"
        for m in conversation
    )

    messages = [
        {
            "role": "system",
            "content": (
                "You are an internal tool that generates handoff summaries for "
                "human support agents. Given a call transcript and transfer reason, "
                "produce a concise JSON summary. Respond ONLY with valid JSON, "
                "no markdown fences."
            ),
        },
        {
            "role": "user",
            "content": (
                f"Transfer reason: {transfer_reason}\n\n"
                f"Call transcript:\n{transcript_text}\n\n"
                "Generate a JSON object with these fields:\n"
                '- "caller_intent": one sentence describing what the caller wants\n'
                '- "conversation_summary": 2-3 bullet points of what was discussed\n'
                '- "transfer_reason": why the bot couldn\'t handle this\n'
                '- "action_needed": what the human agent should do next\n'
                '- "caller_sentiment": one word (calm/frustrated/upset/neutral)'
            ),
        },
    ]

    try:
        response = await client.chat.completions.create(
            model=settings.llm_model,
            messages=messages,
            temperature=0.1,
            max_tokens=300,
        )
        raw = response.choices[0].message.content.strip()
        if raw.startswith("```"):
            raw = raw.split("\n", 1)[1].rsplit("```", 1)[0]
        return json.loads(raw)
    except Exception as e:
        logger.error("Handoff summary failed: %s", e)
        return {
            "caller_intent": transfer_reason,
            "conversation_summary": ["Bot transferred due to out-of-scope question"],
            "transfer_reason": transfer_reason,
            "action_needed": "Review the transcript and assist the caller",
            "caller_sentiment": "neutral",
        }
