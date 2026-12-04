from __future__ import annotations

import json
from pathlib import Path

import pytest
from fakes import DIAGNOSIS, FakeClient, FakeFlagService, FakePrometheus, response, text, tool_use

from evals import baselines
from evals.flags import FlagController, FlagError
from evals.grader import grade
from evals.harness import plan_windows
from evals.leak_check import check_run
from evals.report import summarize
from evals.scenarios import Scenario, load
from evals.snapshot import service_snapshot
from triage.agent import Diagnosis
from triage.scrubber import FLAG_NAMES
from triage.tools import SUBMIT

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = Path(__file__).parent / "fixtures" / "demo.flagd.json"


def _row(service: str, err_now=0.0, err_before=0.0, p95_now=100.0, p95_before=100.0) -> dict:
    return {"service": service, "rps_now": 1.0, "error_ratio_now": err_now,
            "error_ratio_before": err_before, "p95_ms_now": p95_now, "p95_ms_before": p95_before}


def test_answer_key_is_consistent() -> None:
    key = load(ROOT / "config" / "scenarios.yaml")
    assert len(key.scenarios) == 7  # cart-failure is off: its fault has no user-facing symptom
    for scenario in key.scenarios:
        assert scenario.flag in FLAG_NAMES  # the scrubber knows every injected flag
    assert {s.name for s in key.setups} >= {"deterministic", "no-tools-sonnet", "agent-sonnet"}
    windows = plan_windows(key, None)
    assert sum(1 for w in windows if w.control) == key.control_windows
    runs_per_setup = sum(w.runs_per_setup for w in windows)
    assert runs_per_setup == 45  # 7 faults and 2 no-fault windows, 5 runs each


def test_deterministic_baseline() -> None:
    errors = [_row("checkout", 0.20, 0.0), _row("payment", 0.45, 0.0)]
    assert baselines.deterministic(errors).root_cause_service == "payment"
    slow = [_row("shipping", p95_now=5200, p95_before=40), _row("checkout", p95_now=5400, p95_before=300)]
    diagnosis = baselines.deterministic(slow)
    assert (diagnosis.root_cause_service, diagnosis.fault_type) == ("shipping", "latency")
    quiet = [_row("cart", 0.005, 0.0, 110, 100)]
    assert baselines.deterministic(quiet).root_cause_service == "none"


def test_deterministic_ignores_small_latency_rises() -> None:
    # 2.6x slower but only 86 ms: a few slow calls on a quiet service, as seen in a control window
    noisy = [_row("payment", p95_now=140, p95_before=54)]
    assert baselines.deterministic(noisy).root_cause_service == "none"


def test_deterministic_reads_cpu_and_memory() -> None:
    busy = [_row("product-catalog", p95_now=1800, p95_before=840),
            {**_row("ad"), "cpu_pct_now": 390.0, "cpu_pct_before": 3.1},
            {"service": "astronomy-db", "cpu_pct_now": 4.5, "cpu_pct_before": 4.4}]
    diagnosis = baselines.deterministic(busy)
    assert (diagnosis.root_cause_service, diagnosis.fault_type) == ("ad", "cpu")
    leak = [{**_row("email"), "mem_pct_now": 92.0, "mem_pct_before": 40.0,
             "cpu_pct_now": 2.0, "cpu_pct_before": 2.0}]
    diagnosis = baselines.deterministic(leak)
    assert (diagnosis.root_cause_service, diagnosis.fault_type) == ("email", "memory")


def test_deterministic_cpu_jump_beats_a_bystanders_latency() -> None:
    # from a real run: ad's busy threads slowed payment about 8x while ad's CPU went 5 -> 245
    rows = [{**_row("payment", p95_now=320, p95_before=40), "cpu_pct_now": 27.0, "cpu_pct_before": 26.0},
            {**_row("ad"), "cpu_pct_now": 245.0, "cpu_pct_before": 5.0},
            {**_row("product-catalog"), "cpu_pct_now": 38.0, "cpu_pct_before": 36.0}]
    diagnosis = baselines.deterministic(rows)
    assert (diagnosis.root_cause_service, diagnosis.fault_type) == ("ad", "cpu")
    small = [{**_row("product-catalog"), "cpu_pct_now": 70.0, "cpu_pct_before": 36.0}]
    assert baselines.deterministic(small).root_cause_service == "none"  # +34 points, under the floor


def test_snapshot_has_span_and_container_numbers() -> None:
    def rows(label: str, values: dict[str, float]) -> list[dict]:
        return [{"labels": {label: name}, "value": value} for name, value in values.items()]

    prom = FakePrometheus(instant_rows={
        "container_cpu_usage_nanoseconds_total[5m]": rows("container_name", {"ad": 390.0, "astronomy-db": 4.5}),
        "container_cpu_usage_nanoseconds_total[15m]": rows("container_name", {"ad": 3.1, "astronomy-db": 4.4}),
        "container_memory_percent_ratio": rows("container_name", {"ad": 52.0}),
        "histogram_quantile": rows("service_name", {"ad": 130.0}),
        "STATUS_CODE_ERROR": rows("service_name", {"ad": float("nan")}),
        "traces_span_metrics_calls_total": rows("service_name", {"ad": 0.2}),
    })
    snapshot = {row["service"]: row for row in service_snapshot(prom, alert_time=1000.0)}
    assert snapshot["ad"]["cpu_pct_now"] == 390.0 and snapshot["ad"]["cpu_pct_before"] == 3.1
    assert snapshot["ad"]["error_ratio_now"] == 0.0 and snapshot["ad"]["p95_ms_now"] == 130.0
    assert snapshot["astronomy-db"] == {"service": "astronomy-db", "cpu_pct_now": 4.5,
                                        "cpu_pct_before": 4.4}  # no span metrics, still a row
    assert "kafka" not in snapshot  # no data at all
    assert {at for _, at in prom.instant_queries} == {1000.0, 700.0}


