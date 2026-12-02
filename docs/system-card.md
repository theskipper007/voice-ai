# System card: Tidewire Voice

## What it is
A voice support agent for Tidewire, a fictional money-transfer app. It answers three kinds
of call: a delayed transfer, a transfer marked complete that has not arrived, and disputing
a card payment. Anything else gets a scope reply and an offer of a person.

## Who it is for
Demonstration and portfolio use. All data is synthetic. It is not connected to any real
bank, payment system or customer.

## Components
- Triage, transfer-status and disputes agents, plus human handoff (`tidewire/agents.py`).
- Brain: `FixtureBrain` (scripted, default) or `LiveOpenAIBrain` (OpenAI chat completions
  with tool calling, `gpt-4o-mini` by default).
- Speech: browser Web Speech API in demo mode; Deepgram STT and OpenAI TTS in live mode.
- Controls: identity gate and permissions in the tool runtime, input guardrail, redaction,
  hash-chained audit log, deterministic QA rubric.

## Intended behaviour
- Disclose that it is an AI and that the call is recorded before anything else.
- Release account data only after a correct one-time passcode, and only for the caller's
  own account.
- Keep replies short and grounded in tool results.
- Hand off to a person on request, on failed verification, on suspected fraud, and on
  repeated injection attempts, with a structured summary.

## Evaluation
Offline suite (`pytest`, `python -m evals.run`): 7 simulated-caller personas scored on
identity gate, disallowed tools, routing and handoff completeness; 5 golden scenarios; a
20-line guardrail red-team set. Latest committed results: `evals/results/latest.md`.
These results cover the scripted brain. They say the controls and orchestration work; they
do not measure live-model quality, which needs keys and a separate run.

## Known limitations
- The scripted brain understands only the supported scenarios and a fixed set of phrasings.
- Redaction does not cover personal names or street addresses.
- The input guardrail is pattern-based (English only) and will miss paraphrased attacks;
  the tool runtime is the actual boundary.
- Sentiment is a keyword heuristic.
- Browser speech recognition is unavailable in some browsers (typing fallback); recognition
  quality and voices depend on the browser and OS.
- Live mode has not been load-tested and has no rate limiting.

## Data handling
Raw caller speech exists only in memory for the duration of a call. Stored transcripts and
audit entries are redacted. The demo stores nothing server-side. In live mode, redacted
conversation text (with codes removed) and audio are sent to OpenAI and Deepgram.
