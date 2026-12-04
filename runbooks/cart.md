# cart

- **What it does:** Stores shopping carts (.NET, gRPC), backed by Valkey.
- **Calls:** valkey-cart
- **Called by:** frontend, checkout

## What to check
- AddItem, GetCart and EmptyCart error ratio and latency, readiness, Valkey errors.
- Container status: state, health, restarts, OOM kills.
- Recent error logs.

## Triage notes
- If its own server spans fail or slow down, it is a likely root cause.
- If only its client spans to a dependency fail, look at that dependency first.
- Resource pressure (CPU, memory, restarts) can cause latency without errors.
