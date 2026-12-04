# Project notes

The README covers what the agent does and how well it did. This page is the longer story: why
it's built the way it is, how the test works, and the bugs I hit along the way. Most of those
bugs were in the test, not the agent.

## Design choices

### No framework

The agent loop in [`agent.py`](../src/triage/agent.py) is one short function. It calls the
Claude Messages API, and while the response asks for tools (`stop_reason` is `tool_use`), it runs
every requested tool in parallel and sends all the results back in a single message. If Claude
stops without calling `submit_diagnosis`, it gets one reminder; a second miss fails the run. A
round limit and a token budget stop runs that wander.

I skipped agent frameworks on purpose. The loop is small, and writing it by hand meant I
understood exactly what was sent to the model and why.

### Strict tools

Every tool uses `strict: true` with a closed schema. Services and fault types are fixed lists,
so Claude can't invent a service name, and grading is an exact match with no second model
judging the answer.

### Errors go back to the model

A bad PromQL query or a backend that times out comes back as a tool result marked `is_error`,
with the reason. Claude usually fixes its query and carries on, which is more useful than
crashing.

### Small context

Each backend summarizes before returning anything. A Prometheus series becomes four numbers
(first, min, max, last), 40 Jaeger traces become a handful of grouped steps, and every result is
capped at 4 KB. That keeps each round cheap and stops one huge result from drowning the rest.

### Prompt caching

There are cache breakpoints on the tool definitions, the system prompt and the latest message,
so each round re-reads earlier rounds from the cache instead of paying full price for them. The
harness has a setup with caching turned off for comparing costs, but I didn't include it in the
published run.

### Read-only

The agent never changes the system it's investigating. Suggesting a fix for a person to approve
would be the natural next step.

## How the test works

Each test window goes like this: switch a failure on, wait 5 minutes for traffic to show it, send
the alert, then run every setup against the same window. After switching the failure off, wait
another 5 minutes before the next window. Windows run in random order, with no-fault windows
mixed in.

| Scenario | Flag in the demo | Right answer | Kind |
|---|---|---|---|
| payment-failure | `paymentFailure` (50%) | payment | error |
| payment-unreachable | `paymentUnreachable` | payment | error |
| product-catalog-failure | `productCatalogFailure` | product-catalog | error |
| ad-high-cpu | `adHighCpu` | ad | cpu |
| email-memory-leak | `emailMemoryLeak` (1000x) | email | memory |
| shipping-slowdown | `intlShippingSlowdown` (5 s) | shipping | latency |
| kafka-queue | `kafkaQueueProblems` | kafka, fraud-detection or accounting | queue |
| control (2 windows) | none | none | none |

kafka-queue needs the full demo, which doesn't fit in 8 GB of memory, so it wasn't in the
published run. A few more scenarios are defined in [`scenarios.yaml`](../config/scenarios.yaml)
but switched off, including cart-failure (more on that below).

The setups:

| Setup | What it is |
|---|---|
| deterministic | Blames whichever service's errors, latency, CPU or memory changed the most compared with the 15 minutes before |
| no-tools-sonnet | One prompt to Claude Sonnet with the same snapshot of per-service numbers, and no tools |
| agent-haiku | The full agent on Claude Haiku |
| agent-sonnet | The full agent on Claude Sonnet |
| agent-sonnet-no-cache | The Sonnet agent with prompt caching off (not in the published run) |

The report shows root-cause accuracy, fault-type accuracy, false alarms, time to answer, tool calls,
cost, runs with no answer, and runs that saw a hint. Accuracy is also split by kind of failure,
because a simple rule does fine on plain errors. The interesting cases are the ones where the
symptom shows up somewhere other than the cause.

## Keeping it honest

The demo's own telemetry gives the answer away in a few places. The product catalog marks its
errors with `Error: Product Catalog Fail Feature Flag Enabled`, OpenFeature attaches the flag
name to spans, and checkout logs `FeatureFlag 'kafkaQueueProblems' is activated`. Here's what
stops the agent from reading the answer:

