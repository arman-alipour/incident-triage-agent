"""Loads the answer key (config/scenarios.yaml)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from triage.services import DIAGNOSIS_SERVICES, FAULT_TYPES


@dataclass(frozen=True)
class Scenario:
    id: str
    alert: str
    flag: str | None = None
    variant: str | None = None
    expected_services: tuple[str, ...] = ("none",)
    fault_type: str = "none"
    control: bool = False
    runs_per_setup: int = 5


@dataclass(frozen=True)
class Setup:
    name: str
    kind: str  # deterministic | no_tools | agent
    model: str | None = None
    prompt_caching: bool = True


@dataclass
class AnswerKey:
    flag_ui_url: str
    flagd_url: str | None
    warmup_seconds: int
    cooldown_seconds: int
    seed: int
    setups: list[Setup]
    scenarios: list[Scenario]
    control_windows: int
    control_runs: int
    alert_pool: list[str] = field(default_factory=list)


def _check(scenario: dict[str, Any]) -> None:
    unknown = set(scenario["expected_services"]) - set(DIAGNOSIS_SERVICES)
    if unknown:
        raise ValueError(f"{scenario['id']}: unknown expected services {sorted(unknown)}")
    if scenario["fault_type"] not in FAULT_TYPES:
        raise ValueError(f"{scenario['id']}: unknown fault type {scenario['fault_type']}")


def load(path: Path) -> AnswerKey:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    runs = int(data.get("runs_per_setup", 5))
    scenarios = []
    for item in data["scenarios"]:
        if not item.get("enabled", True):
            continue
        _check(item)
        scenarios.append(Scenario(
            id=item["id"],
            alert=item["alert"],
            flag=item["flag"],
            variant=str(item["variant"]),
            expected_services=tuple(item["expected_services"]),
            fault_type=item["fault_type"],
            runs_per_setup=int(item.get("runs_per_setup", runs)),
        ))
    setups = []
    for item in data["setups"]:
        if item["kind"] not in {"deterministic", "no_tools", "agent"}:
            raise ValueError(f"setup {item['name']}: unknown kind {item['kind']}")
        setups.append(Setup(name=item["name"], kind=item["kind"], model=item.get("model"),
                            prompt_caching=bool(item.get("prompt_caching", True))))
    flag_ui_url = os.environ.get("TRIAGE_FLAG_UI_URL") or data.get(
        "flag_ui_url", "http://localhost:8080/feature")
    flagd_url = os.environ.get("TRIAGE_FLAGD_URL") or data.get("flagd_url") or None
    control = data.get("control") or {}
    return AnswerKey(
        flag_ui_url=flag_ui_url,
        flagd_url=flagd_url,
        warmup_seconds=int(data.get("warmup_seconds", 300)),
        cooldown_seconds=int(data.get("cooldown_seconds", 300)),
        seed=int(data.get("seed", 7)),
        setups=setups,
        scenarios=scenarios,
        control_windows=int(control.get("windows", 0)),
        control_runs=int(control.get("runs_per_setup", runs)),
        alert_pool=sorted({s.alert for s in scenarios}),
    )
