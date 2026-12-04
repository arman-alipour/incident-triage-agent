# image-provider

- **What it does:** Serves product images (nginx).
- **Calls:** none
- **Called by:** frontend-proxy

## What to check
- Request latency and status codes.
- Container status: state, health, restarts, OOM kills.
- Recent error logs.

## Triage notes
- If its own server spans fail or slow down, it is a likely root cause.
- If only its client spans to a dependency fail, look at that dependency first.
- Resource pressure (CPU, memory, restarts) can cause latency without errors.
