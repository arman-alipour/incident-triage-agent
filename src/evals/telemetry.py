"""Is the telemetry pipeline itself healthy?

On the 8 GB laptop this was built on, the demo's collector sometimes stopped delivering span
metrics to Prometheus for minutes at a time, once without logging anything. A window like that
can't be diagnosed fairly: the baselines read only span metrics, so they would see nothing at all.
The harness waits for fresh span metrics before a window starts, and skips a window whose span
metrics have gone stale by the time the alert fires. Skipped windows are written to the results
file and counted in the report, so nothing disappears quietly.
"""

from __future__ import annotations

import time
from typing import Any

CALLS = 'traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER"}'
MAX_AGE_S = 150.0  # span metrics are flushed about once a minute; allow for one missed flush


def stale_services(prom: Any, at: float | None = None, max_age_s: float = MAX_AGE_S) -> list[str]:
    """Services that had span metrics in the last 30 minutes but whose newest sample is older than
    max_age_s, or gone, at `at` (default: now)."""
    now = time.time() if at is None else at
    expected = {row["labels"].get("service_name") for row in prom.instant(
        f"count by (service_name) (count_over_time({CALLS}[30m]))", at=at)}
    newest = {row["labels"].get("service_name"): row["value"] for row in prom.instant(
        f"max by (service_name) (timestamp({CALLS}))", at=at)}
    return sorted(s for s in expected if s and (s not in newest or now - newest[s] > max_age_s))


def wait_until_fresh(prom: Any, timeout_s: float, poll_s: float = 15.0) -> list[str]:
    """Poll until every service has fresh span metrics or the timeout passes. Returns the services
    that are still stale (empty when all is well)."""
    deadline = time.monotonic() + timeout_s
    while True:
        stale = stale_services(prom)
        if not stale or time.monotonic() >= deadline:
            return stale
        time.sleep(poll_s)
