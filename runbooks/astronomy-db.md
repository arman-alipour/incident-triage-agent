# astronomy-db

- **What it does:** PostgreSQL database for the product catalog and orders.
- **Calls:** none
- **Called by:** product-catalog, accounting

## What to check
- Query latency in caller spans, connections, locks, container CPU and memory.
- Container status: state, health, restarts, OOM kills.
- Recent error logs.

## Triage notes
- If its own server spans fail or slow down, it is a likely root cause.
- If only its client spans to a dependency fail, look at that dependency first.
- Resource pressure (CPU, memory, restarts) can cause latency without errors.
