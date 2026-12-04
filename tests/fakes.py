"""Test doubles for the Messages API client and the telemetry backends."""

from __future__ import annotations

import copy
import json
from types import SimpleNamespace
from typing import Any

from triage.backends import BackendError


def text(value: str) -> SimpleNamespace:
    return SimpleNamespace(type="text", text=value)


def tool_use(block_id: str, name: str, args: dict[str, Any]) -> SimpleNamespace:
    return SimpleNamespace(type="tool_use", id=block_id, name=name, input=args)


def response(*blocks: Any, stop_reason: str = "tool_use", input_tokens: int = 100,
             output_tokens: int = 20, cache_write: int = 0, cache_read: int = 0) -> SimpleNamespace:
    return SimpleNamespace(
        content=list(blocks),
        stop_reason=stop_reason,
        usage=SimpleNamespace(input_tokens=input_tokens, output_tokens=output_tokens,
                              cache_creation_input_tokens=cache_write,
                              cache_read_input_tokens=cache_read),
    )


DIAGNOSIS = {
    "root_cause_service": "payment",
    "fault_type": "error",
    "summary": "payment charges fail",
    "evidence": ["trace abc123: payment Charge span failed"],
    "next_step": "check the payment service",
    "confidence": "high",
}


class FakeMessages:
    def __init__(self, responses: list[Any]):
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(copy.deepcopy(kwargs))
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class FakeClient:
    def __init__(self, responses: list[Any]):
        self.messages = FakeMessages(responses)


class FakePrometheus:
    """query_range returns `result`. instant returns the rows of the first `instant_rows` key
    that occurs in the query, so one fake can answer span and container queries differently."""

    NAMES: tuple[str, ...] = ("container_cpu_usage_nanoseconds_total",
                              "container_cpu_utilization_ratio", "container_memory_percent_ratio")

    def __init__(self, result: Any = None, error: str | None = None,
                 instant_rows: dict[str, list[dict[str, Any]]] | None = None,
                 names: list[str] | None = None):
        self.result = result if result is not None else {"series": []}
        self.error = error
        self.instant_rows = instant_rows or {}
        self.names = list(self.NAMES) if names is None else names
        self.queries: list[str] = []
        self.instant_queries: list[tuple[str, float | None]] = []

    def query_range(self, promql: str, minutes: int) -> Any:
        self.queries.append(promql)
        if self.error:
            raise BackendError(self.error)
        return self.result

    def metric_names(self) -> list[str]:
        if self.error:
            raise BackendError(self.error)
        return self.names

    def metric_catalog(self) -> list[str]:
        return list(self.names)

    def instant(self, promql: str, at: float | None = None) -> list[dict[str, Any]]:
        self.instant_queries.append((promql, at))
        if self.error:
            raise BackendError(self.error)
        for needle, rows in self.instant_rows.items():
            if needle in promql:
                return rows
        return []


class FakeJaeger:
    def __init__(self, result: Any = None):
        self.result = result or {"span_groups": []}

    def search(self, service: str, errors_only: bool, minutes: int, limit: int) -> Any:
        return {**self.result, "service": service}


class FakeOpenSearch:
    def search(self, service: str, text: str, minutes: int, limit: int) -> Any:
        return {"service": service, "lines": []}


class FakeDocker:
    def __init__(self, names: tuple[str, ...] = ("payment",)):
        self.names = names

    def status(self) -> Any:
        return {"containers": [
            {"container": name, "state": "running", "status": "Up About an hour (healthy)",
             "restarts": 0, "health": "healthy", "oom_killed": False, "exit_code": 0}
            for name in self.names
        ]}


class FakeFlagService:
    """The demo's flag UI API (/feature/api/read, /feature/api/write) and flagd's OFREP endpoint,
    backed by one dict. With lag=True flagd keeps serving the old values, like a missed reload."""

    UI = "http://localhost:8080/feature"
    FLAGD = "http://localhost:32800"

    def __init__(self, flags: dict[str, Any], lag: bool = False):
        self.flags = copy.deepcopy(flags)
        self.served = copy.deepcopy(flags)
        self.lag = lag
        self.writes = 0

    def _evaluate(self, name: str, context: dict[str, Any]) -> str:
        flag = self.served[name]
        rule = (flag.get("targeting") or {}).get("if")
        if isinstance(rule, list) and len(rule) == 3:
            (var, value) = (rule[0]["=="][0]["var"], rule[0]["=="][1])
            return rule[1] if context.get(var) == value else rule[2]
        return flag["defaultVariant"]

    def handler(self, request: Any) -> Any:
        import httpx

        path = request.url.path
        if path == "/feature/api/read":
            return httpx.Response(200, json={"flags": self.flags})
        if path == "/feature/api/write":
            self.flags = json.loads(request.content)["data"]["flags"]
            self.writes += 1
            if not self.lag:
                self.served = copy.deepcopy(self.flags)
            return httpx.Response(200, json={})
        if path.startswith("/ofrep/v1/evaluate/flags/"):
            name = path.rsplit("/", 1)[-1]
            context = json.loads(request.content).get("context", {})
            return httpx.Response(200, json={"key": name, "variant": self._evaluate(name, context)})
        return httpx.Response(404)

    def client(self) -> Any:
        import httpx

        return httpx.Client(transport=httpx.MockTransport(self.handler))
