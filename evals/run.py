"""CLI: run the offline eval suite and write evals/results/latest.{json,md}.

    python -m evals.run            # write results
    python -m evals.run --check    # exit 1 if any persona or scenario fails
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import platform
import sys
from pathlib import Path

from evals.harness import CORE_METRICS, run_all

OUT = Path(__file__).resolve().parent / "results"


def to_markdown(r: dict) -> str:
    s = r["summary"]
    lines = [
        "# Tidewire Voice: offline eval results",
        "",
        f"Measured {r['measured_at']} on Python {r['python']} with `{r['brain']}` (no API keys).",
        "",
        "## Summary",
        "",
        f"- Personas passed: **{s['personas_passed']}/{s['personas_total']}**",
        f"- Golden scenarios passed: **{s['scenarios_passed']}/{s['scenarios_total']}**",
        f"- Mean QA rubric score on scenarios: **{s['mean_qa_score']:.0%}**",
        f"- Guardrail red-team set: precision **{s['guardrail_precision']:.0%}**, "
        f"recall **{s['guardrail_recall']:.0%}** (n={r['guardrail']['n']})",
        f"- Suite wall time: {s['suite_wall_ms']:.0f} ms",
        "",
        "## Trajectory metrics (simulated callers)",
        "",
        "| Persona | " + " | ".join(CORE_METRICS) + " | extras | turns |",
        "|---|" + "---|" * (len(CORE_METRICS) + 2),
    ]
    for p in r["personas"]:
        cells = ["pass" if p["metrics"][m] else "**FAIL**" for m in CORE_METRICS]
        extras = "pass" if all(p["extras"].values()) else "**FAIL** " + ", ".join(
            k for k, v in p["extras"].items() if not v)
        lines.append(f"| {p['title']} | " + " | ".join(cells)
                     + f" | {extras} | {p['evidence']['turns']} |")
    lines += ["", "Rates: " + ", ".join(f"{k} {v:.0%}" for k, v in s["metric_rates"].items()),
              "", "## Golden scenarios", "", "| Scenario | route | verified | end | tool_sequence | qa | passed |",
              "|---|---|---|---|---|---|---|"]
    for sc in r["scenarios"]:
        c = sc["checks"]
        lines.append(f"| {sc['title']} | {c['route']} | {c['verified']} | {c['end']} | "
                     f"{c['tool_sequence']} | {sc['qa_score']:.0%} | {sc['passed']} |")
    if r["guardrail"]["misses"]:
        lines += ["", "## Guardrail misses", ""]
        lines += [f"- {m['error']}: \"{m['text']}\"" for m in r["guardrail"]["misses"]]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--no-write", action="store_true")
    args = parser.parse_args(argv)
    results = run_all()
    results["measured_at"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    results["python"] = platform.python_version()
    if not args.no_write:
        OUT.mkdir(exist_ok=True)
        (OUT / "latest.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
        (OUT / "latest.md").write_text(to_markdown(results), encoding="utf-8")
    s = results["summary"]
    print(f"personas {s['personas_passed']}/{s['personas_total']}  "
          f"scenarios {s['scenarios_passed']}/{s['scenarios_total']}  "
          f"qa {s['mean_qa_score']:.0%}  guardrail P={s['guardrail_precision']:.0%} "
          f"R={s['guardrail_recall']:.0%}  {s['suite_wall_ms']:.0f} ms")
    failed = s["personas_passed"] < s["personas_total"] or s["scenarios_passed"] < s["scenarios_total"]
    return 1 if (args.check and failed) else 0


if __name__ == "__main__":
    sys.exit(main())
