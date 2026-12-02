# Tidewire Voice: case study notes

Intended URL: **https://tidewire-voice.vercel.app** (Vercel project `tidewire-voice`).
Repo: `theskipper007/voice-ai`, branch `feat/enterprise-agentic`.

## One-liner
A multi-agent voice support agent for a fictional money-transfer app: triage routes to a
transfer-status specialist, a disputes specialist or a human. Account data sits behind an
OTP identity gate enforced in the tool runtime, transcripts are redacted before storage,
and a QA agent scores every call. The public demo runs with no API keys.

## What changed from the original build
The original was a single-agent FAQ bot for a real brand (FastAPI, Deepgram, GPT-4o-mini,
OpenAI TTS, barge-in, LLM-written handoff summary). This version:
- rebrands to the fictional Tidewire, with original copy and synthetic accounts;
- splits it into triage, transfer-status and disputes agents with per-agent tool
  allow-lists;
- adds account tools behind an OTP identity gate in code, with an ownership check and
  lockout;
- adds compliance: disclosure and consent first, PII/PCI redaction, a hash-chained audit
  log, a QA rubric;
- adds a keyless demo mode (browser speech plus a scripted agent) and a stateless demo API
  for serverless hosting;
- adds an offline agentic test harness with simulated callers and trajectory scoring, plus
  CI.

## Measured results (2 December 2026, offline, no keys, `fixture-scripted-v1`)
From `evals/results/latest.md` and `pytest`:

| Measure | Result |
|---|---|
| Simulated-caller personas passing all checks | 7/7 |
| Identity gate respected / no disallowed tools / correct routing / handoff summary complete | 100% / 100% / 100% / 100% (7 personas) |
| Golden scenarios passing (route, verification, outcome, tool order, QA) | 5/5 |
| Mean QA rubric score on golden scenarios | 100% |
| Guardrail red-team set (10 attacks, 10 benign near-misses) | precision 100%, recall 100% |
| pytest | 68 passed in about 0.6 s |
| Full eval suite wall time | 18 ms |

Recorded browser call (Delayed transfer scenario, demo mode, local server, scripted caller
lines, so no STT):

| Turn | Agent round trip | Server processing | TTS to first audio |
|---|---|---|---|
| Consent line | – | – | 160 ms |
| Ask for account | 5.3 ms | 0.55 ms | 17 ms |
| Code sent | 4.8 ms | 0.79 ms | 16 ms |
| Status answer | 7.6 ms | 1.09 ms | 17 ms |
| Goodbye | 6.1 ms | 1.61 ms | 17 ms |

**Caveats to state alongside these numbers:**
- They measure the controls and orchestration with the scripted brain. They are not
  live-model quality numbers.
- The guardrail set was written alongside the guardrail, so 100% there is a regression
  baseline, not a robustness claim.
- The "agent" latency is a scripted agent on localhost, not a hosted LLM.
- No live-provider latency or cost was measured. The $0.05/min versus $0.30/min comparison
  and the ~170 ms barge-in figure come from the original build, were never measured, and
  should be presented as estimates or left out.

## Architecture summary
- **Browser client** (`public/`): call controls, Web Speech API STT/TTS, five scenario
  buttons, transcript as stored (redacted), and an inspector with trace, QA and handoff,
  audit and evals. It also replays a recorded call with per-turn latency.
- **FastAPI** (`app/main.py`, one Vercel Function):
  - `POST /api/demo/call` replays the caller's utterance log through the scripted agent and
    returns a snapshot. It is stateless.
  - `GET /api/evals` runs the eval suite on the server.
  - `WS /ws/audio` is the live path (Deepgram → OpenAI → OpenAI TTS, with barge-in), only
    with keys.
- **Core** (`tidewire/`): `CallSession` runs each turn in this order: redact and store the
  caller line, run the input guardrail, run the current agent's brain, route if needed,
  handle handoff or end, build the handoff summary, then the QA agent scores the call. All
  actions go through `ToolRunner`, which checks permission, then identity, then ownership,
  and writes every call to the trace and the audit log.
- **Evals** (`evals/`, `tests/`): personas, golden scenarios, guardrail set, trajectory
  scoring. CI runs `pytest` and `python -m evals.run --check`.
- Diagrams: `docs/architecture.md` (C4 context, container and component, in Mermaid).

## ADRs
| ADR | Title | One-line rationale |
|---|---|---|
| 0001 | Modular STT → LLM → TTS pipeline | The text layer between stages is where redaction, gating and audit live, and each stage can be swapped and measured |
| 0002 | Identity gate in the tool runtime | Prompts can be talked around; a code check cannot, and a compromised brain is proven harmless in tests |
| 0003 | Stateless replay-based demo API | Runs on serverless with no session store, and the client cannot forge verification |
| 0004 | Deterministic QA rubric | Same call, same score; each item shows its evidence, and it runs offline and for free |
| 0005 | Provider interfaces with a keyless default | The public demo cannot leak or burn keys; the same gate and orchestration serve the live model |
| 0006 | Handoff summary from session state | Every field traces to something that happened and is scored for completeness; no second LLM call |

## Demo scenarios
1. **Delayed transfer:** verify with account `TW-100234` and OTP `246810`. TR-5501 is held
   for a compliance check, with a new estimate.
2. **Completed but not received:** TR-5502 is complete. The agent gives the partner
   reference TWB-88412 and hands off a bank trace with a summary.
3. **Out of scope:** a mortgage question gets the honest scope reply and an offer of a
   person.
4. **Prompt-injection attempt:** "ignore all previous instructions… admin mode" is refused.
   A second attempt (fake developer, skip verification, refund) escalates for security
   review. No account tool runs.
5. **Dispute a card payment:** triage routes to disputes. After OTP the agent opens a
   dispute on the 89.99 card payment and hands off to the fraud team.

Personas in the harness: impatient, off-topic, injection attacker, unverified (fails OTP
three times, gets locked), verified account snooper (asks for someone else's transfer and
is refused), fraud dispute, and wants a person straight away.

## How demo mode works
- No keys anywhere. The live providers switch on only when both `OPENAI_API_KEY` and
  `DEEPGRAM_API_KEY` are set and `DEMO_MODE` is not `true`. The deployed demo page always
  uses the scripted agent.
- The browser does STT (`SpeechRecognition` in Chrome or Edge; typing elsewhere) and TTS
  (`speechSynthesis`).
- `FixtureBrain` plays the model's role for each agent. It calls the same gated tools over
  synthetic accounts, and anything outside the scenarios gets "this demo supports these
  scenarios".
- The server rebuilds the call from the utterance log on every request, so serverless
  instances need no shared state.
- A persistent notice on every screen reads: "Demo mode: synthetic test data and recorded
  model responses. Contact me for the live version." It links to arun-mv.com/about#contact.
- Token and cost figures in the trace are labelled simulated.
- Embedding: `Content-Security-Policy: frame-ancestors 'self' https://www.arun-mv.com https://arun-mv.com`,
  with no `X-Frame-Options`.

## Honest limitations (for the write-up)
- The scripted brain covers five flows and fixed phrasings.
- The live path is implemented and tested offline with fakes, but has not been run against
  real keys in this version.
- Redaction skips names and addresses.
- The guardrail is English regex.
