# Compliance mapping

This maps what the code does to the frameworks a real deployment would answer to. It is an
engineering mapping, not legal advice, and the demo itself processes only synthetic data.

## EU AI Act

| Obligation | Implementation |
|---|---|
| Art. 50(1) transparency: people must be told they are interacting with an AI | `CONSENT_LINE` plays first on every call (`tidewire/copy.py`); QA item `disclosure_first`; audit entry `consent_and_ai_disclosure` |
| Risk classification | Customer-support assistant with human handoff; not a listed Annex III high-risk use as built (no creditworthiness or access-to-service decisions). Disputes are opened, not decided |
| Human oversight (good practice; mandatory for high-risk) | Handoff on request, on failed verification, on fraud and on repeated injection, with a structured summary |
| Record keeping / logging | Hash-chained audit log per call with export (`/api/demo/audit.jsonl`) |

## ISO/IEC 42001 (AI management system)

| Clause area | Evidence in repo |
|---|---|
| AI policy and objectives (5, 6) | System card scope and intended behaviour |
| Risk assessment and treatment (6.1, 8.2–8.3) | `docs/threat-model.md` |
| AI system impact assessment (6.1.4, 8.4) | System card limitations and data handling |
| Operational controls (8) | Identity gate, guardrail, redaction, QA rubric |
| Performance evaluation (9) | Offline eval suite in CI, `evals/results/latest.md` |
| Documented decisions | `docs/adr/` |

## NIST AI RMF 1.0

| Function | What we do |
|---|---|
| Govern | ADRs, system card, threat model kept with the code |
| Map | Scope limited to three scenarios; out-of-scope reply instead of guessing |
| Measure | Trajectory metrics, golden scenarios, guardrail precision/recall, per-call QA |
| Manage | Runtime controls, handoff paths, audit log, CI gate (`evals.run --check`) |

## Privacy and payments

**UK GDPR / EU GDPR**
- Lawful basis and transparency: recording notice in the opening line. A real deployment
  needs a privacy notice link and a non-recorded path.
- Data minimisation: raw speech is held only in memory for the call; storage is redacted.
- Processors: in live mode, OpenAI and Deepgram receive audio or redacted text. Each needs a
  DPA, a recorded transfer mechanism and a retention setting.
- Rights requests: transcripts are keyed by `call_id`; a real deployment needs search and
  deletion by customer.

**PCI DSS v4.0**
- Card numbers (Luhn-checked) and CVVs are redacted before storage (Req. 3: no storage of
  sensitive authentication data; PAN unreadable). Audio itself is not stored by this app.
- The agent never asks for card details. A real deployment taking payments by voice would
  need pause-and-resume or DTMF masking so card data never reaches STT.

**Call recording consent**
Two-party consent rules (for example several US states) are met by the opening notice plus
"if you're happy to continue". A production system should also offer a human, unrecorded
alternative.

## Gaps before production
Names and addresses are not redacted; there is no retention schedule or deletion API; live
mode lacks rate limits and per-call cost caps; the guardrail is English-only.
