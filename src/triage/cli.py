"""Command line: triage "checkout error rate above 5% for 5 minutes"."""

from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from pathlib import Path

from triage import tracelog
from triage.agent import Agent, RunResult
from triage.backends import BackendError
from triage.config import Settings
from triage.llm import make_client, model_id
from triage.tools import Toolbox


def build_agent(settings: Settings) -> Agent:
    toolbox = Toolbox.from_settings(settings)
    try:
        catalog = toolbox.prometheus.metric_catalog()
    except BackendError:
        catalog = None  # the agent still works from the span metrics it is told about
    return Agent(make_client(settings), toolbox, settings, model_id(settings), catalog)


def _print_result(result: RunResult) -> None:
    print(f"\nstatus: {result.status}   rounds: {result.rounds}   tool calls: {len(result.tool_calls)}")
    cost = f"${result.cost_usd:.4f}" if result.cost_usd is not None else "unknown (no price entry)"
    print(f"latency: {result.latency_s:.1f}s   cost: {cost}   tokens: {result.usage.as_dict()}")
    if result.error:
        print(f"error: {result.error}")
    d = result.diagnosis
    if d:
        print(f"\nroot cause: {d.root_cause_service} ({d.fault_type}, {d.confidence} confidence)")
        print(f"summary:    {d.summary}")
        print("evidence:")
        for item in d.evidence:
            print(f"  - {item}")
        print(f"next step:  {d.next_step}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Investigate an alert and print a diagnosis.")
    parser.add_argument("alert", help='Symptom only, e.g. "checkout error rate above 5%% for 5 minutes"')
    parser.add_argument("--model", help="Override TRIAGE_MODEL")
    parser.add_argument("--no-cache", action="store_true", help="Turn prompt caching off")
    parser.add_argument("--trace-file", default=None, help="JSONL file to append the run to")
    parser.add_argument("--json", action="store_true", help="Print the full run record as JSON")
    args = parser.parse_args(argv)

    overrides: dict[str, object] = {}
    if args.model:
        overrides["model"] = args.model
    if args.no_cache:
        overrides["prompt_caching"] = False
    settings = Settings.from_env(**overrides)

    agent = build_agent(settings)
    result = agent.investigate(args.alert)
    record = {"run_id": uuid.uuid4().hex[:12], "started_at": time.time(), "kind": "cli",
              "alert": args.alert, **result.to_record()}
    trace_file = Path(args.trace_file) if args.trace_file else settings.runs_dir / "cli.jsonl"
    tracelog.append(trace_file, record)

    if args.json:
        json.dump(record, sys.stdout, indent=2, default=str)
        print()
    else:
        _print_result(result)
        print(f"\ntrace: {trace_file}")
    return 0 if result.status == "diagnosed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
