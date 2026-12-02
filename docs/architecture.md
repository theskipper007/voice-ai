# Architecture

Tidewire Voice is a voice support agent for Tidewire, a fictional money-transfer app. It has
one orchestrator (`CallSession`), three working agents and a human-handoff state, a gated
tool runtime, and two provider sets: scripted (demo, default) and live (Deepgram + OpenAI).

## C4 level 1: system context

```mermaid
C4Context
  title Tidewire Voice: system context
  Person(caller, "Caller", "Tidewire customer on a voice call (browser)")
  Person(agent, "Human support agent", "Takes over with a structured summary")
  System(tv, "Tidewire Voice", "Multi-agent voice support: triage, transfer status, disputes")
  System_Ext(stt, "Speech-to-text", "Browser Web Speech API (demo) or Deepgram (live)")
  System_Ext(llm, "LLM", "Scripted FixtureBrain (demo) or OpenAI chat completions (live)")
  System_Ext(tts, "Text-to-speech", "Browser speechSynthesis (demo) or OpenAI TTS (live)")
  System_Ext(core, "Tidewire account data", "Synthetic accounts and transfers in this repo")
  Rel(caller, tv, "Speaks / types")
  Rel(tv, stt, "Audio")
  Rel(tv, llm, "Redacted conversation + allowed tools")
  Rel(tv, tts, "Agent text")
  Rel(tv, core, "Gated tool calls")
  Rel(tv, agent, "Handoff summary, redacted transcript, audit log")
```

## C4 level 2: containers

```mermaid
C4Container
  title Tidewire Voice: containers
  Person(caller, "Caller")
  Container(ui, "Browser client", "HTML/JS, Web Speech API", "Call controls, scenarios, transcript, trace, QA, audit, evals, replay")
  Container(api, "FastAPI app", "Python 3.12, one Vercel Function", "POST /api/demo/call (stateless replay), /api/evals, /api/config, WS /ws/audio (live only)")
  Container(core, "tidewire package", "Pure Python", "CallSession, agents, ToolRunner, guardrail, redaction, audit, QA, handoff")
  Container(evals, "evals package", "Pure Python + pytest", "Simulated callers, golden scenarios, trajectory scoring")
  System_Ext(live, "Live providers", "Deepgram STT, OpenAI LLM + TTS")
  Rel(caller, ui, "Uses")
  Rel(ui, api, "JSON over HTTPS; PCM over WebSocket in live mode")
  Rel(api, core, "In-process calls")
  Rel(api, evals, "Runs suite on request")
  Rel(core, live, "Only when keys set and DEMO_MODE != true")
```

## C4 level 3: components inside a call

```mermaid
flowchart LR
  U[Caller utterance] --> R1[Redact + store turn]
  R1 --> G{Input guardrail}
  G -- flagged --> REF[Refuse; 2nd attempt escalates to human]
  G -- clean --> B[Current agent's Brain<br/>Fixture or LiveOpenAI]
  B -- ctx.call_tool --> TR[ToolRunner]
  TR --> P{Agent allow-list?}
  P -- no --> D1[deny: not_permitted]
  P -- yes --> I{requires_identity<br/>and not verified?}
  I -- yes --> D2[deny: identity_required]
  I -- no --> O{owns the transfer?}
  O -- no --> D3[deny: not_owner]
  O -- yes --> T[Tool runs on synthetic data]
  TR --> AU[(Hash-chained audit log)]
  TR --> TC[(Trace spans)]
  B --> RT{route_to?}
  RT -- yes --> B2[Specialist answers same turn]
  B --> H{handoff / end?}
  H --> HS[Handoff summary from session state]
  H --> QA[QA agent rubric]
```

## Agents and tool permissions

| Agent | Role | Tools |
|---|---|---|
| Triage | Greets, plays consent line, routes | `route_to`, `handoff_to_human`, `end_call` |
| Transfer status | OTP, then status, ETA, partner reference | `send_otp`, `verify_otp`, `get_transfer_status`, `list_recent_transfers`, `get_partner_reference`, `search_faq`, `route_to`, `handoff_to_human`, `end_call` |
| Disputes | OTP, then opens a card-payment dispute | `send_otp`, `verify_otp`, `list_recent_transfers`, `get_transfer_status`, `open_dispute`, `search_faq`, `handoff_to_human`, `end_call` |
| Human | Terminal state | none |

`issue_refund` exists in the registry and is held by no agent, so the permission layer has a
high-risk tool to refuse; tests prove a fully compromised brain cannot call it.

## Demo mode request flow

The browser keeps the utterance log. Each turn it posts the whole log to `/api/demo/call`;
the server replays it through the deterministic `FixtureBrain` and returns a snapshot
(redacted turns, trace, audit, identity state, QA, handoff summary). No session store is
needed, so it runs on serverless instances, and the client cannot forge "verified" because
verification is recomputed from what the caller said. See ADR 0003.

## Live mode

`/ws/audio` keeps the original four-task design (transcript handling with barge-in,
response playback, audio forwarding, silence watchdog) but delegates every turn to the same
`CallSession` with `LiveOpenAIBrain`. A test drives this exact task graph with fixture STT
and TTS, offline.
