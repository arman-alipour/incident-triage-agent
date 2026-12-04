# product-catalog

- **What it does:** Product listing, search and details (Go, gRPC), backed by PostgreSQL.
- **Calls:** astronomy-db
- **Called by:** frontend, checkout, recommendation

## What to check
- ListProducts, GetProduct and SearchProducts error ratio and latency, database query latency.
- Container status: state, health, restarts, OOM kills.
- Recent error logs.

## Triage notes
- If its own server spans fail or slow down, it is a likely root cause.
- If only its client spans to a dependency fail, look at that dependency first.
- Resource pressure (CPU, memory, restarts) can cause latency without errors.