def test_no_tools_baseline_offers_only_submit() -> None:
    client = FakeClient([response(tool_use("t1", SUBMIT, DIAGNOSIS))])
    result = baselines.no_tools(client, "claude-sonnet-5-5", "checkout errors", [_row("payment")])
    call = client.messages.calls[0]
    assert "tool_choice" not in call  # forcing a tool is rejected for thinking models
    assert [t["name"] for t in call["tools"]] == [SUBMIT]
    assert result.status == "diagnosed" and result.diagnosis.root_cause_service == "payment"


def test_no_tools_baseline_reminds_once() -> None:
    client = FakeClient([response(text("probably payment"), stop_reason="end_turn"),
                         response(tool_use("t1", SUBMIT, DIAGNOSIS))])
    result = baselines.no_tools(client, "claude-sonnet-5-5", "checkout errors", [_row("payment")])
    assert result.status == "diagnosed"
    assert len(client.messages.calls) == 2


def test_grader() -> None:
    fault = Scenario(id="p", alert="a", flag="paymentFailure", variant="50%",
                     expected_services=("payment",), fault_type="error")
    control = Scenario(id="c", alert="", control=True)
    right = Diagnosis("payment", "error", "", [], "", "high")
    wrong = Diagnosis("checkout", "latency", "", [], "", "low")
    none = Diagnosis("none", "none", "", [], "", "high")
    assert grade(fault, right)["service_correct"] and grade(fault, right)["fault_type_correct"]
    assert not grade(fault, wrong)["service_correct"]
    assert grade(control, none) == {"service_correct": True, "fault_type_correct": True,
                                    "false_alarm": False, "answered": True}
    assert grade(control, right)["false_alarm"]
    assert grade(fault, None)["answered"] is False


def test_leak_check_flags_a_dirty_run() -> None:
    clean = {"alert": "checkout error rate above 5%",
             "tool_calls": [{"content": '{"message":"Error: Product Catalog"}'}]}
    dirty = {"alert": "x", "tool_calls": [{"content": '{"k":"feature_flag.key=adFailure"}'}]}
    assert check_run(clean) == []
    assert set(check_run(dirty)) == {"feature_flag", "adFailure"}


def _flags() -> dict:
    return json.loads(FIXTURE.read_text())["flags"]


def _controller(service: FakeFlagService) -> FlagController:
    return FlagController(service.UI, service.FLAGD, client=service.client())


def test_flag_controller_sets_resets_and_restores() -> None:
    service = FakeFlagService(_flags())
    flags = _controller(service)
    original = json.dumps(service.flags, sort_keys=True)

    flags.set("paymentFailure", "50%")
    assert flags.active() == {"paymentFailure": "50%"}
    assert flags.wait_until_served("paymentFailure", "50%", timeout_s=0) is True
    with pytest.raises(FlagError):
        flags.set("paymentFailure", "60%")
    with pytest.raises(FlagError):
        flags.set("noSuchFlag", "on")
    flags.reset()
    assert flags.active() == {}
    flags.set("adHighCpu", "on")
    flags.restore()
    assert json.dumps(service.flags, sort_keys=True) == original


def test_targeting_flag_switches_its_rule_like_the_flag_ui() -> None:
    service = FakeFlagService(_flags())
    flags = _controller(service)
    flags.set("productCatalogFailure", "on")
    rule = service.flags["productCatalogFailure"]["targeting"]["if"]
    assert rule[1:] == ["on", "off"]  # "then" branch on, default untouched
    assert service.flags["productCatalogFailure"]["defaultVariant"] == "off"
    assert flags.wait_until_served("productCatalogFailure", "on", timeout_s=0) is True
    flags.reset()
    assert service.flags["productCatalogFailure"]["targeting"]["if"][1] == "off"


def test_fault_that_flagd_never_serves_is_reported() -> None:
    service = FakeFlagService(_flags(), lag=True)
    flags = _controller(service)
    flags.set("paymentFailure", "50%")
    assert flags.wait_until_served("paymentFailure", "50%", timeout_s=0.1, poll_s=0.05) is False
    unverified = FlagController(service.UI, None, client=service.client())
    assert unverified.wait_until_served("paymentFailure", "50%") is None


def test_report_tables() -> None:
    def record(setup, scenario, correct, control=False, fault="error"):
        return {"kind": "eval", "setup": setup, "scenario": scenario, "control": control,
                "expected_fault_type": fault, "status": "diagnosed", "latency_s": 10.0,
                "cost_usd": 0.01, "tool_calls": [{}, {}], "leaks": [],
                "grade": {"service_correct": correct, "fault_type_correct": correct,
                          "false_alarm": control and not correct, "answered": True}}

    records = [record("agent", "p", True), record("agent", "c", True, control=True),
               record("agent", "m", False, fault="memory"),
               {**record("agent", "p", True), "leaks": ["flagd"]}]
    table = summarize(records)
    assert "| agent | 50% (1/2) |" in table
    assert "| 1 |" in table  # one leak-invalid run, excluded from accuracy
    assert "memory" in table
    assert "skipped" not in table
    skipped = [{"kind": "skipped_window", "scenario": "payment-failure"}]
    assert "skipped because span metrics went stale before the alert: 1 (payment-failure)" in \
        summarize(records, skipped)


def test_fixture_matches_scenarios() -> None:
    flags = json.loads(FIXTURE.read_text())["flags"]
    key = load(ROOT / "config" / "scenarios.yaml")
    for scenario in key.scenarios:
        assert scenario.variant in flags[scenario.flag]["variants"], scenario.id