- The [scrubber](../src/triage/scrubber.py) runs on every tool result. It drops flag-related
  fields, deletes flag names and flag wording from text, and hides the flag service and the load
  generator entirely. It deletes rather than replacing with a marker, because a marker next to an
  error would point straight at the fault. It also removes the ad service's
  `High CPU-Load problempattern enabled` log line, and drops log lines that end up empty.
- A separate [leak check](../src/evals/leak_check.py) searches everything the model saw after each
  run, using its own patterns. A hit marks the run invalid. In the published run there were none.
- The agent package never imports the test package or reads the answer file, and a test
  enforces that.
- Alerts only describe symptoms, and several scenarios share the same alert text.

## Bugs the test caught in itself

### Failures that never switched on

My first full run edited the demo's flag file directly from the Mac. Outside Kubernetes, the flag
service checks that file once a second. One check landed while the file was being replaced, found
it missing, and the service stopped watching it for good. Every "failure" window in that run had
no failure at all, and nothing reported an error. Now the harness switches flags through the
demo's own flag API, then asks the flag service which value it's actually serving before it
starts the window.

### Two agent mistakes

A small first test (two windows per failure) had the agent tied with the one-prompt baseline at 5
of 8. Reading the transcripts showed two clear mistakes:

- With the ad service burning CPU, the agent only checked CPU for the slow services and never
  looked at ad itself. `get_service_status` now shows CPU and memory for every container next to
  its usual level, and the prompt says a busy container can slow down its neighbors.
- In a no-fault window right after a payment failure, the agent noticed the errors had stopped 11
  minutes before the alert, wrote that in its summary, and still blamed payment. The prompt now
  says to diagnose what's wrong now; a problem that already ended is a false alarm.

The baselines got the same CPU and memory numbers, to keep the comparison fair. The scenarios
that weren't in that small test were never used for tuning.

### A CPU metric that couldn't see a spike

In the next test, nothing caught the CPU failure, not even the simple rule. The ad service's own
logs showed its busy threads running, but `container_cpu_utilization_ratio` crept from 3 to 19
over six minutes and stayed at 19 after the load stopped. On this setup (Docker Desktop, Engine
29) it behaves like an average since the container started. CPU now comes from the rate of the
raw CPU-time counter, `rate(container_cpu_usage_nanoseconds_total[5m]) / 1e7`, which gives the
percent of one core in use right now. `make check` reports which counter it found.

Earlier, the same metric fooled the agent the other way: on a healthy system it read a jump from
0.02 to 7.68 as CPU saturation, when 7.68 means under 8% of one core.

### Metrics that stopped arriving

In one window, payment was clearly failing (its error logs prove it), but its error counters in
Prometheus sat flat for about 20 minutes. The demo's collector had quietly stopped delivering
them. The baselines read only those counters, so they saw nothing, which wasn't a fair test. The
harness now waits for fresh metrics before each window, and skips a window whose metrics have gone
stale by the time the alert fires. Skipped windows are written down and listed in the report, so
nothing disappears silently. See [`telemetry.py`](../src/evals/telemetry.py).

### A failure with no symptom

cart-failure only breaks the call that empties the cart after an order, and the demo's checkout
ignores that error. So the alert I'd written for it, "checkout error rate above 5%", described
something that never happened, and every setup correctly said nothing was wrong. I dropped it
from the results and switched it off.

### Smaller things

- Calls to the flag service once leaked through as a span named
  `evaluation.v2.Service/EventStream`, after the scrubber had removed the service name from it.
  Those calls are now dropped entirely instead of renamed.
- The simple rule first scored a CPU jump as a plain difference and a latency jump as a ratio, so
  a 48x CPU spike ranked below the 8x slowdown it caused elsewhere. Both are ratios now, with a
  minimum size.
- For about 20 minutes during the published run, the laptop slowed the whole demo with no
  failure switched on, and some of the agent's tool calls timed out. It's recorded in the
  [results](../results/2026-12-03.md).
