"""The harness end to end with zero wait times, fake backends and a scripted model."""

from __future__ import annotations

import json
from pathlib import Path

import yaml
from fakes import DIAGNOSIS, FakeClient, FakeFlagService, response, tool_use

from evals import harness
from evals.flags import FlagController
from triage import tracelog
from triage.tools import SUBMIT

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = Path(__file__).parent / "fixtures" / "demo.flagd.json"


def _service(lag: bool = False) -> FakeFlagService:
    return FakeFlagService(json.loads(FIXTURE.read_text())["flags"], lag=lag)


def _run(tmp_path: Path, monkeypatch, toolbox, service: FakeFlagService, client: FakeClient) -> tuple[int, Path]:
    key = yaml.safe_load((ROOT / "config" / "scenarios.yaml").read_text())
    key.update(warmup_seconds=0, cooldown_seconds=0)
    key_path = tmp_path / "scenarios.yaml"
    key_path.write_text(yaml.safe_dump(key))
    monkeypatch.setattr(harness.Toolbox, "from_settings", classmethod(lambda cls, s: toolbox))
    monkeypatch.setattr(harness, "make_client", lambda settings: client)
    monkeypatch.setattr(harness, "make_flag_controller", lambda key, settings: FlagController(
        service.UI, service.FLAGD, client=service.client()))
    out = tmp_path / "eval.jsonl"
    code = harness.main(["--key", str(key_path), "--only", "payment-failure,control",
                         "--setups", "deterministic,agent-sonnet", "--runs", "1",
                         "--out", str(out)])
    return code, out


def test_harness_runs_grades_and_restores_flags(tmp_path: Path, monkeypatch, toolbox) -> None:
    service = _service()
    original = json.dumps(service.flags, sort_keys=True)
    client = FakeClient([response(tool_use(f"t{i}", SUBMIT, DIAGNOSIS)) for i in range(3)])
    code, out = _run(tmp_path, monkeypatch, toolbox, service, client)

    assert code == 0
    records = tracelog.read(out)
    assert len(records) == 6  # (1 fault window + 2 no-fault windows) x 2 setups x 1 run
    fault = [r for r in records if r["scenario"] == "payment-failure"]
    agent = next(r for r in fault if r["setup"] == "agent-sonnet")
    assert agent["grade"]["service_correct"] is True
    assert agent["leaks"] == []
    controls = [r for r in records if r["control"] and r["setup"] == "agent-sonnet"]
    assert all(r["grade"]["false_alarm"] for r in controls)  # fake model always blames payment
    assert all(r["alert"] for r in records)
    assert json.dumps(service.flags, sort_keys=True) == original


def test_harness_skips_a_window_whose_span_metrics_went_stale(tmp_path: Path, monkeypatch,
                                                             toolbox) -> None:
    monkeypatch.setattr(harness, "wait_until_fresh", lambda prom, timeout: [])
    monkeypatch.setattr(harness, "stale_services", lambda prom, at=None: ["payment"])
    service = _service()
    client = FakeClient([])  # no model calls may happen in a skipped window
    code, out = _run(tmp_path, monkeypatch, toolbox, service, client)

    assert code == 0
    records = tracelog.read(out)
    assert {r["kind"] for r in records} == {"skipped_window"}
    assert len(records) == 3 and all(r["stale_services"] == ["payment"] for r in records)
    assert client.messages.calls == []


def test_harness_stops_when_a_fault_never_goes_live(tmp_path: Path, monkeypatch, toolbox) -> None:
    monkeypatch.setattr(FlagController, "wait_until_served", lambda self, f, v: False)
    service = _service()
    original = json.dumps(service.flags, sort_keys=True)
    client = FakeClient([response(tool_use(f"t{i}", SUBMIT, DIAGNOSIS)) for i in range(3)])
    code, out = _run(tmp_path, monkeypatch, toolbox, service, client)

    assert code == 1
    assert not any(r["scenario"] == "payment-failure" for r in tracelog.read(out))
    assert json.dumps(service.flags, sort_keys=True) == original
