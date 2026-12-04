from __future__ import annotations

import json
import time
from typing import Any

from fakes import FakeDocker, FakeJaeger, FakeOpenSearch, FakePrometheus

from triage.backends.runbooks import Runbooks
from triage.services import HIDDEN
from triage.tools import SUBMIT, TOOL_DEFINITIONS, Toolbox, fit, tool_definitions

# Keywords strict tool use rejects (see the structured outputs docs, JSON Schema limitations).
UNSUPPORTED = {"minimum", "maximum", "multipleOf", "minLength", "maxLength", "maxItems", "oneOf",
               "not"}


def _objects(schema: Any) -> list[dict[str, Any]]:
    found = []
    if isinstance(schema, dict):
        if schema.get("type") == "object":
            found.append(schema)
        for value in schema.values():
            found.extend(_objects(value))
    elif isinstance(schema, list):
        for value in schema:
            found.extend(_objects(value))
    return found


def _keys(schema: Any) -> set[str]:
    if isinstance(schema, dict):
        return set(schema) | {k for v in schema.values() for k in _keys(v)}
    if isinstance(schema, list):
        return {k for v in schema for k in _keys(v)}
    return set()


def test_every_tool_is_strict_and_closed() -> None:
    assert [t["name"] for t in TOOL_DEFINITIONS][-1] == SUBMIT
    for tool in TOOL_DEFINITIONS:
        assert tool["strict"] is True
        for obj in _objects(tool["input_schema"]):
            assert obj["additionalProperties"] is False
            assert set(obj["required"]) == set(obj["properties"])
        assert not (_keys(tool["input_schema"]) & UNSUPPORTED), tool["name"]


def test_enums_never_offer_hidden_services() -> None:
    text = json.dumps(TOOL_DEFINITIONS)
    for name in HIDDEN:
        assert f'"{name}"' not in text


def test_cache_breakpoint_only_on_last_tool() -> None:
    tools = tool_definitions(prompt_caching=True)
    assert "cache_control" in tools[-1]
    assert all("cache_control" not in t for t in tools[:-1])
    assert all("cache_control" not in t for t in tool_definitions(prompt_caching=False))
    assert "cache_control" not in TOOL_DEFINITIONS[-1]  # the shared definitions stay clean


def test_fit_drops_list_items_to_fit() -> None:
    payload = {"series": [{"labels": {"service_name": f"s{i}"}, "max": i} for i in range(200)]}
    text = fit(payload, 1000)
    assert len(text.encode()) <= 1000
    data = json.loads(text)
    assert data["items_dropped_to_fit"] > 0
    assert data["series"][0]["labels"]["service_name"] == "s0"


def test_results_are_scrubbed(toolbox: Toolbox) -> None:
    toolbox.prometheus.result = {"series": [{"labels": {"span_name": "x"},
                                             "note": "Fail Feature Flag Enabled"}]}
    outcome = toolbox.run_one("t1", "query_metrics", {"promql": "up", "minutes": 5})
    assert not outcome.is_error
    assert "Feature" not in outcome.content


def test_backend_errors_become_tool_errors(settings, toolbox: Toolbox) -> None:
    broken = Toolbox(settings, FakePrometheus(error="PromQL error: parse error"),
                     None, None, None, None)  # type: ignore[arg-type]
    outcome = broken.run_one("t1", "query_metrics", {"promql": "rate(", "minutes": 5})
    assert outcome.is_error
    assert "parse error" in outcome.content
    assert outcome.as_block()["is_error"] is True
    assert toolbox.run_one("t2", "no_such_tool", {}).is_error


def _usage_rows(values: dict[str, float]) -> list[dict[str, Any]]:
    return [{"labels": {"container_name": name}, "value": value} for name, value in values.items()]


