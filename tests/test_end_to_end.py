"""One full investigation with the real Anthropic SDK and the real backend clients, all talking
to canned HTTP responses. Checks the request shapes the API receives and that nothing from the
flag system reaches the model, end to end.
"""

from __future__ import annotations

import json
from typing import Any

import anthropic
import httpx
import httpx2  # the Anthropic SDK's own HTTP library

from evals.leak_check import check_run
from triage.agent import Agent
from triage.backends.docker_status import Docker
from triage.backends.jaeger import Jaeger
from triage.backends.opensearch import OpenSearch
from triage.backends.prometheus import Prometheus
from triage.backends.runbooks import Runbooks
from triage.tools import SUBMIT, Toolbox

PROMETHEUS = {"status": "success", "data": {"result": [
    {"metric": {"service_name": "product-catalog", "status_code": "STATUS_CODE_ERROR"},
     "values": [[1, "0.0"], [2, "0.31"]]},
    {"metric": {"service_name": "flagd"}, "values": [[1, "3"]]},
]}}
JAEGER = {"data": [{
    "traceID": "4bf92f3577b34da6",
    "processes": {"p1": {"serviceName": "frontend"}, "p2": {"serviceName": "product-catalog"}},
    "spans": [
        {"traceID": "4bf92f3577b34da6", "processID": "p2",
         "operationName": "oteldemo.ProductCatalogService/GetProduct", "duration": 2000,
         "tags": [{"key": "otel.status_code", "value": "ERROR"},
                  {"key": "otel.status_description",
                   "value": "Error: Product Catalog Fail Feature Flag Enabled"},
                  {"key": "feature_flag.key", "value": "productCatalogFailure"}],
         "logs": [{"fields": [{"key": "event", "value": "feature_flag.evaluation"}]}]},
    ],
}]}
OPENSEARCH = {"hits": {"total": {"value": 1}, "hits": [{"_source": {
    "observedTimestamp": "2026-12-05T10:00:00Z", "severity": {"text": "WARN"},
    "body": "Warning: FeatureFlag 'kafkaQueueProblems' is activated, overloading queue now.",
    "resource": {"service": {"name": "checkout"}},
    "attributes": {"feature_flag.key": "kafkaQueueProblems", "order.id": "42"},
}}]}}


def _backend(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path.startswith("/api/v1/"):
        return httpx.Response(200, json=PROMETHEUS)
    if path.endswith("/api/traces"):
        return httpx.Response(200, json=JAEGER)
    if path.endswith("/_search"):
        return httpx.Response(200, json=OPENSEARCH)
    if path == "/containers/json":
        return httpx.Response(200, json=[{"Id": "1", "Names": ["/flagd"], "State": "running"}])
    return httpx.Response(404)


def _message(content: list[dict[str, Any]], stop_reason: str) -> dict[str, Any]:
    return {"id": "msg_1", "type": "message", "role": "assistant", "model": "claude-sonnet-5-5",
            "content": content, "stop_reason": stop_reason, "stop_sequence": None,
            "usage": {"input_tokens": 1200, "output_tokens": 150,
                      "cache_creation_input_tokens": 900, "cache_read_input_tokens": 0}}


def test_full_investigation(settings) -> None:
    requests: list[dict[str, Any]] = []
    replies = [
        _message([
            {"type": "text", "text": "Checking errors per service, traces, logs and containers."},
            {"type": "tool_use", "id": "toolu_1", "name": "query_metrics",
             "input": {"promql": "sum by (service_name) (rate(x[5m]))", "minutes": 15}},
            {"type": "tool_use", "id": "toolu_2", "name": "search_traces",
             "input": {"service": "frontend", "errors_only": True, "minutes": 15, "limit": 10}},
            {"type": "tool_use", "id": "toolu_3", "name": "search_logs",
             "input": {"service": "checkout", "text": "", "minutes": 15, "limit": 10}},
            {"type": "tool_use", "id": "toolu_4", "name": "get_service_status", "input": {}},
        ], "tool_use"),
        _message([{"type": "tool_use", "id": "toolu_5", "name": SUBMIT, "input": {
            "root_cause_service": "product-catalog", "fault_type": "error",
            "summary": "GetProduct fails in product-catalog.",
            "evidence": ["trace 4bf92f3577b34da6: GetProduct ERROR"],
            "next_step": "Check the product-catalog service.", "confidence": "high"}}], "tool_use"),
    ]

    def api(request: httpx2.Request) -> httpx2.Response:
        requests.append(json.loads(request.content))
        return httpx2.Response(200, json=replies[len(requests) - 1])

    client = anthropic.Anthropic(api_key="test", max_retries=0,
                                 http_client=httpx2.Client(transport=httpx2.MockTransport(api)))
    http = httpx.Client(transport=httpx.MockTransport(_backend))
    toolbox = Toolbox(
        settings,
        Prometheus("http://prometheus:9090", client=http),
        Jaeger("http://localhost:8080/jaeger/ui", client=http),
        OpenSearch("http://opensearch:9200", "otel-logs-*", client=http),
        Docker("/unused.sock", "opentelemetry-demo",
               client=httpx.Client(transport=httpx.MockTransport(_backend), base_url="http://docker")),
        Runbooks(settings.runbook_dir),
    )
    result = Agent(client, toolbox, settings, "claude-sonnet-5-5").investigate(
        "frontend error rate above 1% for 5 minutes")

    assert result.status == "diagnosed"
    assert result.diagnosis.root_cause_service == "product-catalog"
    assert not any(call.is_error for call in result.tool_calls)

    # What the API received.
    first, second = requests
    assert all(tool["strict"] is True for tool in first["tools"])
    assert first["system"][0]["cache_control"] == {"type": "ephemeral"}
    tool_results = second["messages"][2]["content"]
    assert [b["tool_use_id"] for b in tool_results] == ["toolu_1", "toolu_2", "toolu_3", "toolu_4"]

    # Nothing from the flag system in anything the model saw, and the symptom is still there.
    record = {"alert": "x", **result.to_record()}
    assert check_run(record) == []
    assert "flagd" not in json.dumps(second)
    traces = next(c for c in result.tool_calls if c.name == "search_traces").content
    assert "Error: Product Catalog" in traces
    logs = next(c for c in result.tool_calls if c.name == "search_logs").content
    assert "overloading queue now" in logs and "order.id" in logs
    assert result.cost_usd is not None and result.cost_usd > 0
