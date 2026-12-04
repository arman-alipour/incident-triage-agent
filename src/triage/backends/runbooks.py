"""Short per-service runbooks, written by hand in runbooks/<service>.md."""

from __future__ import annotations

from pathlib import Path

from triage.backends import BackendError


class Runbooks:
    def __init__(self, directory: Path):
        self.directory = directory

    def available(self) -> list[str]:
        return sorted(p.stem for p in self.directory.glob("*.md"))

    def get(self, service: str) -> dict[str, str]:
        path = self.directory / f"{service}.md"
        if not path.is_file():
            raise BackendError(
                f"no runbook for {service}; runbooks exist for: {', '.join(self.available())}"
            )
        return {"service": service, "runbook": path.read_text(encoding="utf-8")}
