"""Prometheus HTTP API: range queries, summarized to a few numbers per series."""

from __future__ import annotations

import math
import time
from typing import Any

import httpx

from triage.backends import BackendError
from triage.scrubber import is_flag_marker
from triage.services import HIDDEN

# Labels worth showing the model. Everything else (instance ids, sdk versions) is noise.
_KEEP_LABELS: tuple[str, ...] = (
    "__name__",
    "service_name",
    "span_name",
    "span_kind",
    "status_code",
    "container_name",
    "http_route",
    "rpc_method",
)
MAX_SERIES = 10

# Metric families worth listing in the system prompt so the agent knows what exists.
CATALOG_PREFIXES: tuple[str, ...] = (
    "container_",
    "process_",
    "jvm_",
    "dotnet_",
    "nodejs_",
    "kafka_",
    "redis_",
    "postgresql_",
    "http_server_",
    "rpc_server_",
    "app_",
)
CATALOG_LIMIT = 150


class Prometheus:
    def __init__(self, base_url: str, client: httpx.Client | None = None, timeout_s: float = 10.0):
        self.base_url = base_url.rstrip("/")
        self.client = client or httpx.Client(timeout=timeout_s)

    def _get(self, path: str, params: dict[str, Any]) -> Any:
        try:
            response = self.client.get(f"{self.base_url}{path}", params=params)
        except httpx.HTTPError as exc:
            raise BackendError(f"Prometheus unreachable: {exc.__class__.__name__}") from exc
        try:
            body = response.json()
        except ValueError as exc:
            raise BackendError(f"Prometheus returned HTTP {response.status_code}") from exc
        if body.get("status") != "success":
            raise BackendError(f"PromQL error: {body.get('error', 'unknown error')}")
        return body["data"]

    def metric_names(self) -> list[str]:
        """Every metric name Prometheus has."""
        return list(self._get("/api/v1/label/__name__/values", {}))

    def metric_catalog(self) -> list[str]:
        """Metric names worth telling the agent about, without anything from the flag system."""
        names = self.metric_names()
        keep = [
            n for n in names
            if n.startswith(CATALOG_PREFIXES) and not n.endswith("_bucket") and not is_flag_marker(n)
        ]
        return sorted(keep)[:CATALOG_LIMIT]

    def instant(self, promql: str, at: float | None = None) -> list[dict[str, Any]]:
        """Instant query. Returns [{"labels": {...}, "value": float}]."""
        params: dict[str, Any] = {"query": promql}
        if at is not None:
            params["time"] = at
        data = self._get("/api/v1/query", params)
        out = []
        for series in data.get("result", []):
            if _hidden(series.get("metric", {})):
                continue
            value = _to_float(series.get("value", [None, "NaN"])[1])
            out.append({"labels": series.get("metric", {}), "value": value})
        return out

    def query_range(self, promql: str, minutes: int, end: float | None = None) -> dict[str, Any]:
        """Range query over the last `minutes`, summarized as first/min/max/last per series."""
        if not promql.strip():
            raise BackendError("promql is empty")
        end = end if end is not None else time.time()
        start = end - minutes * 60
        step = max(15, (minutes * 60) // 60)
        data = self._get(
            "/api/v1/query_range", {"query": promql, "start": start, "end": end, "step": step}
        )
        summaries = []
        for series in data.get("result", []):
            labels = series.get("metric", {})
            if _hidden(labels):
                continue
            values = [_to_float(v) for _, v in series.get("values", [])]
            values = [v for v in values if not math.isnan(v)]
            if not values:
                continue
            summaries.append(
                {
                    "labels": {k: v for k, v in labels.items() if k in _KEEP_LABELS},
                    "first": round(values[0], 6),
                    "min": round(min(values), 6),
                    "max": round(max(values), 6),
                    "last": round(values[-1], 6),
                }
            )
        summaries.sort(key=lambda s: abs(s["max"]), reverse=True)
        return {
            "query": promql,
            "window_minutes": minutes,
            "step_seconds": step,
            "series_total": len(summaries),
            "series": summaries[:MAX_SERIES],
        }


def _hidden(labels: dict[str, str]) -> bool:
    if labels.get("service_name") in HIDDEN or labels.get("container_name") in HIDDEN:
        return True
    return any(is_flag_marker(str(v)) or is_flag_marker(str(k)) for k, v in labels.items())


def _to_float(raw: Any) -> float:
    try:
        return float(raw)
    except (TypeError, ValueError):
        return float("nan")
