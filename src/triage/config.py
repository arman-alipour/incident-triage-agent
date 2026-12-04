"""Runtime settings, read from environment variables (see .env.example)."""

from __future__ import annotations

import os
from dataclasses import dataclass, fields, replace
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def _parse(value: str, current: object) -> object:
    """Convert an env var string to the type of the field's default."""
    if isinstance(current, bool):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    if isinstance(current, int):
        return int(value)
    if isinstance(current, float):
        return float(value)
    if isinstance(current, Path):
        return Path(value)
    return value


@dataclass(frozen=True)
class Settings:
    # Model access
    provider: str = "anthropic"  # "anthropic" or "bedrock"
    model: str = "claude-sonnet-5-5"
    aws_region: str = "us-east-1"

    # Telemetry backends of the OpenTelemetry demo (release 3.1.0)
    prometheus_url: str = "http://localhost:9090"
    jaeger_url: str = "http://localhost:8080/jaeger/ui"
    opensearch_url: str = ""  # empty = look up the published port through Docker
    opensearch_index: str = "otel-logs-*"
    docker_socket: str = "/var/run/docker.sock"
    docker_network: str = "opentelemetry-demo"

    # Agent limits
    max_tool_rounds: int = 10
    run_token_budget: int = 250_000
    max_output_tokens: int = 2048
    tool_timeout_s: float = 10.0
    max_result_bytes: int = 4096
    prompt_caching: bool = True

    # Files
    runbook_dir: Path = REPO_ROOT / "runbooks"
    runs_dir: Path = REPO_ROOT / "runs"

    @classmethod
    def from_env(cls, **overrides: object) -> Settings:
        """Build settings from TRIAGE_<FIELD> environment variables, then apply overrides."""
        base = cls()
        values: dict[str, object] = {}
        for f in fields(cls):
            raw = os.environ.get(f"TRIAGE_{f.name.upper()}")
            if raw is not None:
                values[f.name] = _parse(raw, getattr(base, f.name))
        values.update(overrides)
        return replace(base, **values)
