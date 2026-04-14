# Wise Voice Support Agent

A real-time voice AI agent that handles customer support calls for Wise, answering **"Where is my money?"** FAQs about transfer statuses. Runs entirely in the browser — no phone number needed.

## Demo

Open `http://localhost:8000` → click **Start Call** → speak into your microphone.

**Try asking:**
- "Where is my money? I sent a transfer 3 days ago."
- "My transfer says complete but my friend hasn't received it."
- "What is a banking partner reference number?"

**Try an out-of-scope question:**
- "How do I change my account email?" → Agent deflects and ends the call.

---

## Architecture

```
  Browser (mic + speaker)
      │             ▲
      │ PCM 16kHz   │ PCM 24kHz
      ▼             │
  ┌────────────────────────────┐
  │   FastAPI WebSocket Server │
  │                            │
  │  ┌─── Deepgram STT ◄──┐   │   Real-time speech transcription
  │  │                     │   │
  │  │  transcript ready   │   │
  │  ▼                     │   │
  │  OpenAI GPT-4o-mini    │   │   Intent detection + response
  │  │                     │   │
  │  │  response text      │   │
  │  ▼                     │   │
  │  OpenAI TTS-HD ───────►│   │   Natural voice synthesis
  └────────────────────────────┘
```

### Why this stack?

| Component | Provider | Why |
|-----------|----------|-----|
| **Speech-to-Text** | Deepgram | Streaming WebSocket (real-time, ~300ms). Whisper is batch-only and adds 1–3s latency. Free $200 credit. |
| **LLM** | OpenAI GPT-4o-mini | Fast (~500ms first token), cheap ($0.15/1M tokens), supports function calling for structured deflection. |
| **Text-to-Speech** | OpenAI TTS-HD | Higher fidelity than tts-1, natural voices, streaming support, same API key as the LLM. |
| **Server** | FastAPI | Native async + WebSocket support; lightweight. |
| **Frontend** | Vanilla HTML/JS | Zero build step. AudioWorklet for real-time mic capture. |

### Why not OpenAI Realtime API?

The OpenAI Realtime API bundles STT + LLM + TTS into one WebSocket, which sounds convenient. However:
- **Less control**: You can't swap individual components (e.g., use Deepgram for better STT accuracy).
- **Debugging**: When something sounds wrong, it's hard to tell which stage failed.
- **Cost**: ~$0.30/min vs ~$0.05/min with this modular approach.
- **Vendor lock-in**: This architecture lets you swap any component independently.

---

## Features

### 1. Streaming sentence-level TTS

**Problem**: Waiting for the full LLM response before starting TTS adds ~1s of dead air.

**Solution**: The LLM response is split into sentences. Each sentence is sent to TTS immediately while the LLM may still be generating the rest. The caller hears the first sentence ~500ms–1s sooner.

```
LLM generates: "Got it, you're waiting on a transfer."  → TTS starts immediately
LLM still generating: "The most common reason is..."    → TTS queued next
```

**Implementation**: `_split_sentences()` in `main.py` splits on `.!?` boundaries. Short responses (< 100 chars) are sent as-is to avoid overhead.

---

### 2. Custom vocabulary / hotwords

**Problem**: General-purpose STT models mishear domain-specific terms. "Wise" sounds like "wise" (adjective) or "why's". "UTR" and "pacs" are not in common dictionaries.

**Solution**: Deepgram's `keywords` parameter boosts recognition of specific terms:

| Keyword | Boost | Why |
|---------|-------|-----|
| `Wise` | 2.0 | Company name — must be recognised reliably |
| `UTR` | 2.0 | Unique Transaction Reference (India-specific jargon) |
| `SWIFT` | 1.5 | Payment network, easily confused with "swift" |
| `TransferWise` | 1.0 | Old company name callers may still use |
| `pacs` | 1.5 | SWIFT message format (pacs.008) |

Also enabled `smart_format=true` for automatic formatting of numbers, dates, and currency amounts.

**Implementation**: `KEYWORDS` list in `stt.py`, passed as query parameters to Deepgram.

---

### 3. Barge-in / interruption handling

