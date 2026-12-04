"""Backends against canned HTTP responses (httpx.MockTransport), shaped like the real APIs."""

from __future__ import annotations

import json

import httpx

from triage.backends.docker_status import Docker
from triage.backends.jaeger import Jaeger, summarize
from triage.backends.opensearch import OpenSearch
from triage.backends.prometheus import Prometheus


def _client(handler, base_url: str = "") -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler), base_url=base_url)


def test_prometheus_range_summary_drops_hidden_and_flag_series() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/query_range"
        return httpx.Response(200, json={"status": "success", "data": {"result": [
            {"metric": {"service_name": "payment", "pod": "x"}, "values": [[1, "0.1"], [2, "0.9"]]},
            {"metric": {"service_name": "cart"}, "values": [[1, "0.2"], [2, "NaN"]]},
            {"metric": {"service_name": "flagd"}, "values": [[1, "5"]]},
            {"metric": {"span_name": "flagd.evaluation.v1.Service/ResolveBoolean"},
             "values": [[1, "9"]]},
        ]}})

    result = Prometheus("http://p", client=_client(handler)).query_range("x", 15)
    assert [s["labels"] for s in result["series"]] == [{"service_name": "payment"},
                                                       {"service_name": "cart"}]
    assert result["series"][0] == {"labels": {"service_name": "payment"}, "first": 0.1,
                                   "min": 0.1, "max": 0.9, "last": 0.9}


def test_prometheus_error_message_reaches_the_model() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"status": "error", "error": "parse error at char 5"})

    prom = Prometheus("http://p", client=_client(handler))
    try:
        prom.query_range("rate(", 5)
    except Exception as exc:
        assert "parse error" in str(exc)
    else:
        raise AssertionError("expected a BackendError")


TRACE = {
    "traceID": "abc",
    "processes": {"p1": {"serviceName": "checkout"}, "p2": {"serviceName": "payment"},
                  "p3": {"serviceName": "flagd"}},
    "spans": [
        {"traceID": "abc", "processID": "p1", "operationName": "PlaceOrder", "duration": 900_000,
         "tags": [{"key": "error", "value": True}]},
        {"traceID": "abc", "processID": "p2", "operationName": "Charge", "duration": 50_000,
         "tags": [{"key": "otel.status_code", "value": "ERROR"},
                  {"key": "otel.status_description", "value": "Payment request failed. Invalid token."}]},
        {"traceID": "abc", "processID": "p3", "operationName": "ResolveBoolean", "duration": 1_000,
         "tags": [{"key": "error", "value": True}]},
        {"traceID": "abc", "processID": "p2", "operationName": "Healthy", "duration": 1_000,
         "tags": []},
    ],
}


def test_jaeger_groups_error_spans_across_the_trace() -> None:
    groups = summarize([TRACE, TRACE], errors_only=True)
    services = {(g["service"], g["operation"]) for g in groups}
    assert services == {("checkout", "PlaceOrder"), ("payment", "Charge")}
    charge = next(g for g in groups if g["service"] == "payment")
    assert charge["count"] == 2
    assert charge["message"] == "Payment request failed. Invalid token."
    assert charge["example_trace_id"] == "abc"


def test_jaeger_drops_flag_evaluation_traffic() -> None:
    trace = {
        "traceID": "f1",
        "processes": {"p1": {"serviceName": "payment"}},
        "spans": [
            {"traceID": "f1", "processID": "p1", "operationName": "flagd.evaluation.v2.Service/EventStream",
             "duration": 600_000_000, "tags": [{"key": "otel.status_code", "value": "ERROR"}]},
            {"traceID": "f1", "processID": "p1", "operationName": "POST", "duration": 1_000,
             "tags": [{"key": "error", "value": True},
                      {"key": "url.full", "value": "http://flagd:8016/ofrep/v1/evaluate/flags/x"}]},
        ],
    }
    assert summarize([trace], errors_only=True) == []
    assert summarize([trace], errors_only=False) == []


def test_jaeger_falls_back_to_the_otel_status_tag() -> None:
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        tags = json.loads(request.url.params["tags"])
        seen.append(tags)
        data = [TRACE] if "otel.status_code" in tags else []
        return httpx.Response(200, json={"data": data})

    result = Jaeger("http://j/jaeger/ui", client=_client(handler)).search("checkout", True, 15, 10)
    assert seen == [{"error": "true"}, {"otel.status_code": "ERROR"}]
    assert result["traces_examined"] == 1


def test_opensearch_query_and_parsing() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/otel-logs-*/_search"
        body = json.loads(request.content)
        assert body["query"]["bool"]["must"][0] == {"match_phrase": {"resource.service.name": "cart"}}
        return httpx.Response(200, json={"hits": {"total": {"value": 1}, "hits": [{"_source": {
            "observedTimestamp": "2026-12-05T10:00:00Z",
            "severity": {"text": "ERROR"},
            "body": "Wasn't able to connect to redis",
            "resource": {"service": {"name": "cart"}},
        }}]}})

    result = OpenSearch("http://o", "otel-logs-*", client=_client(handler)).search("cart", "redis", 5, 10)
    assert result["matches_total"] == 1
    assert result["lines"][0]["severity"] == "ERROR"
    assert result["lines"][0]["body"] == "Wasn't able to connect to redis"


def test_docker_status_and_published_port() -> None:
    containers = [
        {"Id": "1", "Names": ["/payment"], "State": "running", "Status": "Up 2 minutes",
         "Ports": []},
        {"Id": "2", "Names": ["/flagd"], "State": "running", "Status": "Up", "Ports": []},
        {"Id": "3", "Names": ["/opensearch"], "State": "running", "Status": "Up",
         "Ports": [{"PrivatePort": 9200, "PublicPort": 32771, "Type": "tcp"}]},
    ]
    details = {
        "1": {"RestartCount": 3, "State": {"Status": "running", "OOMKilled": True,
                                           "Health": {"Status": "unhealthy"}}},
        "3": {"RestartCount": 0, "State": {"Status": "running"}},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/containers/json":
            assert json.loads(request.url.params["filters"]) == {"network": ["opentelemetry-demo"]}
            return httpx.Response(200, json=containers)
        return httpx.Response(200, json=details[request.url.path.split("/")[2]])

    docker = Docker("/unused.sock", "opentelemetry-demo",
                    client=_client(handler, base_url="http://docker"))
    rows = docker.status()["containers"]
    assert [r["container"] for r in rows] == ["payment"]  # flagd and opensearch hidden
    assert rows[0] == {"container": "payment", "state": "running", "status": "Up 2 minutes",
                       "restarts": 3, "health": "unhealthy", "oom_killed": True, "exit_code": 0}
    assert docker.published_url("opensearch", 9200) == "http://localhost:32771"
