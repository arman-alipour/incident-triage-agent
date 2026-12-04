"""Runs the eval: for each fault window, inject, wait, fire the alert, run every setup, grade.

    python -m evals.harness --dry-run      # print the plan, touch nothing
    python -m evals.harness                # full run, appends to runs/eval-<timestamp>.jsonl

Scenario order is shuffled with a fixed seed, no-fault windows are mixed in, and the flag file
is restored on exit, including Ctrl-C.
"""

from __future__ import annotations

import argparse
import random
import time
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any

from evals import baselines
from evals.flags import FlagController, FlagError
from evals.grader import grade
from evals.leak_check import check_run, hits_in
from evals.scenarios import AnswerKey, Scenario, Setup, load
from evals.snapshot import service_snapshot
from evals.telemetry import stale_services, wait_until_fresh
from triage import tracelog
from triage.agent import Agent, RunResult
from triage.backends import BackendError
from triage.backends.docker_status import Docker
from triage.config import REPO_ROOT, Settings
from triage.llm import make_client
from triage.prompts import system_prompt
from triage.tools import Toolbox

DEFAULT_KEY = REPO_ROOT / "config" / "scenarios.yaml"
TELEMETRY_WAIT_S = 300.0  # how long to wait for fresh span metrics before starting a window


def plan_windows(key: AnswerKey, only: set[str] | None) -> list[Scenario]:
    windows = [s for s in key.scenarios if not only or s.id in only]
    if not only or "control" in only:
        windows += [
            Scenario(id=f"control-{i + 1}", alert="", control=True,
                     runs_per_setup=key.control_runs)
            for i in range(key.control_windows)
        ]
    random.Random(key.seed).shuffle(windows)
    return windows


def make_flag_controller(key: AnswerKey, settings: Settings) -> FlagController:
    flagd_url = key.flagd_url
    if not flagd_url:  # the demo publishes flagd's OFREP port 8016 on a random host port
        try:
            docker = Docker(settings.docker_socket, settings.docker_network)
            flagd_url = docker.published_url("flagd", 8016)
        except BackendError:
            flagd_url = None
    return FlagController(key.flag_ui_url, flagd_url)


def _model(settings: Settings, setup: Setup) -> str:
    model = setup.model or settings.model
    if settings.provider == "bedrock" and not model.startswith("anthropic."):
        model = f"anthropic.{model}"
    return model


def run_setup(setup: Setup, alert: str, snapshot: list[dict[str, Any]], client: Any,
              toolbox: Toolbox, settings: Settings, catalog: list[str] | None) -> RunResult:
    if setup.kind == "deterministic":
        started = time.perf_counter()
        result = RunResult(status="diagnosed", model="rule",
                           diagnosis=baselines.deterministic(snapshot))
        result.latency_s = time.perf_counter() - started
        return result
    model = _model(settings, setup)
    if setup.kind == "no_tools":
        return baselines.no_tools(client, model, alert, snapshot, settings.max_output_tokens)
    agent_settings = replace(settings, prompt_caching=setup.prompt_caching)
    return Agent(client, toolbox, agent_settings, model, catalog).investigate(alert)


