# accounting

- **What it does:** Consumes order events from Kafka and records them in the database.
- **Calls:** kafka, astronomy-db
- **Called by:** kafka (consumer)

## What to check
- Consumer lag on the orders topic, processing errors in logs.
- Container status: state, health, restarts, OOM kills.
- Recent error logs.

## Triage notes
- If its own server spans fail or slow down, it is a likely root cause.
- If only its client spans to a dependency fail, look at that dependency first.
- Resource pressure (CPU, memory, restarts) can cause latency without errors.