**Problem**: If the caller speaks while the agent is talking, the agent audio keeps playing over them — feels robotic and frustrating.

**Solution**: When Deepgram detects voice activity (even an interim transcript) while the agent is speaking:

1. Server sets `barge_in_event` → TTS streaming loop breaks immediately
2. Server sends `{"type": "audio_clear"}` to the browser
3. Browser calls `flushPlayback()` → stops all active `AudioBufferSourceNode`s and clears the queue
4. Server switches to listening mode

The caller can interrupt mid-sentence and the agent stops within ~100ms.

**Implementation**: `barge_in_event` (asyncio.Event) in `main.py`, `audio_clear` handler + `activeSources` tracking in `index.html`.

---

### 4. Silence timeout

**Problem**: If the caller walks away, puts the phone down, or gets distracted, the call hangs open indefinitely — wasting resources and looking broken.

**Solution**: A `silence_watchdog()` task runs alongside the audio relay:

| Elapsed silence | Action |
|----------------|--------|
| 15 seconds | Gentle nudge: "Are you still there? I'm here if you have any questions." |
| 30 seconds | Polite goodbye + auto-disconnect |

The timer resets every time Deepgram detects speech, and pauses while the agent is speaking (so the agent's own audio doesn't count as silence).

**Implementation**: `silence_watchdog()` coroutine in `main.py`, checks `last_speech_time` every 2 seconds.

---

### 5. Per-stage latency logging

**Problem**: "It feels slow" isn't actionable. You need to know *which stage* is slow — STT, LLM, or TTS.

**Solution**: Every stage logs its latency:

```
2024-01-15 10:30:01 INFO  Caller: Where is my transfer?
2024-01-15 10:30:01 INFO  LLM response (487ms): Got it, you're waiting on a transfer...
2024-01-15 10:30:02 INFO  TTS first-chunk (192ms): Got it, you're waiting on a...
2024-01-15 10:30:03 INFO  Turn complete — LLM: 487ms | Total: 1340ms | Transfer: False
```

This tells you:
- **LLM latency**: Time from sending the request to receiving the full response
- **TTS first-chunk**: Time until the first audio bytes are ready to play
- **Total turn time**: End-to-end from caller finishing speaking to agent finishing speaking

**Implementation**: `time.monotonic()` timestamps in `llm.py`, `tts.py`, and `main.py`.

---

### 6. Error recovery

**Problem**: API calls can fail (rate limits, network issues, timeouts). A crash mid-call is the worst user experience.

**Solution**: Each stage fails gracefully:

| Stage | Failure mode | Recovery |
|-------|-------------|----------|
| **STT** (Deepgram) | WebSocket disconnects | Connection close is logged; call ends cleanly |
| **LLM** (OpenAI) | API error / timeout | Returns: "I'm having a bit of trouble on my end. Could you repeat that?" |
| **TTS** (OpenAI) | API error | Silently skipped — text transcript is still shown in the UI |
| **STT low confidence** | Confidence < 0.4 | Returns: "Sorry, I didn't quite catch that. Could you say that again?" instead of sending garbled text to the LLM |

The caller never hears silence or sees a crash — every failure has a spoken fallback.

**Implementation**: `try/except` blocks in `llm.py:get_response()`, `tts.py:synthesize()`, and confidence check in `main.py:handle_transcripts()`.

---

### 7. Disambiguation

**Problem**: Callers often say vague things like "where's my money?" or "it's not working". Guessing what they mean leads to wrong answers and frustration.

**Solution**: The system prompt instructs the agent to ask ONE clarifying question when the intent is ambiguous:

```
Caller: "Where's my money?"
Agent:  "Got it, let me help. Do you see the transfer in your Wise account,
         or has it disappeared completely?"

Caller: "It's not working."
Agent:  "I hear you. When you say it's not working, do you mean the transfer
         is stuck, or it says complete but hasn't arrived?"
```

A short clarifying question is always better than a wrong answer — especially on a voice call where the caller can't scan a long response.

**Implementation**: Rule 7 in the system prompt in `knowledge_base.py`.

---

### 8. Conversational voice prompt

