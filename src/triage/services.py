"""Service names the agent may query or blame, as reported in telemetry (service.name).

Taken from the OpenTelemetry demo release 3.1.0 compose files. The flag service (flagd, flagd-ui)
is deliberately absent: the agent must find faults from symptoms, never from the fault switch.
"""

from __future__ import annotations

# Application services and the data stores they depend on.
SERVICES: tuple[str, ...] = (
    "accounting",
    "ad",
    "astronomy-db",
    "cart",
    "checkout",
    "currency",
    "email",
    "fraud-detection",
    "frontend",
    "frontend-proxy",
    "image-provider",
    "kafka",
    "payment",
    "product-catalog",
    "quote",
    "recommendation",
    "shipping",
    "valkey-cart",
)

# Never shown to the agent, in any tool. Telemetry from these is dropped before it reaches the model.
HIDDEN: frozenset[str] = frozenset(
    {
        "flagd",
        "flagd-ui",
        "load-generator",  # the traffic source; it also reads flag values over OFREP
        "telemetry-docs",
        "otel-collector",
        "jaeger",
        "grafana",
        "prometheus",
        "opensearch",
        "opamp-server",
    }
)

# Answers the agent can give in submit_diagnosis. "none" means no fault found.
DIAGNOSIS_SERVICES: tuple[str, ...] = (*SERVICES, "none")

FAULT_TYPES: tuple[str, ...] = ("error", "latency", "cpu", "memory", "queue", "none")


def is_visible(service: str | None) -> bool:
    return bool(service) and service not in HIDDEN
