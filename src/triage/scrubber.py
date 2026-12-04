"""Removes every trace of the fault-injection system from tool results before the model sees them.

The OpenTelemetry demo injects faults with feature flags, and its own telemetry names them:
the product catalog sets its span status to "Error: Product Catalog Fail Feature Flag Enabled",
OpenFeature hooks add `feature_flag.*` span events carrying the flag key, the recommendation service
sets `demo.feature_flag.recommendation_cache`, checkout logs "FeatureFlag 'kafkaQueueProblems'
is activated", and the ad service logs "High CPU-Load problempattern enabled" while its CPU fault
runs. Without this module the agent could read the answer instead of finding it.

Matches are deleted, not replaced with a marker: a "[redacted]" token next to an error would
itself point at the fault.
"""

from __future__ import annotations

import re
from typing import Any

from triage.services import HIDDEN

# Every flag the OpenTelemetry demo defines in release 3.1.0 (its flagd configuration).
FLAG_NAMES: tuple[str, ...] = (
    "adFailure",
    "adHighCpu",
    "adManualGc",
    "aiRunawayAgent",
    "aiSlowResponse",
    "cartFailure",
    "emailMemoryLeak",
    "emitRawPii",
    "failedReadinessProbe",
    "imageSlowLoad",
    "intlShippingSlowdown",
    "kafkaQueueProblems",
    "loadGeneratorFloodHomepage",
    "paymentFailure",
    "paymentUnreachable",
    "productCatalogFailure",
    "productCatalogLockContention",
    "recommendationCacheFailure",
)

# Substrings that mark a key or attribute as part of the flag system.
_KEY_MARKERS: tuple[str, ...] = ("feature_flag", "featureflag", "feature.flag", "flagd", "ofrep")

_FLAG = r"feature\s*[-_ .]?\s*flags?"
_NAME = "|".join(sorted(FLAG_NAMES, key=len, reverse=True))

# Ordered: specific sentences first, then the generic words they are made of.
_TEXT_PATTERNS: tuple[re.Pattern[str], ...] = (
    # The ad service logs "High CPU-Load problempattern enabled" on every request while its CPU
    # fault runs.
    re.compile(
        r"(?:high\s*cpu[-\s]*load\s*)?problem\s*pattern\s*(?:is\s+)?(?:enabled|activated)?",
        re.IGNORECASE,
    ),
    # "Fail Feature Flag Enabled", "Feature Flag adManualGc enabled",
    # "Warning: FeatureFlag 'kafkaQueueProblems' is activated", "FeatureFlag 'x' is enabled"
    re.compile(
        rf"(?:warning:\s*)?(?:fail\s+)?{_FLAG}\s*['\"]?(?:{_NAME})?['\"]?\s*"
        r"(?:is\s+)?(?:enabled|activated|turned\s+on)",
        re.IGNORECASE,
    ),
    re.compile(rf"(?<![A-Za-z0-9])(?:{_NAME})(?![A-Za-z0-9])", re.IGNORECASE),
    re.compile(_FLAG, re.IGNORECASE),
    re.compile(r"flagd[\w-]*", re.IGNORECASE),
    re.compile(r"ofrep", re.IGNORECASE),
)

_SERVICE_KEYS: tuple[str, ...] = ("service", "serviceName", "service_name", "service.name")
_NAME_KEYS: tuple[str, ...] = ("key", "name", "event")


def scrub_text(text: str) -> str:
    """Delete flag names and flag wording from free text."""
    for pattern in _TEXT_PATTERNS:
        text = pattern.sub("", text)
    # Tidy what deletion leaves behind: doubled spaces, empty quotes, stray separators.
    text = re.sub(r"(['\"])\s*\1", "", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"\s+([.,;:])", r"\1", text)
    return re.sub(r"^[\s,.;:]+", "", text).strip()


def is_flag_marker(value: str) -> bool:
    """True if a key or name belongs to the flag system."""
    lowered = value.lower()
    if any(marker in lowered for marker in _KEY_MARKERS):
        return True
    return any(name.lower() == lowered for name in FLAG_NAMES)


def _drop_dict(item: dict[str, Any]) -> bool:
    body = item.get("body")
    if isinstance(body, str) and body.strip() and not scrub_text(body):
        return True  # a log line that said nothing but fault-system chatter; an empty one would hint
    for key in _SERVICE_KEYS:
        value = item.get(key)
        if isinstance(value, str) and value in HIDDEN:
            return True
    for key in _NAME_KEYS:
        value = item.get(key)
        if isinstance(value, str) and is_flag_marker(value):
            return True
    return False


def scrub(value: Any) -> Any:
    """Recursively clean a JSON-like value. Returns a new object; the input is not modified."""
    if isinstance(value, str):
        return scrub_text(value)
    if isinstance(value, dict):
        return {
            scrub_text(str(k)): scrub(v)
            for k, v in value.items()
            if not is_flag_marker(str(k))
        }
    if isinstance(value, (list, tuple)):
        return [
            scrub(item)
            for item in value
            if not (isinstance(item, dict) and _drop_dict(item))
        ]
    return value
