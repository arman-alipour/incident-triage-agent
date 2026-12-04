# payment

- **What it does:** Charges credit cards (Node.js, gRPC).
- **Calls:** none
- **Called by:** checkout

## What to check
- Charge error ratio and latency, error messages in spans and logs, container health.
- Container status: state, health, restarts, OOM kills.
- Recent error logs.

## Triage notes
- If its own server spans fail or slow down, it is a likely root cause.
- If only its client spans to a dependency fail, look at that dependency first.
- Resource pressure (CPU, memory, restarts) can cause latency without errors.
