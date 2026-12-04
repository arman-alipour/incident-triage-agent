# kafka

- **What it does:** Message broker carrying order events from checkout to accounting and fraud-detection.
- **Calls:** none
- **Called by:** checkout (producer), accounting and fraud-detection (consumers)

## What to check
- Producer send latency in checkout spans, consumer lag, broker container health.
- Container status: state, health, restarts, OOM kills.
- Recent error logs.

## Triage notes
- If its own server spans fail or slow down, it is a likely root cause.
- If only its client spans to a dependency fail, look at that dependency first.
- Resource pressure (CPU, memory, restarts) can cause latency without errors.
