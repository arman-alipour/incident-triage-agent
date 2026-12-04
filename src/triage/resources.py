"""CPU and memory per container, from the Docker stats receiver's metrics in Prometheus.

CPU comes from the cumulative CPU-time counter (container.cpu.usage.total, in nanoseconds):
rate(counter) / 1e7 is the percent of one core in use, 100 being one full core. The receiver's
container_cpu_utilization_ratio gauge is not used. On the stack this was built on (Docker Desktop,
Engine 29) it behaved as an average since the container started: four busy threads in one
container for six minutes moved it from 3 to 19, and it stayed there after the load stopped.

mem_pct is percent of the container's memory limit.
"""

from __future__ import annotations

import math
from typing import Any

# The counter's Prometheus name depends on how the collector's metrics were translated.
CPU_COUNTERS: tuple[str, ...] = (
    "container_cpu_usage_nanoseconds_total",
    "container_cpu_usage_total_nanoseconds_total",
    "container_cpu_usage_total",
)
CPU_GAUGE = "container_cpu_utilization_ratio"
MEM = "container_memory_percent_ratio"


def find_cpu_counter(names: list[str]) -> str | None:
    """The CPU-time counter's name, if Prometheus has it."""
    available = set(names)
    return next((name for name in CPU_COUNTERS if name in available), None)


def cpu_percent(counter: str, window: str) -> str:
    """PromQL for the percent of one core in use, averaged over the window."""
    return f"rate({counter}[{window}]) / 1e7"


def per_container(expr: str) -> str:
    """One series per container name, even if a recreated container left two series behind."""
    return f"max by (container_name) ({expr})"


def by_container(prom: Any, query: str, at: float | None = None) -> dict[str, float]:
    """Run an instant query and key the values by container_name. Hidden containers are already
    dropped by the Prometheus backend."""
    out: dict[str, float] = {}
    for row in prom.instant(query, at=at):
        name = row["labels"].get("container_name")
        value = row["value"]
        if name and not math.isnan(value):
            out[name] = round(value, 1)
    return out


def container_usage(prom: Any) -> dict[str, dict[str, float]]:
    """Per container: the average over the last 5 minutes, and the typical level, which is the
    median over the hour that ends 10 minutes ago. A median shrugs off a short spike in that hour.
    CPU is left out if Prometheus has no CPU-time counter."""
    queries: dict[str, str] = {}
    counter = find_cpu_counter(prom.metric_names())
    if counter:
        now = cpu_percent(counter, "5m")
        queries["cpu_pct"] = per_container(now)
        queries["cpu_pct_typical"] = per_container(
            f"quantile_over_time(0.5, ({now})[60m:1m] offset 10m)")
    queries["mem_pct"] = per_container(f"avg_over_time({MEM}[5m])")
    queries["mem_pct_typical"] = per_container(f"quantile_over_time(0.5, {MEM}[60m] offset 10m)")
    usage: dict[str, dict[str, float]] = {}
    for field, query in queries.items():
        for name, value in by_container(prom, query).items():
            usage.setdefault(name, {})[field] = value
    return usage
