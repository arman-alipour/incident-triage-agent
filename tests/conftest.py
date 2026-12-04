from __future__ import annotations

from pathlib import Path

import pytest
from fakes import FakeDocker, FakeJaeger, FakeOpenSearch, FakePrometheus

from triage.backends.runbooks import Runbooks
from triage.config import Settings
from triage.tools import Toolbox

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(runbook_dir=ROOT / "runbooks", runs_dir=tmp_path / "runs",
                    tool_timeout_s=2.0)


@pytest.fixture
def toolbox(settings: Settings) -> Toolbox:
    return Toolbox(settings, FakePrometheus(), FakeJaeger(), FakeOpenSearch(), FakeDocker(),
                   Runbooks(settings.runbook_dir))
