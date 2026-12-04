"""Scores a diagnosis against the answer key. Only the service and the fault type count."""

from __future__ import annotations

from typing import Any

from evals.scenarios import Scenario
from triage.agent import Diagnosis


def grade(scenario: Scenario, diagnosis: Diagnosis | None) -> dict[str, Any]:
    if diagnosis is None:
        return {"service_correct": False, "fault_type_correct": False, "false_alarm": False,
                "answered": False}
    service = diagnosis.root_cause_service
    if scenario.control:
        healthy = service == "none"
        return {"service_correct": healthy, "fault_type_correct": diagnosis.fault_type == "none",
                "false_alarm": not healthy, "answered": True}
    return {
        "service_correct": service in scenario.expected_services,
        "fault_type_correct": diagnosis.fault_type == scenario.fault_type,
        "false_alarm": False,
        "answered": True,
    }
