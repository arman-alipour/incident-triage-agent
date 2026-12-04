"""Tool definitions (strict JSON schemas) and the code that runs them.

Every result goes through the scrubber and a size cap before it is returned to the model.
"""

from __future__ import annotations

import copy
import json
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from typing import Any

from triage.backends import BackendError
from triage.backends.docker_status import Docker
from triage.backends.jaeger import Jaeger
from triage.backends.opensearch import OpenSearch
from triage.backends.prometheus import Prometheus
from triage.backends.runbooks import Runbooks
from triage.config import Settings
from triage.resources import container_usage
from triage.scrubber import scrub
from triage.services import DIAGNOSIS_SERVICES, FAULT_TYPES, SERVICES

WINDOWS = [5, 15, 30, 60]
SUBMIT = "submit_diagnosis"


def _schema(properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


_SERVICE = {"type": "string", "enum": list(SERVICES)}
_MINUTES = {"type": "integer", "enum": WINDOWS, "description": "Look-back window in minutes."}

TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "query_metrics",
        "description": (
            "Run a PromQL range query against Prometheus over the last N minutes. Returns up to 10 "
            "series sorted by peak value, each summarized as first, min, max and last value. "
            "Use rate() over counters and histogram_quantile() over _bucket metrics. "
            "Aggregate with sum by (service_name) to compare services."
        ),
        "strict": True,
        "input_schema": _schema(
            {"promql": {"type": "string", "description": "A PromQL expression."},
             "minutes": _MINUTES}
        ),
    },
    {
        "name": "search_traces",
        "description": (
            "Search Jaeger traces that pass through a service. Spans are grouped by service, "
            "operation and error message, with counts, p50 and max duration, and an example trace "
            "ID. Groups include downstream services in the same traces, so errors deeper in the "
            "call chain show up. errors_only=true returns failing spans; false returns the slowest."
        ),
        "strict": True,
        "input_schema": _schema(
            {"service": _SERVICE,
             "errors_only": {"type": "boolean"},
             "minutes": _MINUTES,
             "limit": {"type": "integer", "enum": [5, 10, 20],
                       "description": "Maximum number of span groups to return."}}
        ),
    },
    {
        "name": "search_logs",
        "description": (
            "Search a service's logs in OpenSearch, newest first. text is an optional full-text "
            "filter on the log body (simple query syntax, for example: error | exception). "
            "Pass an empty string to get the latest lines."
        ),
        "strict": True,
        "input_schema": _schema(
            {"service": _SERVICE,
             "text": {"type": "string"},
             "minutes": _MINUTES,
             "limit": {"type": "integer", "enum": [10, 20, 50],
                       "description": "Maximum number of log lines."}}
        ),
    },
    {
        "name": "get_service_status",
        "description": (
            "State, health, restart count and OOM-kill flag for every container in the shop, "
            "with CPU and memory use. cpu_pct and mem_pct are averages over the last 5 minutes; "
            "cpu_pct_typical and mem_pct_typical are the median over the hour that ended 10 "
            "minutes ago. cpu_pct is percent of one CPU core (100 = one full core); mem_pct is "
            "percent of the container's memory limit. Unhealthy, restarting or stopped "
            "containers are listed first."
        ),
        "strict": True,
        "input_schema": _schema({}),
    },
    {
        "name": "get_runbook",
        "description": "The runbook for one service: what it does, what it depends on, known failure modes.",
        "strict": True,
        "input_schema": _schema({"service": _SERVICE}),
    },
    {
        "name": SUBMIT,
        "description": (
            "Submit the final diagnosis. Call exactly once, when the investigation is done. "
            "Use root_cause_service \"none\" and fault_type \"none\" when nothing is wrong."
        ),
        "strict": True,
        "input_schema": _schema(
            {"root_cause_service": {"type": "string", "enum": list(DIAGNOSIS_SERVICES)},
             "fault_type": {"type": "string", "enum": list(FAULT_TYPES)},
             "summary": {"type": "string", "description": "One or two sentences: what broke and how it shows."},
             "evidence": {"type": "array", "items": {"type": "string"}, "minItems": 1,
                          "description": "Queries with their numbers, trace IDs or log lines you saw."},
             "next_step": {"type": "string", "description": "What the on-call engineer should do next."},
             "confidence": {"type": "string", "enum": ["low", "medium", "high"]}}
        ),
    },
]


def tool_definitions(prompt_caching: bool, only: list[str] | None = None) -> list[dict[str, Any]]:
    """Definitions to send to the API. With caching on, the last tool carries the breakpoint that
    caches the whole tools array."""
    tools = [copy.deepcopy(t) for t in TOOL_DEFINITIONS if only is None or t["name"] in only]
    if prompt_caching and tools:
        tools[-1]["cache_control"] = {"type": "ephemeral"}
    return tools


@dataclass
class ToolOutcome:
    tool_use_id: str
    name: str
    input: dict[str, Any]
    content: str
    is_error: bool
    latency_ms: float

    def as_block(self) -> dict[str, Any]:
        block: dict[str, Any] = {
            "type": "tool_result",
            "tool_use_id": self.tool_use_id,
            "content": self.content,
        }
        if self.is_error:
            block["is_error"] = True
        return block


