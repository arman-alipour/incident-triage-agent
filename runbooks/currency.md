# currency

- **What it does:** Converts prices between currencies (C++, gRPC).
- **Calls:** none
- **Called by:** frontend, checkout

## What to check
- Convert error ratio and latency.
- Container status: state, health, restarts, OOM kills.
- Recent error logs.

## Triage notes
- If its own server spans fail or slow down, it is a likely root cause.
- If only its client spans to a dependency fail, look at that dependency first.
- Resource pressure (CPU, memory, restarts) can cause latency without errors.
