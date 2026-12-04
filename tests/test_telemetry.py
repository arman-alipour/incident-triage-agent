from __future__ import annotations

from fakes import FakePrometheus

from evals.telemetry import stale_services, wait_until_fresh

AT = 10_000.0


def _prom(newest: dict[str, float]) -> FakePrometheus:
    def rows(values: dict[str, float]) -> list[dict]:
        return [{"labels": {"service_name": s}, "value": v} for s, v in values.items()]

    return FakePrometheus(instant_rows={
        "count_over_time(": rows({"checkout": 30, "payment": 30, "frontend": 30}),
        "timestamp(": rows(newest),
    })


def test_fresh_span_metrics_are_not_stale() -> None:
    prom = _prom({"checkout": AT - 30, "payment": AT - 70, "frontend": AT - 10})
    assert stale_services(prom, at=AT) == []


def test_old_or_missing_span_metrics_are_stale() -> None:
    prom = _prom({"checkout": AT - 30, "payment": AT - 600})  # frontend has no sample at all
    assert stale_services(prom, at=AT) == ["frontend", "payment"]


def test_wait_returns_what_is_still_stale_after_the_timeout() -> None:
    prom = _prom({"checkout": 0.0, "payment": 0.0, "frontend": 0.0})
    assert wait_until_fresh(prom, timeout_s=0) == ["checkout", "frontend", "payment"]
