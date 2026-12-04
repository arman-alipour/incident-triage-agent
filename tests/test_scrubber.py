"""The scrubber against the strings the OpenTelemetry demo (3.1.0) actually emits under faults."""

from __future__ import annotations

import json

import pytest

from evals.leak_check import hits_in
from triage.scrubber import FLAG_NAMES, scrub, scrub_text

# Copied from the demo's source: product-catalog/main.go, checkout/main.go,
# fraud-detection/.../main.kt, ad/.../AdService.java, and an OFREP flag evaluation URL.
DEMO_STRINGS = [
    "Error: Product Catalog Fail Feature Flag Enabled",
    "Warning: FeatureFlag 'kafkaQueueProblems' is activated, overloading queue now.",
    "FeatureFlag 'kafkaQueueProblems' is enabled, sleeping 1 second",
    "Feature Flag adManualGc enabled, performing a manual gc now",
    "High CPU-Load problempattern enabled",
    "POST /ofrep/v1/evaluate/flags/paymentFailure",
    "flagd.evaluation.v1.Service/ResolveBoolean",
]


@pytest.mark.parametrize("raw", DEMO_STRINGS)
def test_demo_leak_strings_are_removed(raw: str) -> None:
    assert hits_in(scrub_text(raw)) == []


def test_symptom_survives_scrubbing() -> None:
    assert scrub_text("Error: Product Catalog Fail Feature Flag Enabled") == "Error: Product Catalog"
    payment = "Payment request failed. Invalid token. demo.user_context.loyalty_level=gold"
    assert scrub_text(payment) == payment


def test_every_flag_name_is_removed_in_any_case() -> None:
    for name in FLAG_NAMES:
        for variant in (name, name.lower(), name.upper()):
            assert hits_in(scrub_text(f"value={variant};")) == []


def test_jaeger_span_with_openfeature_event_is_cleaned() -> None:
    span = {
        "operationName": "oteldemo.ProductCatalogService/GetProduct",
        "tags": [
            {"key": "otel.status_code", "value": "ERROR"},
            {"key": "otel.status_description", "value": "Error: Product Catalog Fail Feature Flag Enabled"},
            {"key": "feature_flag.key", "value": "productCatalogFailure"},
            {"key": "demo.feature_flag.recommendation_cache", "value": True},
        ],
        "logs": [
            {"fields": [{"key": "event", "value": "feature_flag.evaluation"},
                        {"key": "feature_flag.variant", "value": "on"}]},
            {"fields": [{"key": "event", "value": "Error: Product Catalog Fail Feature Flag Enabled"}]},
        ],
    }
    cleaned = scrub(span)
    assert hits_in(json.dumps(cleaned)) == []
    keys = [t["key"] for t in cleaned["tags"]]
    assert keys == ["otel.status_code", "otel.status_description"]
    assert cleaned["tags"][1]["value"] == "Error: Product Catalog"


def test_hidden_services_and_flag_keys_are_dropped() -> None:
    data = {
        "rows": [{"service": "flagd", "x": 1}, {"serviceName": "load-generator"},
                 {"service": "payment", "x": 2}],
        "shipping.feature_flag.evaluated": True,
        "feature_flag_key": "intlShippingSlowdown",
    }
    assert scrub(data) == {"rows": [{"service": "payment", "x": 2}]}


def test_log_lines_that_were_only_fault_chatter_are_dropped() -> None:
    lines = [{"severity": "INFO", "body": "High CPU-Load problempattern enabled"},
             {"severity": "INFO", "body": "Targeted ad request received for [binoculars]"}]
    assert scrub({"lines": lines}) == {"lines": [lines[1]]}
    assert hits_in("High CPU-Load problempattern enabled") == ["problempattern"]


def test_input_is_not_modified() -> None:
    data = {"tags": [{"key": "feature_flag.key", "value": "adFailure"}]}
    scrub(data)
    assert data["tags"][0]["value"] == "adFailure"
