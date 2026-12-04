"""The two baselines the agent has to beat.

1. Deterministic rule: the service whose error ratio, p95 latency, CPU or memory moved most is
   the answer.
2. No-tools LLM: the same model, one prompt with the same snapshot, no investigation tools.
"""

from __future__ import annotations

import json
import time
from typing import Any

from triage.agent import REMINDER, Diagnosis, RunResult, block_param
from triage.prompts import system_prompt
from triage.tools import SUBMIT, tool_definitions

ERROR_DELTA = 0.02     # error ratio must rise by 2 points to count
LATENCY_RATIO = 1.5    # p95 must grow by 50% to count...
LATENCY_MIN_MS = 100   # ...and by at least 100 ms, so a few slow calls on a quiet service don't
CPU_RATIO = 1.5        # CPU must grow by 50%...
CPU_MIN_PCT = 50.0     # ...and by at least half a core
MEM_DELTA = 20.0       # memory must rise by 20 points of the container's limit to count


def _scores(row: dict[str, Any]) -> list[tuple[float, str]]:
    """One score per signal; 1.0 means the signal just crossed its threshold."""
    scores = []
    if "error_ratio_now" in row:
        scores.append(((row["error_ratio_now"] - row["error_ratio_before"]) / ERROR_DELTA, "error"))
    if "p95_ms_now" in row:
        now, before = row["p95_ms_now"], max(row["p95_ms_before"], 1.0)
        if now - before >= LATENCY_MIN_MS:
            scores.append(((now / before - 1) / (LATENCY_RATIO - 1), "latency"))
    if "cpu_pct_now" in row:
        now, before = row["cpu_pct_now"], max(row["cpu_pct_before"], 1.0)
        if now - before >= CPU_MIN_PCT:
            scores.append(((now / before - 1) / (CPU_RATIO - 1), "cpu"))
    if "mem_pct_now" in row:
        scores.append(((row["mem_pct_now"] - row["mem_pct_before"]) / MEM_DELTA, "memory"))
    return scores


def deterministic(snapshot: list[dict[str, Any]]) -> Diagnosis:
    best: tuple[float, str, str] = (0.0, "none", "none")
    for row in snapshot:
        for score, kind in _scores(row):
            if score > best[0]:
                best = (score, row["service"], kind)
    score, service, kind = best
    if score < 1.0:
        service, kind = "none", "none"
    return Diagnosis(
        root_cause_service=service,
        fault_type=kind,
        summary=f"largest change: {service} ({kind}), score {score:.2f}",
        evidence=[],
        next_step="",
        confidence="n/a",
    )


NO_TOOLS_NOTE = (
    "\nIn this mode you cannot run tools. Decide from the per-service snapshot in the alert "
    "message and call submit_diagnosis."
)


def no_tools(client: Any, model: str, alert: str, snapshot: list[dict[str, Any]],
             max_tokens: int = 2048) -> RunResult:
    """One prompt with only submit_diagnosis available. tool_choice stays on auto, because forcing
    a tool is rejected for models that think before answering; a missed submit gets one reminder."""
    result = RunResult(status="no_diagnosis", model=model)
    prompt = (
        f"ALERT: {alert}\n\nPer-service snapshot (now = last 5 minutes, before = the 15 minutes "
        "before that; cpu_pct is percent of one CPU core, mem_pct is percent of the container's "
        f"memory limit):\n{json.dumps(snapshot, indent=1)}"
    )
    messages: list[dict[str, Any]] = [{"role": "user", "content": prompt}]
    started = time.perf_counter()
    try:
        for attempt in range(2):
            response = client.messages.create(
                model=model,
                max_tokens=max_tokens,
                system=system_prompt(max_rounds=0) + NO_TOOLS_NOTE,
                tools=tool_definitions(prompt_caching=False, only=[SUBMIT]),
                messages=messages,
            )
            result.usage.add(response.usage)
            result.transcript.append({"round": attempt, "stop_reason": response.stop_reason,
                                      "prompt": prompt if attempt == 0 else REMINDER})
            submit = next((b for b in response.content
                           if getattr(b, "type", None) == "tool_use" and b.name == SUBMIT), None)
            if submit is not None:
                result.diagnosis = Diagnosis.from_input(dict(submit.input))
                result.status = "diagnosed"
                break
            messages += [
                {"role": "assistant", "content": [block_param(b) for b in response.content]},
                {"role": "user", "content": REMINDER},
            ]
    except Exception as exc:
        result.status = "api_error"
        result.error = f"{exc.__class__.__name__}: {str(exc)[:300]}"
    result.latency_s = time.perf_counter() - started
    return result