USAGE = {  # first needle found in a query wins, so the typical-level needles come first
    "quantile_over_time(0.5, (rate(container_cpu_usage_nanoseconds_total[5m]) / 1e7)[60m:1m]":
        _usage_rows({"ad": 3.1, "payment": 12.5}),
    "rate(container_cpu_usage_nanoseconds_total[5m]) / 1e7": _usage_rows({"ad": 398.24, "payment": 12.8}),
    "quantile_over_time(0.5, container_memory": _usage_rows({"ad": 52.7, "payment": 40.0}),
    "avg_over_time(container_memory": _usage_rows({"ad": 55.0, "payment": float("nan")}),
}


def test_status_shows_cpu_and_memory_for_every_container(settings) -> None:
    box = Toolbox(settings, FakePrometheus(instant_rows=USAGE), FakeJaeger(), FakeOpenSearch(),
                  FakeDocker(("ad", "payment")), Runbooks(settings.runbook_dir))
    rows = {r["container"]: r for r in box.call("get_service_status", {})["containers"]}
    assert rows["ad"]["cpu_pct"] == 398.2 and rows["ad"]["cpu_pct_typical"] == 3.1
    assert rows["ad"]["mem_pct"] == 55.0 and rows["ad"]["mem_pct_typical"] == 52.7
    assert "mem_pct" not in rows["payment"]  # NaN is dropped, not reported as a number
    assert rows["payment"]["mem_pct_typical"] == 40.0


def test_status_leaves_cpu_out_without_the_cpu_time_counter(settings) -> None:
    prom = FakePrometheus(instant_rows=USAGE, names=["container_cpu_utilization_ratio",
                                                     "container_memory_percent_ratio"])
    box = Toolbox(settings, prom, FakeJaeger(), FakeOpenSearch(), FakeDocker(("ad",)),
                  Runbooks(settings.runbook_dir))
    row = box.call("get_service_status", {})["containers"][0]
    assert "cpu_pct" not in row and row["mem_pct"] == 55.0
    assert not any("container_cpu_utilization_ratio" in q for q, _ in prom.instant_queries)


def test_status_still_works_when_prometheus_fails(settings) -> None:
    box = Toolbox(settings, FakePrometheus(error="connection refused"), FakeJaeger(),
                  FakeOpenSearch(), FakeDocker(("ad",)), Runbooks(settings.runbook_dir))
    outcome = box.run_one("t1", "get_service_status", {})
    assert not outcome.is_error
    assert json.loads(outcome.content)["containers"][0]["container"] == "ad"


def test_status_for_the_whole_shop_fits_without_dropping_containers(settings) -> None:
    names = ("ad", "astronomy-db", "cart", "checkout", "currency", "email", "frontend",
             "frontend-proxy", "image-provider", "payment", "product-catalog", "quote",
             "recommendation", "shipping", "valkey-cart")
    usage = {needle: _usage_rows({n: 123.45 for n in names}) for needle in USAGE}
    box = Toolbox(settings, FakePrometheus(instant_rows=usage), FakeJaeger(), FakeOpenSearch(),
                  FakeDocker(names), Runbooks(settings.runbook_dir))
    outcome = box.run_one("t1", "get_service_status", {})
    assert len(json.loads(outcome.content)["containers"]) == len(names)
    assert "items_dropped_to_fit" not in outcome.content


def test_runbooks(toolbox: Toolbox) -> None:
    ok = toolbox.run_one("t1", "get_runbook", {"service": "payment"})
    assert "Charges credit cards" in ok.content
    missing = toolbox.run_one("t2", "get_runbook", {"service": "nope"})
    assert missing.is_error and "runbooks exist for" in missing.content


def test_run_many_runs_in_parallel_and_times_out(settings, toolbox: Toolbox) -> None:
    def slow(_: dict[str, Any]) -> Any:
        time.sleep(1.0)
        return {"ok": True}

    toolbox._handlers["get_service_status"] = slow
    started = time.perf_counter()
    outcomes = toolbox.run_many([(f"t{i}", "get_service_status", {}) for i in range(4)])
    assert time.perf_counter() - started < 2.5  # four 1 s calls in parallel
    assert [o.tool_use_id for o in outcomes] == ["t0", "t1", "t2", "t3"]
    assert not any(o.is_error for o in outcomes)