def _summary_line(record: dict[str, Any]) -> str:
    d = record.get("diagnosis") or {}
    g = record["grade"]
    mark = "ok " if g["service_correct"] else "-- "
    leak = f"  LEAK {record['leaks']}" if record["leaks"] else ""
    cost = record.get("cost_usd")
    return (f"{mark}{record['scenario']:<24} {record['setup']:<22} -> "
            f"{d.get('root_cause_service', '?'):<16} {d.get('fault_type', '?'):<8} "
            f"{record.get('latency_s', 0):>6.1f}s "
            f"{'' if cost is None else f'${cost:.4f}'}{leak}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the fault-injection eval.")
    parser.add_argument("--key", type=Path, default=DEFAULT_KEY, help="Answer key YAML")
    parser.add_argument("--only", help="Comma-separated scenario ids (use 'control' for no-fault)")
    parser.add_argument("--setups", help="Comma-separated setup names")
    parser.add_argument("--runs", type=int, help="Override runs per setup")
    parser.add_argument("--out", type=Path, help="JSONL output file")
    parser.add_argument("--dry-run", action="store_true", help="Print the plan and exit")
    parser.add_argument("--skip-first-cooldown", action="store_true",
                        help="Start the first window without waiting (stack already quiet)")
    args = parser.parse_args(argv)

    key = load(args.key)
    only = set(args.only.split(",")) if args.only else None
    setups = [s for s in key.setups if not args.setups or s.name in args.setups.split(",")]
    windows = plan_windows(key, only)
    runs = {w.id: args.runs or w.runs_per_setup for w in windows}
    total_runs = sum(runs.values()) * len(setups)
    hours = len(windows) * (key.warmup_seconds + key.cooldown_seconds) / 3600

    print(f"{len(windows)} windows x {len(setups)} setups = {total_runs} runs; "
          f"at least {hours:.1f} h of warm-up and cool-down, plus run time")
    for w in windows:
        target = "no fault" if w.control else f"{w.flag}={w.variant} -> {'/'.join(w.expected_services)}"
        print(f"  {w.id:<26} {target:<50} {runs[w.id]} runs/setup")
    if args.dry_run:
        return 0

    settings = Settings.from_env()
    flags = make_flag_controller(key, settings)
    for w in windows:
        if not w.control:
            flags.validate(w.flag, w.variant)
    if flags.flagd_url is None:
        print("warning: can't reach flagd over OFREP, so faults can't be confirmed live")
    if flags.active():
        print(f"note: flags already on, turning them off first: {flags.active()}")
    toolbox = Toolbox.from_settings(settings)
    catalog = toolbox.prometheus.metric_catalog()
    leaks = hits_in(system_prompt(settings.max_tool_rounds, catalog))
    if leaks:
        raise SystemExit(f"system prompt mentions the flag system: {leaks}")
    client = make_client(settings) if any(s.kind != "deterministic" for s in setups) else None

    out = args.out or settings.runs_dir / f"eval-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
    rng = random.Random(key.seed)
    status = 0
    print(f"writing {out}")
    try:
        for index, window in enumerate(windows):
            flags.reset()
            if index > 0 or not args.skip_first_cooldown:
                print(f"\n[{window.id}] cooling down {key.cooldown_seconds}s")
                time.sleep(key.cooldown_seconds)
            stale = wait_until_fresh(toolbox.prometheus, TELEMETRY_WAIT_S)
            if stale:
                print(f"[{window.id}] warning: span metrics still stale for {', '.join(stale)}")
            if not window.control:
                flags.set(window.flag, window.variant)
                live = flags.wait_until_served(window.flag, window.variant)
                if live is False:
                    raise FlagError(f"flagd never served {window.flag}={window.variant}; "
                                    "stopping instead of running a window with no fault")
                print(f"[{window.id}] flagd serves {window.flag}={window.variant}"
                      if live else f"[{window.id}] fault set (not confirmed with flagd)")
            injected_at = time.time()
            print(f"[{window.id}] {'no fault' if window.control else 'fault on'}, "
                  f"warming up {key.warmup_seconds}s")
            time.sleep(key.warmup_seconds)
            alert_time = time.time()
            gap = stale_services(toolbox.prometheus, at=alert_time)
            if gap:
                print(f"[{window.id}] skipped: span metrics stale for {', '.join(gap)} at the "
                      "alert, so no setup could be scored fairly")
                tracelog.append(out, {
                    "kind": "skipped_window", "scenario": window.id, "control": window.control,
                    "reason": "telemetry gap", "stale_services": gap,
                    "injected_at": injected_at, "alert_time": alert_time,
                })
                continue
            snapshot = service_snapshot(toolbox.prometheus, alert_time)
            for rep in range(runs[window.id]):
                alert = window.alert or rng.choice(key.alert_pool)
                for setup in setups:
                    result = run_setup(setup, alert, snapshot, client, toolbox, settings, catalog)
                    record = {
                        "run_id": uuid.uuid4().hex[:12],
                        "kind": "eval",
                        "scenario": window.id,
                        "control": window.control,
                        "expected_services": list(window.expected_services),
                        "expected_fault_type": window.fault_type,
                        "setup": setup.name,
                        "setup_kind": setup.kind,
                        "rep": rep,
                        "alert": alert,
                        "injected_at": injected_at,
                        "alert_time": alert_time,
                        "started_at": time.time(),
                        **result.to_record(),
                        "grade": grade(window, result.diagnosis),
                    }
                    record["leaks"] = check_run(record)
                    tracelog.append(out, record)
                    print(_summary_line(record))
    except KeyboardInterrupt:
        print("\ninterrupted")
    except FlagError as exc:
        print(f"\nstopped: {exc}")
        status = 1
    finally:
        flags.restore()
        print(f"flags restored; results in {out}")
    return status


if __name__ == "__main__":
    raise SystemExit(main())
