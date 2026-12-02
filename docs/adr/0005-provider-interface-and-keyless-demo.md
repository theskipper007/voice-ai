# ADR 0005: Provider interfaces with a keyless scripted default

Status: accepted

## Context
The public demo must not hold live API keys, and the test suite must run offline. The same
agent logic should still run against real models.

## Decision
All model, STT and TTS calls go through `Brain`, `SpeechToText` and `TextToSpeech`. The
default `FixtureBrain` follows the same rules as the live model and calls tools through the
same gated runtime. In demo mode the browser's Web Speech API handles speech. The live
providers are used only when both keys are present and `DEMO_MODE` is not `true`.
Unsupported input gets an honest "this demo supports these scenarios" reply.

## Consequences
- The deployed demo costs nothing per call and cannot leak or burn a key.
- The scripted agent only covers the listed scenarios; it is a stand-in for the model, not
  a claim about model quality. Live-model evals need keys and are not part of CI.
- Browser speech quality and STT availability vary (no speech recognition in Firefox or
  Safari; the UI falls back to typing).
