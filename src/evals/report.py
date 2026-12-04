"""Turns eval JSONL into the results tables for the README.

    python -m evals.report runs/eval-20261219-093000.jsonl > results/summary.md

Runs flagged by the leak check are excluded from every accuracy number and counted separately.
Windows the harness skipped because span metrics went stale are listed after the tables.
"""

from __future__ import annotations

import argparse
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any

from triage import tracelog
from triage.services import FAULT_TYPES


def _pct(numerator: int, denominator: int) -> str:
    return f"{100 * numerator / denominator:.0f}% ({numerator}/{denominator})" if denominator else "n/a"


def _quantile(values: list[float], q: float) -> float:
    if not values:
        return float("nan")
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(q * len(ordered)))]


def summarize(records: list[dict[str, Any]],
              skipped: list[dict[str, Any]] | None = None) -> str:
    by_setup: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in records:
        by_setup[r["setup"]].append(r)

    lines = [
        (
            "| Setup | Root cause | Fault type | False alarms | Median s | p90 s | Tool calls | "
            "Cost / run | Failed runs | Leak-invalid |"
        ),
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    per_type: dict[str, dict[str, tuple[int, int]]] = {}
    for setup, runs in by_setup.items():
        valid = [r for r in runs if not r.get("leaks")]
        faults = [r for r in valid if not r["control"]]
        controls = [r for r in valid if r["control"]]
        latencies = [r.get("latency_s", 0.0) for r in valid]
        costs = [r["cost_usd"] for r in valid if r.get("cost_usd") is not None]
        tool_calls = [len(r.get("tool_calls") or []) for r in valid]
        failed = sum(1 for r in valid if r.get("status") != "diagnosed")
        cost = f"${statistics.mean(costs):.4f}" if costs else "n/a"
        lines.append(
            f"| {setup} "
            f"| {_pct(sum(r['grade']['service_correct'] for r in faults), len(faults))} "
            f"| {_pct(sum(r['grade']['fault_type_correct'] for r in faults), len(faults))} "
            f"| {_pct(sum(r['grade']['false_alarm'] for r in controls), len(controls))} "
            f"| {statistics.median(latencies) if latencies else float('nan'):.1f} "
            f"| {_quantile(latencies, 0.9):.1f} "
            f"| {statistics.mean(tool_calls) if tool_calls else 0:.1f} "
            f"| {cost} | {failed} | {len(runs) - len(valid)} |"
        )
        counts: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        for r in faults:
            counts[r["expected_fault_type"]][0] += int(r["grade"]["service_correct"])
            counts[r["expected_fault_type"]][1] += 1
        per_type[setup] = {k: (v[0], v[1]) for k, v in counts.items()}

    types = [t for t in FAULT_TYPES if t != "none" and any(t in p for p in per_type.values())]
    lines += ["", "Root-cause accuracy by fault type", "",
              "| Setup | " + " | ".join(types) + " |",
              "|---|" + "---|" * len(types)]
    for setup, counts in per_type.items():
        cells = [_pct(*counts[t]) if t in counts else "n/a" for t in types]
        lines.append(f"| {setup} | " + " | ".join(cells) + " |")
    if skipped:
        names = ", ".join(r["scenario"] for r in skipped)
        lines += ["", f"Windows skipped because span metrics went stale before the alert: "
                      f"{len(skipped)} ({names})"]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Summarize eval runs as Markdown tables.")
    parser.add_argument("files", nargs="+", type=Path, help="eval JSONL files")
    args = parser.parse_args(argv)
    rows = [r for f in args.files for r in tracelog.read(f)]
    records = [r for r in rows if r.get("kind") == "eval"]
    skipped = [r for r in rows if r.get("kind") == "skipped_window"]
    if not records:
        print("no eval records found")
        return 1
    print(summarize(records, skipped), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
