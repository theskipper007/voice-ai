"""LiveOpenAIBrain: model-driven agent turns via OpenAI chat completions with tool calling.

Used only when keys are present and DEMO_MODE is not "true". The model sees only the tools
its agent is allowed, and every call it makes still goes through the gated ToolRunner.
One-time passcodes never reach the model: caller lines are sent with codes replaced by
"[OTP]", and verify_otp resolves that placeholder from the caller's speech in memory.
"""

from __future__ import annotations

import json
import os
import re

from tidewire.agents import live_system_prompt

_OTP = re.compile(r"(?<![\d-])\d{6}(?![\d-])")
MAX_TOOL_ROUNDS = 4


def _scrub_codes(text: str) -> str:
    from tidewire.nlu import normalize

    return _OTP.sub("[OTP]", normalize(text)) if _OTP.search(normalize(text)) else text


class LiveOpenAIBrain:
    name = "openai-live"

    def __init__(self, client=None, model: str | None = None):
        if client is None:
            from openai import OpenAI

            client = OpenAI(api_key=os.environ["OPENAI_API_KEY"])
        self.client = client
        self.model = model or os.environ.get("LLM_MODEL", "gpt-4o-mini")

    def respond(self, ctx) -> str:
        messages: list[dict] = [{
            "role": "system",
            "content": live_system_prompt(ctx.agent, {"verified": ctx.identity.verified}),
        }]
        for m in ctx.history:
            content = _scrub_codes(m["content"]) if m["role"] == "user" else m["content"]
            messages.append({"role": m["role"], "content": content})
        tools = [spec.openai_schema() for spec in ctx.tool_specs]
        usage = {"prompt_tokens": 0, "completion_tokens": 0}

        for _ in range(MAX_TOOL_ROUNDS):
            response = self.client.chat.completions.create(
                model=self.model, messages=messages, tools=tools or None,
                temperature=0.2, max_tokens=250,
            )
            if getattr(response, "usage", None):
                usage["prompt_tokens"] += response.usage.prompt_tokens
                usage["completion_tokens"] += response.usage.completion_tokens
            message = response.choices[0].message
            if not message.tool_calls:
                ctx.usage.update(usage)
                return message.content or ""
            messages.append({
                "role": "assistant",
                "content": message.content or "",
                "tool_calls": [{"id": tc.id, "type": "function",
                                "function": {"name": tc.function.name,
                                             "arguments": tc.function.arguments}}
                               for tc in message.tool_calls],
            })
            routed = False
            for tc in message.tool_calls:
                try:
                    args = json.loads(tc.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}
                result = ctx.call_tool(tc.function.name, **args)
                messages.append({"role": "tool", "tool_call_id": tc.id,
                                 "content": json.dumps(result.as_dict())})
                routed = routed or (tc.function.name == "route_to" and result.ok)
            if routed:  # the specialist answers this same turn
                ctx.usage.update(usage)
                return message.content or ""
        ctx.usage.update(usage)
        return "Sorry, I'm having trouble with that. Could you say it another way?"
