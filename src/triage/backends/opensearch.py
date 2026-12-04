"""OpenSearch log search over the demo's otel-logs-* indices."""

from __future__ import annotations

from typing import Any

import httpx

from triage.backends import BackendError
from triage.services import HIDDEN

# Field names written by the collector's opensearch exporter (see the demo's Grafana datasource).
TIME_FIELD = "observedTimestamp"
SERVICE_FIELD = "resource.service.name"
BODY_FIELD = "body"
SEVERITY_FIELD = "severity.text"
MAX_BODY_CHARS = 300


class OpenSearch:
    def __init__(self, base_url: str, index: str, client: httpx.Client | None = None,
                 timeout_s: float = 10.0):
        self.base_url = base_url.rstrip("/")
        self.index = index
        self.client = client or httpx.Client(timeout=timeout_s)

    def search(self, service: str, text: str, minutes: int, limit: int) -> dict[str, Any]:
        if service in HIDDEN:
            raise BackendError(f"unknown service: {service}")
        must: list[dict[str, Any]] = [
            {"match_phrase": {SERVICE_FIELD: service}},
            {"range": {TIME_FIELD: {"gte": f"now-{minutes}m"}}},
        ]
        if text.strip():
            must.append({"simple_query_string": {"query": text, "fields": [BODY_FIELD]}})
        query = {
            "size": limit,
            "sort": [{TIME_FIELD: {"order": "desc"}}],
            "query": {"bool": {"must": must}},
            "_source": [TIME_FIELD, SERVICE_FIELD, BODY_FIELD, SEVERITY_FIELD, "traceId",
                        "attributes"],
        }
        try:
            response = self.client.post(f"{self.base_url}/{self.index}/_search", json=query)
        except httpx.HTTPError as exc:
            raise BackendError(f"OpenSearch unreachable: {exc.__class__.__name__}") from exc
        if response.status_code != 200:
            raise BackendError(f"OpenSearch returned HTTP {response.status_code}")
        hits = response.json().get("hits", {})
        lines = [_line(hit.get("_source") or {}) for hit in hits.get("hits", [])]
        total = hits.get("total", {})
        return {
            "service": service,
            "window_minutes": minutes,
            "text": text,
            "matches_total": total.get("value", len(lines)) if isinstance(total, dict) else total,
            "lines": lines,
        }


def _get(source: dict[str, Any], dotted: str) -> Any:
    """Read a field stored either nested ({"severity": {"text": ...}}) or flat ("severity.text")."""
    if dotted in source:
        return source[dotted]
    node: Any = source
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def _line(source: dict[str, Any]) -> dict[str, Any]:
    body = _get(source, BODY_FIELD)
    if not isinstance(body, str):
        body = str(body) if body is not None else ""
    attributes = source.get("attributes") or {}
    return {
        "time": _get(source, TIME_FIELD),
        "severity": _get(source, SEVERITY_FIELD),
        "body": body[:MAX_BODY_CHARS],
        "trace_id": source.get("traceId", ""),
        # A few attributes help (exception type, event name); the full set is too noisy.
        "attributes": {k: v for k, v in list(attributes.items())[:6]}
        if isinstance(attributes, dict)
        else {},
    }
