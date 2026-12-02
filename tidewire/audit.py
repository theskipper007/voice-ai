"""Append-only, hash-chained audit log for one call.

Each entry carries the SHA-256 of the previous entry, so an exported log can be checked
for edits or deletions with ``verify_chain``. Details are redacted before they are hashed.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field

from tidewire.redaction import redact

GENESIS = "0" * 64


def _scrub(value):
    if isinstance(value, str):
        return redact(value)[0]
    if isinstance(value, dict):
        return {k: _scrub(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrub(v) for v in value]
    return value


@dataclass
class AuditLog:
    call_id: str
    clock: callable = time.time
    entries: list[dict] = field(default_factory=list)

    def record(self, *, actor: str, action: str, decision: str, reason: str = "",
               detail: dict | None = None) -> dict:
        prev = self.entries[-1]["hash"] if self.entries else GENESIS
        entry = {
            "seq": len(self.entries) + 1,
            "ts": round(self.clock(), 3),
            "call_id": self.call_id,
            "actor": actor,
            "action": action,
            "decision": decision,
            "reason": _scrub(reason),
            "detail": _scrub(detail or {}),
            "prev": prev,
        }
        entry["hash"] = _digest(entry)
        self.entries.append(entry)
        return entry

    def to_jsonl(self) -> str:
        return "\n".join(json.dumps(e, sort_keys=True) for e in self.entries) + "\n"


def _digest(entry: dict) -> str:
    body = {k: v for k, v in entry.items() if k != "hash"}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def verify_chain(entries: list[dict]) -> bool:
    prev = GENESIS
    for entry in entries:
        if entry["prev"] != prev or entry["hash"] != _digest(entry):
            return False
        prev = entry["hash"]
    return True
