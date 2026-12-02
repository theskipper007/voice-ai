# SLOs and cost

Every number below is labelled **measured** or **estimate**. Nothing here was measured
against live providers: no live-key run was made for this version.

## Measured (demo mode, 2 December 2026)

| What | Value | How |
|---|---|---|
| Server processing per demo request (full replay) | about 1 ms (0.7 ms observed for the 2-utterance step of one call) | `server_ms` in `/api/demo/call`, local uvicorn, Windows, Python 3.12 |
| Browser TTS time to first audio | 254 ms on one turn | `speechSynthesis` `speak()` → `onstart`, Electron/Chromium, Windows voices |
| Full offline eval suite | about 18 ms | `python -m evals.run` |
| pytest suite | about 0.6 s, 68 tests | local |

Bundled replay timings are in `public/recordings/`, with the conditions they were recorded
under.

## Proposed SLOs for a live deployment (targets, not measurements)

| SLI | Target |
|---|---|
| Caller stops speaking → first agent audio, p50 / p95 | ≤ 1.2 s / ≤ 2.0 s |
| Barge-in: caller speech → agent audio stops, p95 | ≤ 400 ms |
| Calls with disclosure played first | 100% |
| Account tool calls before verification that succeed | 0 |
| QA rubric mean score | ≥ 0.95, alert below 0.9 over 1 h |
| Availability of the call endpoint | 99.5% monthly |

Barge-in note: the original README claimed about 170 ms. That figure was never measured,
and the TTS chunk size (16384 bytes of 24 kHz 16-bit mono PCM) is about 341 ms of audio per
chunk. Cancellation now clears the browser queue immediately, so real barge-in latency is
dominated by STT end-of-utterance detection. It should be measured, not quoted.

## Cost

| Mode | Per-call model cost |
|---|---|
| Demo (deployed) | $0: no paid API calls; browser speech; scripted brain |
| Live (estimate) | About $0.05/min, from the original build's list-price estimate (Deepgram streaming STT, gpt-4o-mini, OpenAI TTS). A realtime speech-to-speech API was estimated at about $0.30/min. Not measured |

The trace panel shows token and cost figures for every model step. In demo mode they are
**simulated** (characters ÷ 4, priced at $0.15 / $0.60 per 1M input/output tokens) and
labelled as such. With the live brain the trace uses the provider's reported token usage.
