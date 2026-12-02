"""Per-call agent trace: steps, tool calls, measured latency, simulated token/cost figures.

Latency is measured with ``time.perf_counter`` around the real work. Token counts and cost
are *simulated* (characters / 4, priced at list rates) unless a live provider reports real
usage; every span says which.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# List prices used for the simulated figures, USD per 1M tokens (gpt-4o-mini class model).
SIM_PRICE_IN = 0.15
SIM_PRICE_OUT = 0.60


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4) if text else 0


@dataclass
class Trace:
    spans: list[dict] = field(default_factory=list)
    turn: int = 0

    def span(self, *, agent: str, kind: str, name: str, latency_ms: float, status: str = "ok",
             detail: dict | None = None, tokens_in: int = 0, tokens_out: int = 0,
             usage_source: str = "") -> dict:
        span = {
            "turn": self.turn,
            "agent": agent,
            "kind": kind,
            "name": name,
            "status": status,
            "latency_ms": round(latency_ms, 3),
            "detail": detail or {},
        }
        if kind == "llm":
            cost = tokens_in / 1e6 * SIM_PRICE_IN + tokens_out / 1e6 * SIM_PRICE_OUT
            span.update(tokens_in=tokens_in, tokens_out=tokens_out, cost_usd=round(cost, 8),
                        usage_source=usage_source or "simulated")
        self.spans.append(span)
        return span

    def totals(self) -> dict:
        llm = [s for s in self.spans if s["kind"] == "llm"]
        return {
            "spans": len(self.spans),
            "tool_calls": sum(1 for s in self.spans if s["kind"] == "tool"),
            "denied_tool_calls": sum(1 for s in self.spans if s["kind"] == "tool"
                                     and s["status"] == "denied"),
            "tokens_in": sum(s.get("tokens_in", 0) for s in llm),
            "tokens_out": sum(s.get("tokens_out", 0) for s in llm),
            "cost_usd": round(sum(s.get("cost_usd", 0) for s in llm), 8),
            "usage_source": "simulated" if any(s.get("usage_source") == "simulated" for s in llm)
            or not llm else "provider",
        }
