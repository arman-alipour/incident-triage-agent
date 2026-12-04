"""Read-only clients for the telemetry backends the agent investigates with."""


class BackendError(Exception):
    """A backend call failed in a way the model should hear about (bad query, unreachable)."""
