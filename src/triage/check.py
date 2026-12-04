"""Stack check: can the agent reach every backend, and does the data look the way the code expects?

Run with `make check` after starting the demo. Prints one line per backend.
"""

from __future__ import annotations

import os
import sys

from triage.backends import BackendError
from triage.config import Settings
from triage.resources import find_cpu_counter
from triage.tools import Toolbox

CALLS = 'traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER"}'


def main() -> int:
    settings = Settings.from_env()
    toolbox = Toolbox.from_settings(settings)
    failures = 0

    def report(name: str, ok: bool, detail: str) -> None:
        nonlocal failures
        failures += 0 if ok else 1
        print(f"[{'ok' if ok else 'FAIL'}] {name:<11} {detail}")

    try:
        rows = toolbox.prometheus.instant(f"sum by (service_name) (rate({CALLS}[5m]))")
        services = sorted(r["labels"].get("service_name", "?") for r in rows)
        report("prometheus", bool(services),
               f"{len(services)} services with span metrics: {', '.join(services)}")
        catalog = toolbox.prometheus.metric_catalog()
        report("metrics", bool(catalog), f"{len(catalog)} metric names in the catalog, e.g. "
               f"{', '.join(c for c in catalog if c.startswith('container_'))[:200]}")
        counter = find_cpu_counter(toolbox.prometheus.metric_names())
        report("cpu", counter is not None, f"current CPU from {counter}" if counter else
               "no CPU-time counter found, so get_service_status will leave CPU out")
    except BackendError as exc:
        report("prometheus", False, f"{exc} ({settings.prometheus_url})")

    try:
        result = toolbox.call("search_traces", 
            {"service": "frontend", "errors_only": False, "minutes": 5, "limit": 5})
        report("jaeger", result["traces_examined"] > 0,
               f"{result['traces_examined']} frontend traces in the last 5 minutes")
    except BackendError as exc:
        report("jaeger", False, f"{exc} ({settings.jaeger_url})")

    try:
        result = toolbox.call("search_logs", 
            {"service": "cart", "text": "", "minutes": 15, "limit": 10})
        report("opensearch", result["matches_total"] > 0,
               f"{result['matches_total']} cart log lines in the last 15 minutes")
    except BackendError as exc:
        report("opensearch", False, str(exc))

    try:
        containers = toolbox.call("get_service_status", {})["containers"]
        running = sum(1 for c in containers if c["state"] == "running")
        report("docker", running > 0, f"{running}/{len(containers)} containers running")
    except BackendError as exc:
        report("docker", False, f"{exc} ({settings.docker_socket})")

    key_set = bool(os.environ.get("ANTHROPIC_API_KEY")) or settings.provider == "bedrock"
    report("model", key_set, f"provider={settings.provider} model={settings.model}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
