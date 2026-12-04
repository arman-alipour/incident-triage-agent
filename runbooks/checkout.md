# checkout

- **What it does:** Places orders (Go, gRPC): reads the cart, prices, charges, ships, emails, publishes the order.
- **Calls:** cart, currency, email, payment, product-catalog, shipping, kafka
- **Called by:** frontend

## What to check
- PlaceOrder error ratio and latency. Failures here usually start in a dependency: check its child spans.
- Container status: state, health, restarts, OOM kills.
- Recent error logs.

## Triage notes
- If its own server spans fail or slow down, it is a likely root cause.
- If only its client spans to a dependency fail, look at that dependency first.
- Resource pressure (CPU, memory, restarts) can cause latency without errors.
