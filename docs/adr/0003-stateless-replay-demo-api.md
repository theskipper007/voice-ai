# ADR 0003: Stateless, replay-based demo API

Status: accepted

## Context
The public demo runs on Vercel Functions. Instances are reused but not guaranteed, so
in-memory sessions are unreliable, and adding a database for a demo is overhead.

## Decision
The client posts the full utterance log each turn. The server rebuilds the call by replaying
it through the deterministic scripted agent and returns a snapshot. Input is capped (40
utterances, 500 characters each).

## Consequences
- No session store, nothing to expire, nothing persisted server-side.
- Verification cannot be forged by the client: it is derived from the utterances.
- Cost grows with call length (each turn replays all previous turns); at demo sizes a full
  replay takes about a millisecond on the server.
- Only works for a deterministic brain; the live brain uses the WebSocket path with an
  in-memory session instead.
