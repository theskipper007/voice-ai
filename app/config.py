"""Runtime configuration from environment variables (and a local .env, if present).

No key is required. Without OPENAI_API_KEY and DEEPGRAM_API_KEY, or with DEMO_MODE=true,
the app runs in demo mode: scripted agent, synthetic data, browser speech.
"""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONTACT_URL = "https://www.arun-mv.com/about#contact"
FRAME_ANCESTORS = "frame-ancestors 'self' https://www.arun-mv.com https://arun-mv.com"


def load_dotenv(path: Path = ROOT / ".env") -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_dotenv()