def fit(payload: Any, max_bytes: int) -> str:
    """Serialize, dropping items from the longest list until the result fits in max_bytes."""
    text = json.dumps(payload, separators=(",", ":"), default=str)
    if len(text.encode()) <= max_bytes:
        return text
    payload = copy.deepcopy(payload)
    dropped = 0
    while True:
        longest = _longest_list(payload)
        if longest is None or len(longest) <= 1:
            break
        longest.pop()
        dropped += 1
        if isinstance(payload, dict):
            payload["items_dropped_to_fit"] = dropped
        text = json.dumps(payload, separators=(",", ":"), default=str)
        if len(text.encode()) <= max_bytes:
            return text
    return text.encode()[: max_bytes - 20].decode(errors="ignore") + " [cut to fit]"


def _longest_list(node: Any) -> list | None:
    best: list | None = None
    stack = [node]
    while stack:
        current = stack.pop()
        if isinstance(current, list):
            if best is None or len(current) > len(best):
                best = current
            stack.extend(current)
        elif isinstance(current, dict):
            stack.extend(current.values())
    return best


class Toolbox:
    """Runs tool calls against the backends, in parallel, with timeouts."""

    def __init__(self, settings: Settings, prometheus: Prometheus, jaeger: Jaeger,
                 opensearch: OpenSearch, docker: Docker, runbooks: Runbooks):
        self.settings = settings
        self.prometheus = prometheus
        self._docker = docker
        self._handlers: dict[str, Callable[[dict[str, Any]], Any]] = {
            "query_metrics": lambda a: prometheus.query_range(a["promql"], _window(a["minutes"])),
            "search_traces": lambda a: jaeger.search(
                a["service"], bool(a["errors_only"]), _window(a["minutes"]), int(a["limit"])),
            "search_logs": lambda a: opensearch.search(
                a["service"], a.get("text", ""), _window(a["minutes"]), int(a["limit"])),
            "get_service_status": lambda a: self._status(),
            "get_runbook": lambda a: runbooks.get(a["service"]),
        }

    @classmethod
    def from_settings(cls, settings: Settings) -> Toolbox:
        timeout = settings.tool_timeout_s
        docker = Docker(settings.docker_socket, settings.docker_network, timeout_s=timeout)
        opensearch_url = settings.opensearch_url
        if not opensearch_url:
            try:
                opensearch_url = docker.published_url("opensearch", 9200) or ""
            except BackendError:
                opensearch_url = ""
        return cls(
            settings,
            Prometheus(settings.prometheus_url, timeout_s=timeout),
            Jaeger(settings.jaeger_url, timeout_s=timeout),
            OpenSearch(opensearch_url or "http://localhost:9200", settings.opensearch_index,
                       timeout_s=timeout),
            docker,
            Runbooks(settings.runbook_dir),
        )

    def _status(self) -> dict[str, Any]:
        """Container status from Docker, with CPU and memory from Prometheus when it answers."""
        status = self._docker.status()
        try:
            usage = container_usage(self.prometheus)
        except BackendError:
            return status
        for row in status["containers"]:
            row.update(usage.get(row["container"], {}))
        return status

    def call(self, name: str, args: dict[str, Any]) -> Any:
        """Run one tool and return its scrubbed result as Python data (for scripts and checks)."""
        return scrub(self._handlers[name](args))

    def run_one(self, tool_use_id: str, name: str, args: dict[str, Any]) -> ToolOutcome:
        start = time.perf_counter()
        handler = self._handlers.get(name)
        if handler is None:
            content, is_error = f"unknown tool: {name}", True
        else:
            try:
                content, is_error = fit(scrub(handler(args)), self.settings.max_result_bytes), False
            except BackendError as exc:
                content, is_error = str(scrub(str(exc))), True
            except Exception as exc:
                content, is_error = f"tool failed: {exc.__class__.__name__}", True
        return ToolOutcome(tool_use_id, name, args, content, is_error,
                           round((time.perf_counter() - start) * 1000, 1))

    def run_many(self, calls: list[tuple[str, str, dict[str, Any]]]) -> list[ToolOutcome]:
        """Run calls in parallel. A call that exceeds the timeout returns an error result."""
        if not calls:
            return []
        timeout = self.settings.tool_timeout_s
        with ThreadPoolExecutor(max_workers=min(8, len(calls))) as pool:
            futures = [pool.submit(self.run_one, *call) for call in calls]
            outcomes = []
            for (tool_use_id, name, args), future in zip(calls, futures, strict=True):
                try:
                    outcomes.append(future.result(timeout=timeout + 1))
                except FutureTimeout:
                    outcomes.append(ToolOutcome(tool_use_id, name, args,
                                                f"timed out after {timeout:.0f}s", True,
                                                timeout * 1000))
        return outcomes


def _window(minutes: Any) -> int:
    """Strict mode guarantees an allowed value; clamp anyway in case of a non-strict provider."""
    value = int(minutes)
    return value if value in WINDOWS else min(WINDOWS, key=lambda w: abs(w - value))
