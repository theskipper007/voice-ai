# Wise Voice Support Agent

A real-time voice AI agent that handles customer support calls for Wise, answering **"Where is my money?"** FAQs about transfer statuses. Runs entirely in the browser — no phone number needed.

## Demo

Open `http://localhost:8000` → click **Start Call** → speak into your microphone.

**Try asking:**
- "Where is my money? I sent a transfer 3 days ago."
- "My transfer says complete but my friend hasn't received it."
- "What is a banking partner reference number?"

**Out-of-scope (triggers transfer):**
- "How do I change my account email?"
- "Can I get a Wise debit card?"

---

## Call Flow

```
                         ┌──────────────────────────────────────────────┐
                         │              Browser (index.html)            │
                         │                                              │
                         │  AudioWorklet ──► mic PCM 16kHz             │
                         │  Web Audio API ◄── speaker PCM 24kHz        │
                         └──────────┬───────────────▲───────────────────┘
                                    │               │
                              WebSocket         WebSocket
                           (binary audio)    (binary audio)
                                    │               │
                         ┌──────────▼───────────────┴───────────────────┐
                         │           FastAPI Server (main.py)           │
                         │                                              │
                         │  ┌─────────────────────────────────────────┐ │
                         │  │        4 Concurrent Async Tasks         │ │
                         │  │                                         │ │
                         │  │  forward_audio ──► Deepgram STT         │ │
                         │  │                        │                │ │
                         │  │              transcript result           │ │
                         │  │                        │                │ │
                         │  │  handle_transcripts ◄──┘                │ │
                         │  │       │          │                      │ │
                         │  │  barge-in?   speech_final?              │ │
                         │  │       │          │                      │ │
                         │  │  cancel TTS   GPT-4o-mini               │ │
                         │  │                  │                      │ │
                         │  │           response_queue                │ │
                         │  │                  │                      │ │
                         │  │  process_responses ◄─────┘              │ │
                         │  │       │                                 │ │
                         │  │   OpenAI TTS ──► audio chunks to browser│ │
                         │  │                                         │ │
                         │  │  silence_watchdog (nudge / disconnect)  │ │
                         │  └─────────────────────────────────────────┘ │
                         └──────────────────────────────────────────────┘
```

### Turn Sequence

```
1. Caller speaks        → Browser captures PCM via AudioWorklet
2. forward_audio        → Relays PCM chunks to Deepgram over WebSocket
3. Deepgram STT         → Returns interim + final transcript (~300ms)
4. handle_transcripts   → Accumulates text, sends to GPT-4o-mini on speech_final
5. GPT-4o-mini          → Returns response + tool calls (cite_faq / transfer_to_human)
6. process_responses    → Splits into sentences, streams each through OpenAI TTS
7. TTS                  → PCM audio sent to browser for playback
```

### Barge-in Flow

```
Caller speaks during TTS playback
       │
       ▼
handle_transcripts sees interim transcript
       │
       ▼
Sets barge_in_event → TTS loop breaks within ~170ms
       │
       ▼
Sends audio_clear → Browser flushes playback queue
       │
       ▼
Agent switches to listening mode
```

### Transfer Flow

```
Caller asks out-of-scope question
       │
       ▼
GPT-4o-mini calls transfer_to_human(reason="...")
       │
       ▼
Agent speaks goodbye message
       │
       ▼
Second LLM call generates handoff summary JSON:
  { caller_intent, conversation_summary, transfer_reason,
    action_needed, caller_sentiment }
       │
       ▼
Browser shows transfer modal with full context
```

---

## Architecture

| Component | Provider | Why |
|-----------|----------|-----|
| **STT** | Deepgram | Streaming WebSocket (~300ms). Whisper is batch-only (1-3s). Free $200 credit. |
| **LLM** | GPT-4o-mini | Fast (~500ms), cheap ($0.15/1M tokens), function calling for deflection. |
| **TTS** | OpenAI TTS-HD | Natural voice, streaming PCM, same API key as LLM. |
| **Server** | FastAPI | Native async + WebSocket. |
| **Frontend** | Vanilla HTML/JS | Zero build step. AudioWorklet for mic capture. |

### Why not OpenAI Realtime API?

- Less control over individual components
- Harder to debug (which stage failed?)
- ~$0.30/min vs ~$0.05/min with this modular approach
- Vendor lock-in: can't swap STT/TTS independently

---

## Features

### Barge-in (interruption handling)
When the caller speaks during agent playback, TTS stops within ~170ms. This works because `handle_transcripts` runs in a separate task from TTS — it's never blocked waiting for audio to finish.

### Silence timeout
A watchdog task monitors for inactivity:
- **30s silence** → gentle nudge
- **60s silence** → polite goodbye + auto-disconnect

### Sentence-level TTS streaming
LLM responses are split into sentences. Each sentence is sent to TTS immediately — the caller hears the first sentence while the rest are still being synthesized.

### FAQ citation
Every response includes references to which FAQ article(s) it drew from. The LLM calls a `cite_faq` tool; if it doesn't, citations are inferred from response keywords.

### Transfer to human
Out-of-scope questions trigger a `transfer_to_human` function tool call. The server generates a structured handoff summary (intent, conversation summary, sentiment) and shows it in a transfer modal.

### Custom vocabulary
Deepgram keyword boosting for domain terms: Wise, TransferWise, SWIFT, UTR, pacs.

### Error recovery
Each stage fails gracefully with spoken fallbacks — the caller never hears silence or sees a crash.

---

## Project Structure

```
voice-ai/
├── app/
│   ├── main.py              # WebSocket server, 4 concurrent tasks, barge-in, silence timeout
│   ├── llm.py               # GPT-4o-mini chat completion, transfer detection, FAQ citation
│   ├── stt.py               # Deepgram streaming STT with keyword boosting
│   ├── tts.py               # OpenAI TTS-HD streaming PCM
│   ├── config.py            # Environment settings via pydantic-settings
│   └── knowledge_base.py    # Wise FAQ content, system prompt, tool definitions
├── static/
│   └── index.html           # Browser UI with AudioWorklet, playback queue, transfer modal
├── Dockerfile               # Container deployment
├── Procfile                 # Railway/Render deployment
├── .env.example
├── .gitignore
├── requirements.txt
└── README.md
```

---

## Setup

### Prerequisites

- Python 3.11+
- [OpenAI API key](https://platform.openai.com/api-keys)
- [Deepgram API key](https://console.deepgram.com/) (free $200 credit)

### Install and run

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env    # add your API keys
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Open [http://localhost:8000](http://localhost:8000).

### Deploy (Railway)

1. Push to GitHub
2. [railway.com](https://railway.com) → New Project → Deploy from GitHub
3. Add `OPENAI_API_KEY` and `DEEPGRAM_API_KEY` as environment variables
4. Auto-deploys on push

---

## Cost per Call

| Component | Cost |
|-----------|------|
| Deepgram STT | ~$0.0043/min |
| GPT-4o-mini | ~$0.002/turn |
| OpenAI TTS-HD | ~$0.030/1K chars |
| **Typical 2-min call** | **~$0.08** |

---

## Extending

- **Swap TTS**: Replace `app/tts.py` with ElevenLabs for more natural voices
- **Add Twilio**: Connect phone calls via Twilio Media Streams to the same WebSocket
- **Add memory**: Store transfer IDs to look up real Wise API data
- **Multilingual**: Pass `language=` parameter to Deepgram (30+ languages)
