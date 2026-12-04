from __future__ import annotations

from triage.prompts import system_prompt

NAMES = ["container_cpu_usage_nanoseconds_total", "container_cpu_utilization_ratio",
         "container_memory_percent_ratio"]


def test_cpu_comes_from_the_counter_when_prometheus_has_it() -> None:
    text = system_prompt(10, NAMES)
    assert "rate(container_cpu_usage_nanoseconds_total[5m]) / 1e7" in text
    catalog = text.split("Other metric names available in Prometheus:\n")[1]
    assert "container_cpu_utilization_ratio" not in catalog  # only named in the warning


def test_without_the_counter_the_prompt_explains_the_gauge() -> None:
    text = system_prompt(10, ["container_memory_percent_ratio"])
    assert "100 means one full CPU core" in text
    assert "rate(" not in text.split("Container metrics")[1]


def test_false_alarm_rule_covers_problems_that_already_ended() -> None:
    text = system_prompt(10)
    assert "had already stopped before those" in text
