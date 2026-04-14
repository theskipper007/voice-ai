"""
LLM interaction via OpenAI Chat Completions.

Takes the conversation history, sends it to GPT-4o-mini, and returns
the assistant's response. Uses function calling to detect when the
agent should deflect to a human.

Supports two modes:
  - get_response():         Full response (used for deflection detection)
  - stream_sentences():     Streams sentence-by-sentence for low-latency TTS

Why GPT-4o-mini?
  - Fast (~500ms first token) — critical for voice latency
  - Cheap ($0.15/1M input tokens) — keeps call costs low
  - Accurate enough for FAQ-scoped questions with a good system prompt
  - Supports function calling for structured deflection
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

# Sentence-ending characters used to split streaming output into
# speakable chunks. We send each sentence to TTS as soon as it's
# complete, rather than waiting for the full response.
SENTENCE_ENDS = {".", "!", "?"}


@dataclass
class LLMResponse:
    """Structured response from the LLM."""
    text: str               # The spoken response to the caller
    should_transfer: bool   # True if the agent wants to hand off to a human
    transfer_reason: str    # Why the transfer was triggered (empty if not)
    latency_ms: float       # Time from request to full response
    cited_faqs: list[int] = None  # FAQ IDs referenced (e.g., [1, 3])

    def __post_init__(self):
        if self.cited_faqs is None:
            self.cited_faqs = []

    @property
    def cited_faq_titles(self) -> list[str]:
        """Human-readable titles of cited FAQs."""
        return [FAQ_TITLES.get(fid, f"FAQ {fid}") for fid in self.cited_faqs]


async def get_response(conversation: list[dict]) -> LLMResponse:
    """
    Send the conversation to the LLM and return a structured response.
    Used when we need the full response before acting (e.g., to check
    for tool calls / deflection).

    Args:
        conversation: Message dicts with "role" and "content" keys.
                      System prompt is prepended automatically.
    """
    messages = [{"role": "system", "content": SYSTEM_PROMPT}] + conversation

    t0 = time.monotonic()

    try:
        response = await client.chat.completions.create(
            model=settings.llm_model,
            messages=messages,
            tools=[TRANSFER_TOOL, CITE_TOOL],
            temperature=0.3,
            max_tokens=200,
        )
    except Exception as e:
        latency = (time.monotonic() - t0) * 1000
        logger.error("LLM request failed (%.0fms): %s", latency, e)
        return LLMResponse(
            text="I'm having a bit of trouble on my end. Could you repeat that?",
            should_transfer=False,
            transfer_reason="",
            latency_ms=latency,
        )

    latency = (time.monotonic() - t0) * 1000
    choice = response.choices[0]
    message = choice.message

    # Parse all tool calls — we may get both cite_faq and transfer_to_human
    should_transfer = False
    transfer_reason = ""
    cited_faqs = []

    if message.tool_calls:
        for tool_call in message.tool_calls:
            fn_name = tool_call.function.name
            try:
                args = json.loads(tool_call.function.arguments)
            except json.JSONDecodeError:
                args = {}

            if fn_name == "transfer_to_human":
                should_transfer = True
                transfer_reason = args.get("reason", "out of scope question")
                logger.info("LLM triggered transfer (%.0fms): %s", latency, transfer_reason)

            elif fn_name == "cite_faq":
                cited_faqs = args.get("faq_ids", [])
                logger.info("LLM cited FAQs: %s", cited_faqs)

    if should_transfer:
        text = message.content or (
            "Ah, that's not something I can help with directly, "
            "but let me get you to someone who can. "
            "One moment please... Thank you for calling, take care!"
        )
        return LLMResponse(
            text=text,
            should_transfer=True,
            transfer_reason=transfer_reason,
            latency_ms=latency,
            cited_faqs=cited_faqs,
        )

    logger.info("LLM response (%.0fms): %.80s...", latency, message.content)
    return LLMResponse(
        text=message.content or "Sorry, could you say that again?",
        should_transfer=False,
        transfer_reason="",
        latency_ms=latency,
        cited_faqs=cited_faqs,
    )


async def stream_sentences(conversation: list[dict]) -> AsyncGenerator[str, None]:
    """
    Stream the LLM response sentence-by-sentence.

    Instead of waiting for the full response, we yield each complete
    sentence as soon as the LLM produces it. This lets us start TTS
    on the first sentence while the LLM is still generating the rest,
    cutting time-to-first-audio by ~500ms–1s.

    NOTE: This mode does NOT support tool calls (function calling).
    Use get_response() first if you need deflection detection.

    Yields:
        Complete sentences as strings.
    """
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

                # Check if we have a complete sentence to yield
                while True:
                    # Find the earliest sentence boundary
                    earliest = -1
                    for end_char in SENTENCE_ENDS:
                        idx = buffer.find(end_char)
                        if idx != -1 and (earliest == -1 or idx < earliest):
                            earliest = idx

                    if earliest == -1:
                        break

                    # Yield everything up to and including the sentence end
                    sentence = buffer[:earliest + 1].strip()
                    buffer = buffer[earliest + 1:]

                    if sentence:
                        if first_sentence:
                            latency = (time.monotonic() - t0) * 1000
                            logger.info("First sentence (%.0fms): %s", latency, sentence)
                            first_sentence = False
                        yield sentence

        # Yield any remaining text
        if buffer.strip():
            yield buffer.strip()

    except Exception as e:
        logger.error("LLM stream failed: %s", e)
        yield "Sorry, I'm having a bit of trouble. Could you repeat that?"


async def summarize_for_handoff(conversation: list[dict], transfer_reason: str) -> dict:
    """
    Generate a structured handoff summary for a human agent.

    When the bot transfers to a human, the human agent needs context:
    what the caller wanted, what was already discussed, and what they
    need help with. This function asks the LLM to produce that summary.

    Returns:
        Dict with keys: caller_intent, conversation_summary,
        transfer_reason, action_needed.
    """
    # Build a transcript for the LLM to summarize
    transcript_lines = []
    for msg in conversation:
        role = "Caller" if msg["role"] == "user" else "Agent"
        transcript_lines.append(f"{role}: {msg['content']}")
    transcript_text = "\n".join(transcript_lines)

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
        # Strip markdown fences if present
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
