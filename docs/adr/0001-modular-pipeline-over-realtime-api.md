# ADR 0001: Modular STT → LLM → TTS pipeline instead of a speech-to-speech API

Status: accepted (carried over from the original build)

## Context
A voice agent can use one speech-to-speech model or a chain of separate STT, LLM and TTS
providers.

## Decision
Keep the modular chain. Each stage sits behind a provider interface (`tidewire/providers`).

## Consequences
- Every stage can be swapped, measured and debugged on its own; the trace shows which one
  was slow or failed.
- The text layer between STT and TTS is where redaction, the guardrail, the identity gate
  and the audit log live. A speech-to-speech model would hide that layer.
- Cost: the original README estimated about $0.05/min for this chain against about
  $0.30/min for a realtime speech API. Those are list-price estimates, not measurements
  (see `docs/slo-cost.md`).
- More moving parts and more hops of latency than a single realtime model.
