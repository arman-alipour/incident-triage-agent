"""Jaeger query API (the JSON API behind the Jaeger UI), grouped into a compact summary."""

from __future__ import annotations

import json
import time
from collections import defaultdict
from typing import Any

import httpx

from triage.backends import BackendError
from triage.scrubber import is_flag_marker
from triage.services import HIDDEN

FETCH_TRACES = 40


class Jaeger:
    def __init__(self, base_url: str, client: httpx.Client | None = None, timeout_s: float = 10.0):
        # The demo serves Jaeger behind the frontend proxy at /jaeger/ui; the API lives under it.
        self.base_url = base_url.rstrip("/")
        self.client = client or httpx.Client(timeout=timeout_s)

    def _traces(self, service: str, minutes: int, tags: dict[str, str] | None) -> list[dict]:
        end_us = int(time.time() * 1_000_000)
        params: dict[str, Any] = {
            "service": service,
            "start": end_us - minutes * 60 * 1_000_000,
            "end": end_us,
            "limit": FETCH_TRACES,
        }
        if tags:
            params["tags"] = json.dumps(tags)
        try:
            response = self.client.get(f"{self.base_url}/api/traces", params=params)
        except httpx.HTTPError as exc:
            raise BackendError(f"Jaeger unreachable: {exc.__class__.__name__}") from exc
        if response.status_code != 200:
            raise BackendError(f"Jaeger returned HTTP {response.status_code}")
        return response.json().get("data") or []

    def search(self, service: str, errors_only: bool, minutes: int, limit: int) -> dict[str, Any]:
        if service in HIDDEN:
            raise BackendError(f"unknown service: {service}")
        if errors_only:
            traces = self._traces(service, minutes, {"error": "true"})
            if not traces:  # some storage backends only index the OTel status tag
                traces = self._traces(service, minutes, {"otel.status_code": "ERROR"})
        else:
            traces = self._traces(service, minutes, None)
        groups = summarize(traces, errors_only)
        return {
            "service": service,
            "window_minutes": minutes,
            "errors_only": errors_only,
            "traces_examined": len(traces),
            "span_groups": groups[:limit],
        }


def _tags(items: list[dict] | None) -> dict[str, Any]:
    return {t.get("key"): t.get("value") for t in items or [] if isinstance(t, dict)}


_PEER_KEYS = ("peer.service", "rpc.service", "server.address", "net.peer.name", "url.full",
              "http.url", "url.path", "http.target")


def _is_flag_traffic(operation: str, tags: dict[str, Any]) -> bool:
    """Calls to the flag service itself, such as the long-lived flag evaluation streams every
    service holds open. Dropped whole: scrubbing only the word "flagd" would leave them in."""
    return is_flag_marker(operation) or any(is_flag_marker(str(tags.get(k, ""))) for k in _PEER_KEYS)


def _is_error(tags: dict[str, Any]) -> bool:
    return tags.get("error") in (True, "true") or str(tags.get("otel.status_code", "")) == "ERROR"


def _message(tags: dict[str, Any], logs: list[dict] | None) -> str:
    for key in ("otel.status_description", "error.message", "exception.message", "rpc.grpc.status_message"):
        if tags.get(key):
            return str(tags[key])[:300]
    for log in logs or []:
        fields = _tags(log.get("fields"))
        for key in ("exception.message", "message", "event"):
            if fields.get(key):
                return str(fields[key])[:300]
    return ""


def summarize(traces: list[dict], errors_only: bool) -> list[dict[str, Any]]:
    """Group spans by (service, operation, message) so 40 traces fit in a few hundred tokens."""
    groups: dict[tuple[str, str, str], dict[str, Any]] = {}
    durations: dict[tuple[str, str, str], list[float]] = defaultdict(list)
    for trace in traces:
        processes = trace.get("processes") or {}
        for span in trace.get("spans") or []:
            service = (processes.get(span.get("processID")) or {}).get("serviceName", "")
            if not service or service in HIDDEN:
                continue
            tags = _tags(span.get("tags"))
            if _is_flag_traffic(span.get("operationName", ""), tags):
                continue
            error = _is_error(tags)
            if errors_only and not error:
                continue
            message = _message(tags, span.get("logs")) if error else ""
            key = (service, span.get("operationName", ""), message)
            duration_ms = span.get("duration", 0) / 1000
            durations[key].append(duration_ms)
            if key not in groups:
                groups[key] = {
                    "service": service,
                    "operation": key[1],
                    "error": error,
                    "message": message,
                    "example_trace_id": span.get("traceID", trace.get("traceID", "")),
                    "count": 0,
                }
            groups[key]["count"] += 1
    out = []
    for key, group in groups.items():
        values = sorted(durations[key])
        group["p50_ms"] = round(values[len(values) // 2], 1)
        group["max_ms"] = round(values[-1], 1)
        out.append(group)
    sort_key = (lambda g: g["count"]) if errors_only else (lambda g: g["max_ms"])
    return sorted(out, key=sort_key, reverse=True)
