"""Provider selection.

The fixture (scripted) brain is the default. The live brain is used only when the API keys
are present AND ``DEMO_MODE`` is not ``true``.
"""

from __future__ import annotations

import os

from tidewire.providers.base import Brain
from tidewire.providers.fixture import FixtureBrain


def live_enabled(env: dict | None = None) -> bool:
    env = os.environ if env is None else env
    demo = str(env.get("DEMO_MODE", "")).strip().lower() == "true"
    keys = bool(env.get("OPENAI_API_KEY")) and bool(env.get("DEEPGRAM_API_KEY"))
    return keys and not demo


def get_brain(env: dict | None = None) -> Brain:
    if live_enabled(env):
        from tidewire.providers.live_openai import LiveOpenAIBrain

        return LiveOpenAIBrain()
    return FixtureBrain()


__all__ = ["Brain", "FixtureBrain", "get_brain", "live_enabled"]
