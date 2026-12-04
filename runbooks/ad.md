# ad

- **What it does:** Serves contextual ads to the storefront (Java, gRPC).
- **Calls:** none
- **Called by:** frontend

## What to check
- GetAds error ratio and latency, JVM runtime metrics.
- Container status: state, health, restarts, OOM kills.
- Recent error logs.

## Triage notes
- If its own server spans fail or slow down, it is a likely root cause.
- If only its client spans to a dependency fail, look at that dependency first.
- Resource pressure (CPU, memory, restarts) can cause latency without errors.
