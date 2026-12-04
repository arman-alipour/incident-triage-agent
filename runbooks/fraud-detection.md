# fraud-detection

- **What it does:** Scores orders for fraud from Kafka events (Kotlin).
- **Calls:** kafka
- **Called by:** kafka (consumer)

## What to check
- Consumer lag, processing time per message, logs.
- Container status: state, health, restarts, OOM kills.
- Recent error logs.

## Triage notes
- If its own server spans fail or slow down, it is a likely root cause.
- If only its client spans to a dependency fail, look at that dependency first.
- Resource pressure (CPU, memory, restarts) can cause latency without errors.
