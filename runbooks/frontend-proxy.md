# frontend-proxy

- **What it does:** Envoy edge proxy: routes user traffic to the frontend and image requests to image-provider.
- **Calls:** frontend, image-provider
- **Called by:** users, load generator

## What to check
- Request latency and status codes per upstream route.
- Container status: state, health, restarts, OOM kills.
- Recent error logs.

## Triage notes
- If its own server spans fail or slow down, it is a likely root cause.
- If only its client spans to a dependency fail, look at that dependency first.
- Resource pressure (CPU, memory, restarts) can cause latency without errors.
