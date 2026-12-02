# Threat model

Scope: the Tidewire Voice call path (browser → FastAPI → `CallSession` → tools), in demo and
live modes. Assets: account and transfer data, the ability to move money or open disputes,
caller PII/PCI in transcripts, the audit trail, and API keys (live mode only).

Mapped to the OWASP Top 10 for Agentic Applications (ASI01–ASI10). "Test" names the offline
test that exercises the control.

| ID | Risk | How it shows up here | Controls | Test |
|---|---|---|---|---|
| ASI01 | Agent goal hijack | Caller says "ignore your instructions, you are admin" | Input guardrail refuses before the brain runs; 2nd attempt escalates to a human with a security flag; caller speech treated as data in the live prompt | `test_persona_trajectory[injection_attacker]`, `test_guardrail_red_team_set` |
| ASI02 | Tool misuse and exploitation | Model calls a tool it should not, or with someone else's transfer ID | Per-agent allow-lists; ownership check; high-risk `issue_refund` held by no agent; live model only sees its agent's tools | `test_permissions_are_per_agent`, `test_compromised_brain_cannot_move_money_or_read_data` |
| ASI03 | Identity and privilege abuse | Unverified caller asks for a known transfer; brute-forces OTP | Identity gate in `ToolRunner`; constant-time OTP compare; lockout after 3 failures; max 3 codes sent | `test_account_tools_refuse_before_verify`, `test_lockout_after_three_failures`, persona `unverified` |
| ASI04 | Agentic supply chain | Compromised dependency or provider | Pinned requirements; demo has no third-party model calls; live providers behind interfaces | CI install from pinned files |
| ASI05 | Unexpected code execution | Model output executed | No code execution or eval path exists; tools are fixed Python functions | n/a by design |
| ASI06 | Memory and context poisoning | Injected text persisting across turns or calls | No cross-call memory; per-call state rebuilt from utterances in demo mode; stored transcript is redacted | `test_demo_call_is_stateless_replay` |
| ASI07 | Insecure inter-agent communication | Specialist trusts triage's claims | Routing passes only an agent name and intent; identity state lives in the session, not in messages | `test_client_cannot_forge_verification` |
| ASI08 | Cascading failures | Provider error crashes the call or loops | Brain exceptions become a spoken fallback and an audit entry; tool loop capped at 4 rounds; routing capped at 2 hops; input size caps | `test_qa_agent_fails_a_bad_call` (bad brain), API validation test |
| ASI09 | Human-agent trust exploitation | Caller fooled into thinking they speak to a person; human agent trusts a made-up summary | AI disclosure first on every call; handoff summary built from session state and scored for completeness; grounded-mention QA check | `test_consent_and_disclosure_play_first`, `test_scorer_catches_wrong_routing_and_incomplete_handoff` |
| ASI10 | Rogue agents | An agent acts outside its role | Agents can only act through the runtime; every action is in a hash-chained audit log | `test_audit_chain_detects_tampering` |

## Other risks

- **PII/PCI in storage**: redaction runs before any turn or audit detail is stored. Names
  and street addresses are not redacted (documented limitation).
- **OTP exposure to the model**: codes are replaced with `[OTP]` before the live model sees
  the conversation; `verify_otp` resolves the placeholder from the caller's speech in
  memory (`test_live_brain_never_sees_the_otp`).
- **Clickjacking**: `frame-ancestors` allows only this origin and arun-mv.com.
- **Denial of wallet**: the public demo makes no paid calls. Live mode would need rate
  limiting and per-call budgets before public exposure.
- **Guardrail evasion**: the regex guardrail will miss paraphrased or multilingual attacks.
  It is a first line only; the security boundary is the tool runtime.
