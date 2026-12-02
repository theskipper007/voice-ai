# Tidewire Voice

A multi-agent voice support agent for **Tidewire**, a fictional money-transfer app. A
triage agent routes callers to a transfer-status specialist, a disputes specialist or a
human, behind an identity gate enforced in code. Transcripts are redacted before storage,
every call opens with an AI disclosure and recording consent, and a QA agent scores every
call.

**Demo:** https://tidewire-voice.vercel.app. Demo mode uses synthetic test data and
scripted model responses, with your browser's own speech recognition and voice. It needs no
API keys.

## Try it

- **Scenarios:** delayed transfer, completed but not received, out of scope, a
  prompt-injection attempt, and a card dispute.
- **Start call** to talk (Chrome or Edge), or type. The synthetic accounts and test OTPs
  are listed in the page.
- **Inspector:** the agent trace (steps, tool calls, gate denials, latency, simulated
  tokens and cost), the QA rubric and handoff summary, the hash-chained audit log with
  JSONL export, and the eval scorecard.
- **Replay a recorded call:** a per-turn latency breakdown (STT / agent / TTS).

## How it works

```
caller ─► redact + store ─► guardrail ─► agent brain ─► ToolRunner ─► synthetic data
                                │             │           │  allow-list per agent
                                │             │           │  identity gate (OTP)
                         refuse/escalate  route_to       │  ownership check
                                          handoff ──► summary from session state ─► QA agent
```

- `tidewire/session.py`: orchestrator (`CallSession`)
- `tidewire/tools.py`: tool registry and the gated `ToolRunner`
- `tidewire/agents.py`: agents and per-agent tool permissions
- `tidewire/providers/`: `FixtureBrain` (scripted, default), `LiveOpenAIBrain`, Deepgram STT,
  OpenAI TTS
- `tidewire/redaction.py`, `guardrails.py`, `audit.py`, `qa.py`, `handoff.py`
- `evals/`: simulated callers, golden scenarios, trajectory scoring
- `app/main.py`: FastAPI (stateless demo API, eval API, live `/ws/audio`)
- `public/`: browser client

Docs: [architecture](docs/architecture.md) · [ADRs](docs/adr/) ·
[threat model](docs/threat-model.md) · [system card](docs/system-card.md) ·
[compliance](docs/compliance.md) · [SLOs and cost](docs/slo-cost.md)

## Run locally (no keys)

```bash
python -m venv .venv && . .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
uvicorn app.main:app --port 8000
```

## Tests and evals (offline)

```bash
pytest                       # unit, compliance, agentic persona tests
python -m evals.run          # writes evals/results/latest.{json,md}
python -m evals.run --check  # non-zero exit on any regression (used in CI)
```

## Live mode

Set `OPENAI_API_KEY` and `DEEPGRAM_API_KEY` and leave `DEMO_MODE` unset or `false`. The
WebSocket endpoint `/ws/audio` then streams mic audio to Deepgram, runs the same
`CallSession` with the OpenAI brain and streams OpenAI TTS back, with barge-in and a silence
watchdog. The public demo page always uses the scripted agent.

## Deploy

`vercel.json` is set up for Vercel's zero-config FastAPI support (`app/main.py`), with
static files in `public/`. Responses send
`Content-Security-Policy: frame-ancestors 'self' https://www.arun-mv.com https://arun-mv.com`
so the demo can be embedded on arun-mv.com.

All people, accounts, banks and merchants are fictional.
