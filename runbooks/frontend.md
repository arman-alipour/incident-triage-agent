# frontend

- **What it does:** The storefront web app and API (Next.js). Entry point for user traffic behind the proxy.
- **Calls:** ad, cart, checkout, currency, product-catalog, recommendation, shipping
- **Called by:** frontend-proxy

## What to check
- Request error ratio and latency per route. Errors here usually start in a dependency.
- Container status: state, health, restarts, OOM kills.
- Recent error logs.

## Triage notes
- If its own server spans fail or slow down, it is a likely root cause.
- If only its client spans to a dependency fail, look at that dependency first.
- Resource pressure (CPU, memory, restarts) can cause latency without errors.