**Problem**: LLMs default to formal, text-like responses — bullet points, markdown, numbered lists. These sound terrible when spoken aloud.

**Solution**: The system prompt enforces natural spoken patterns:

- Contractions: "I'm", "you'll", "it's" (never "I am", "you will", "it is")
- Fillers: "Let me see...", "Right, so...", "Got it..."
- Empathy first: "I totally understand that's frustrating."
- Max 1–2 sentences per response
- No markdown, no lists, no formatting of any kind
- Varied phrasing — never repeat the same deflection message twice

**Implementation**: Rules 3, 4, and 8 in the system prompt in `knowledge_base.py`.

---

## Key design decisions

### Tool-based deflection (not prompt-only)

Instead of relying on the LLM's text output to detect "I'm transferring you" (unreliable, requires parsing), we define a `transfer_to_human` **function tool**. The model calls it when it detects an out-of-scope question, giving the server **deterministic control** over the hang-up flow.

```
Caller: "How do I change my password?"
  → LLM detects out-of-scope
  → Calls transfer_to_human(reason="password change request")
  → Server: delivers goodbye audio, then ends session
```

### FAQ as system prompt (not RAG)

With only 6 FAQ articles (~2,000 tokens), the full knowledge base fits in the system prompt. RAG would add complexity (vector DB, chunking, relevance thresholds) with no benefit at this scale.

### AudioWorklet for mic capture

The browser captures audio using an AudioWorklet processor (runs on a separate audio thread). This avoids the deprecated ScriptProcessorNode and ensures no audio frames are dropped, even under CPU load.

---

## Project structure

```
voice-ai/
├── app/
│   ├── main.py              # FastAPI — WebSocket bridge, barge-in, silence timeout
│   ├── config.py            # Environment variable configuration
│   ├── knowledge_base.py    # Wise FAQ content + system prompt + tool definition
│   ├── stt.py               # Deepgram streaming STT + hotwords
│   ├── llm.py               # OpenAI chat completion + streaming + error recovery
│   └── tts.py               # OpenAI TTS-HD streaming + latency logging
├── static/
│   └── index.html           # Browser UI — AudioWorklet mic, playback queue, barge-in
├── .env.example
├── .gitignore
├── requirements.txt
└── README.md
```

Each file has a single responsibility and a module docstring explaining **what** it does and **why** it was designed that way.

---

## Setup

### Prerequisites

- Python 3.11+
- An [OpenAI API key](https://platform.openai.com/api-keys)
- A [Deepgram API key](https://console.deepgram.com/) (free $200 credit, no card required)

### 1. Install dependencies

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Configure environment

```bash
cp .env.example .env
# Add your API keys to .env
```

### 3. Run

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Open [http://localhost:8000](http://localhost:8000) in your browser.

---

## How the deflection works

```
1. Caller asks something outside "Where is my money?" scope
2. LLM recognises it's out-of-scope
3. LLM calls transfer_to_human(reason="...")  ← function tool, not free text
4. LLM generates a natural goodbye message (never the same twice)
5. Server streams the goodbye audio to the caller
6. Server waits 1.5s so the caller hears the message
7. Server sends {"type": "call_ended"} → browser closes the session
8. Any further caller speech (e.g., "okay") is ignored — no duplicate response
```

---

## Cost per call

| Component | Cost |
|-----------|------|
| Deepgram STT | ~$0.0043/min |
| GPT-4o-mini | ~$0.002 per turn (avg 500 tokens) |
| OpenAI TTS-HD | ~$0.030/1K chars |
| **Typical 2-min call** | **~$0.08** |

---

## Extending this

- **Swap TTS to ElevenLabs**: Replace `app/tts.py` for even more natural-sounding voices.
- **Add Twilio**: Add a `/incoming-call` endpoint that returns TwiML to connect Twilio Media Streams to the same WebSocket pipeline.
- **Add memory**: Store transfer IDs in the conversation to look up real Wise API data.
- **Add analytics**: Log call transcripts and deflection reasons to a database.
- **Multilingual support**: Deepgram supports 30+ languages — pass `language=` parameter in STT config.
