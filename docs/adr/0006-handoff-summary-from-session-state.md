# ADR 0006: Build the handoff summary from session state

Status: accepted

## Context
The original build asked the LLM to summarise the transcript for the human agent. A model
summary can omit or invent facts, and it costs a second call at the worst moment.

## Decision
`tidewire/handoff.py` builds the summary from what actually happened: identity status,
masked account, transfers looked up, successful tool actions, handoff reason, routing path,
sentiment from caller wording, and a transcript reference. Completeness is scored against
the trajectory (every transfer looked up must appear, identity status must match).

## Consequences
- Every field is traceable; completeness is testable offline.
- Less fluent than a model-written paragraph; a live model could add a free-text note later.
