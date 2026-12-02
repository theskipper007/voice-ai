# ADR 0004: Deterministic QA rubric instead of an LLM judge

Status: accepted

## Context
Every call should be scored for compliance and quality. An LLM judge is flexible but
non-deterministic, costs money per call and is hard to audit.

## Decision
The QA agent (`tidewire/qa.py`) applies nine rule-based checks (disclosure first, identity
before data, no stored PII, routing, outcome, handoff completeness, injection refused,
grounded transfer mentions, concise turns). Each item records the evidence it used and can
be "not applicable".

## Consequences
- Same call, same score; scores run offline in CI and in the free demo.
- Reviewers can dispute a single line with its evidence.
- It cannot judge tone or helpfulness. An LLM judge can be added later as a separate,
  clearly labelled score; it should not replace these checks.
