"""Per-service error ratio, p95 latency, request rate, CPU and memory at the moment the alert fires.

"now" is the 5 minutes before the alert; "before" is the 15 minutes before that. Both baselines
read the same snapshot, so they see the same numbers. CPU and memory come from the container of
the same name, so data stores without span metrics (astronomy-db, valkey-cart) still get a row.
"""

from __future__ import annotations

import math
from typing import Any

from triage.backends.prometheus import Prometheus
from triage.resources import MEM, by_container, cpu_percent, find_cpu_counter, per_container
from triage.services import SERVICES

CALLS = "traces_span_metrics_calls_total"
BUCKETS = "traces_span_metrics_duration_milliseconds_bucket"
SERVER = 'span_kind="SPAN_KIND_SERVER"'
ERROR = 'status_code="STATUS_CODE_ERROR"'


def _queries(window: str) -> dict[str, str]:
    requests = f"sum by (service_name) (rate({CALLS}{{{SERVER}}}[{window}]))"
    errors = f"sum by (service_name) (rate({CALLS}{{{SERVER},{ERROR}}}[{window}]))"
    return {
        "rps": requests,
        "error_ratio": f"({errors}) / ({requests})",
        "p95_ms": (
            "histogram_quantile(0.95, sum by (le, service_name) "
            f"(rate({BUCKETS}{{{SERVER}}}[{window}])))"
        ),
    }


def _resource_queries(window: str, cpu_counter: str | None) -> dict[str, str]:
    queries = {"mem_pct": per_container(f"avg_over_time({MEM}[{window}])")}
    if cpu_counter:
        queries["cpu_pct"] = per_container(cpu_percent(cpu_counter, window))
    return queries


def _by_service(prom: Prometheus, query: str, at: float) -> dict[str, float]:
    out = {}
    for row in prom.instant(query, at=at):
        value = row["value"]
        out[row["labels"].get("service_name", "")] = 0.0 if math.isnan(value) else value
    return out


def service_snapshot(prom: Prometheus, alert_time: float) -> list[dict[str, Any]]:
    now = {name: _by_service(prom, q, alert_time) for name, q in _queries("5m").items()}
    before = {name: _by_service(prom, q, alert_time - 300) for name, q in _queries("15m").items()}
    cpu_counter = find_cpu_counter(prom.metric_names())
    usage_now = {name: by_container(prom, q, alert_time)
                 for name, q in _resource_queries("5m", cpu_counter).items()}
    usage_before = {name: by_container(prom, q, alert_time - 300)
                    for name, q in _resource_queries("15m", cpu_counter).items()}
    rows = []
    for service in SERVICES:
        row: dict[str, Any] = {"service": service}
        if service in now["rps"] or service in before["rps"]:
            row.update({
                "rps_now": round(now["rps"].get(service, 0.0), 3),
                "error_ratio_now": round(now["error_ratio"].get(service, 0.0), 4),
                "error_ratio_before": round(before["error_ratio"].get(service, 0.0), 4),
                "p95_ms_now": round(now["p95_ms"].get(service, 0.0), 1),
                "p95_ms_before": round(before["p95_ms"].get(service, 0.0), 1),
            })
        for name in ("cpu_pct", "mem_pct"):
            if service in usage_now.get(name, {}) and service in usage_before.get(name, {}):
                row[f"{name}_now"] = usage_now[name][service]
                row[f"{name}_before"] = usage_before[name][service]
        if len(row) > 1:  # skip services with no data at all (kafka in minimal mode)
            rows.append(row)
    return rows
