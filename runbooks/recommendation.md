# recommendation

- **What it does:** Recommends products (Python, gRPC); keeps a local cache of the catalog.
- **Calls:** product-catalog
- **Called by:** frontend

## What to check
- ListRecommendations latency and errors, process memory, container memory.
- Container status: state, health, restarts, OOM kills.
- Recent error logs.

## Triage notes
- If its own server spans fail or slow down, it is a likely root cause.
- If only its client spans to a dependency fail, look at that dependency first.
- Resource pressure (CPU, memory, restarts) can cause latency without errors.
