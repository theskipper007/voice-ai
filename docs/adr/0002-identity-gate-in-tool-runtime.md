# ADR 0002: Enforce identity and permissions in the tool runtime, not the prompt

Status: accepted

## Context
Account data must not be released before the caller is verified, and each agent should only
reach the tools its job needs. Prompt instructions alone can be talked around.

## Decision
`ToolRunner.call` checks, on every call: the agent's allow-list, then `requires_identity`
against a successful `verify_otp` in this call, then ownership of the transfer. OTP checks
use constant-time comparison and lock after three failures. The live model is only shown
its agent's tools, and one-time codes are replaced with `[OTP]` before reaching it.

## Consequences
- A jailbroken model can at most produce bad words, not bad actions; tests run a
  "compromised brain" that tries every tool and confirm nothing succeeds.
- Denials are visible in the trace and the audit log, which makes the control auditable.
- Agents must be designed to ask for verification rather than relying on the model to
  remember to.
