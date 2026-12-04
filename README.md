# Incident Triage Agent

When something breaks in a system made of many small services, the alert usually tells you where
it hurts, not where the problem started. A slow checkout page might really be a slow shipping
service two hops away.

This project is an AI agent that takes an alert like "checkout is slow", digs through the
system's metrics, traces and logs, and reports which service is actually at fault and why. It's
built directly on the Claude API using tool calling, with no agent framework, so the whole loop
is short enough to read in one sitting.

I wanted to find out whether a tool-calling agent actually beats a single well-informed prompt,
or a simple rule, once you measure it on real failures instead of judging from a few good-looking
demos.

## A real example

To test it, I run the [OpenTelemetry demo](https://github.com/open-telemetry/opentelemetry-demo),
a demo e-commerce app made of about 15 microservices, and inject failures into it. Here I delayed the
shipping service by 5 seconds. The alert only says checkout is slow; the agent works out that
shipping is the cause in 4 rounds of tool calls:

```
$ triage "checkout p95 latency above 1 s for 5 minutes"

status: diagnosed   rounds: 4   tool calls: 10
latency: 32.6s   cost: $0.0528

root cause: shipping (latency, medium confidence)
summary:    Shipping ship-order calls are intermittently delayed. Its logs show "Delaying
            international shipment due to" with delay_secs=5, and its own server spans are slow.
            Checkout PlaceOrder is slow as a result, with no errors and no abnormal CPU or memory
            anywhere.
evidence:
  - Trace 8467536768dc61006daea1c10c871de5: shipping POST /ship-order max 5304 ms
    (p50 1.3 ms); checkout PlaceOrder max 10 s.
  - Error ratio is 0 for checkout at the end of the window, so the problem is latency rather
    than failures.
  - The quote service p95 is only 3.7 ms, so the delay is in shipping itself, not in quote.
next step:  Inspect the shipping service's international-shipment delay logic, config or
            feature flag (a 5 s injected sleep). Disable it or roll back the recent change, then
            confirm that shipping and checkout p95 drop back to normal.
```

(That's trimmed a little; the full output lists six pieces of evidence.) Given the same alert and
a snapshot of the shop's metrics, but no tools, the same model blamed checkout both times.

## Results

I compared four setups on six kinds of failure, plus two windows where nothing was broken, to
measure false alarms. Each setup ran twice per window.

| Setup | Found the root cause | False alarms | Gave no answer | Median time | Average cost per run |
|---|---|---|---|---|---|
| Agent with tools, Claude Sonnet 5.5 | **75%** (9 of 12) | 0 of 4 | 2 of 16 | 25 s | $0.06 |
| Same model, one prompt with a metrics snapshot | 67% (8 of 12) | 1 of 4 | 0 of 16 | 8 s | $0.02 |
| Agent with tools, Claude Haiku 5.5 | 50% (6 of 12) | 0 of 4 | 6 of 16 | 42 s | $0.005 |
| Rule-based baseline: largest change in errors, latency, CPU or memory | 33% (4 of 12) | 2 of 4 | 0 of 16 | instant | free |

The more interesting part is where the agent wins and where it doesn't:

| Kind of failure | Rule | One prompt | Agent, Haiku | Agent, Sonnet |
|---|---|---|---|---|
| Errors (payment failing, payment unreachable, catalog failing) | 0 of 6 | 6 of 6 | 3 of 6 | 5 of 6 |
| Latency (shipping delayed 5 s) | 0 of 2 | 0 of 2 | 1 of 2 | 1 of 2 |
| CPU (ad service burning 4 cores) | 2 of 2 | 2 of 2 | 2 of 2 | 2 of 2 |
| Memory (email service leaking) | 2 of 2 | 0 of 2 | 0 of 2 | 1 of 2 |

What I took from it:

- If the broken service shows its errors clearly, you don't need an agent. One prompt with a
  metrics snapshot got all six error cases right.
- Tools earn their keep when the symptom shows up somewhere other than the cause, like the
  shipping delay and the memory leak. There the agent found 2 of 4 and the single prompt found
  none.
- The agent's biggest weakness was never answering. Eight runs (2 Sonnet, 6 Haiku) used up all
  10 rounds of tool calls without submitting a diagnosis. Warning it when it's on its last round
  is the first thing I'd fix.
- Haiku costs about a tenth as much per run, but it finds fewer root causes and runs out of rounds
  more often.

This is a small test: two runs per failure, on one laptop (an 8 GB M2 MacBook Air), so a single
run moves a percentage by about 8 points. I also dropped one planned failure after the run,
because its alert described something the demo never actually does; the
[full results](results/2026-12-03.md) explain why, and list every answer from every run.

## How it works

```mermaid
flowchart LR
    H[Eval harness] -- "1. injects a failure" --> S[Shop services]
    S -- metrics, traces, logs --> B[Prometheus, Jaeger, OpenSearch]
    H -- "2. sends an alert" --> A[Agent on Claude]
    A -- tool calls --> T[Tools]
    T --> B
    T -- results --> A
    A -- "3. submits a diagnosis" --> H
```

1. The agent gets an alert that describes a symptom, like "checkout error rate above 5%", but
   never names the cause.
2. It asks Claude what to look at. Claude answers with one or more tool calls, the agent runs
   them all in parallel, and sends the results back.
3. That repeats until Claude calls `submit_diagnosis` with a service, a fault type, a summary and
   its evidence, or until it runs out of rounds (10 by default).

A few things keep each investigation fast and cheap. Tool calls within a round run in parallel.
Prompt caching on the tool definitions, the system prompt and the latest message means each round
re-reads the earlier ones from cache instead of paying full price. Every tool result is
summarized and capped at 4 KB before Claude sees it, and a round limit and a token budget stop
investigations that wander.

The tools it can call:

| Tool | What it does |
|---|---|
| `query_metrics` | Runs a Prometheus query (for example, error rate per service) and returns a short summary of each line on the graph |
| `search_traces` | Finds recent requests in Jaeger and groups their steps, so it can see which service was slow or failing |
| `search_logs` | Searches a service's logs in OpenSearch |
| `get_service_status` | Shows whether each container is running, restarting or out of memory, plus its CPU and memory against its usual level |
| `get_runbook` | Reads a short notes file about one service: what it calls and what to check |
| `submit_diagnosis` | Ends the investigation with the answer |

Each tool's inputs are strict, so Claude can only name services that exist, and a broken query
comes back as an error message it can fix rather than crashing the run.

## Keeping the test fair

The demo injects failures using feature flags, and its own telemetry sometimes mentions the flag by
name. If the agent could see that, it would be reading the answer instead of finding it. So every
tool result goes through a scrubber that removes anything about the flags first, and after each
run a separate check searches everything the model saw. Any run that saw a hint wouldn't count.
No run in the published results failed that check, though passing it doesn't prove nothing
slipped through (see Limitations).

A few other things keep the comparison honest. Alerts only describe symptoms, and several
failures share the same alert text. Some windows have nothing broken at all. Before each window,
the harness confirms the failure is really switched on, and it skips any window where the
monitoring itself stopped reporting.

Getting this right took more work than the agent did. In my
[project notes](docs/notes.md) I go through the design choices and the bugs the test caught in
itself: a flag that never actually switched on, a CPU metric that hid spikes, and metrics that
silently stopped arriving.

## Run it yourself

You'll need:

- Docker with Compose v2, and about 6 GB of free memory for the demo
- Python 3.11 or newer
- An Anthropic API key, from https://platform.claude.com (Claude on Amazon Bedrock works too; see below)

**1. Start the demo shop**, next to this repo. Pinning the version matters, because the code was
written against release 3.1.0:

```bash
git clone --branch 3.1.0 --depth 1 https://github.com/open-telemetry/opentelemetry-demo
cd opentelemetry-demo
echo "DEMO_VERSION=3.1.0" >> .env.override
make start-minimal     # or `make start` if you have 16 GB of memory or more
cd ..
```

**2. Install this project:**

```bash
cd incident-triage-agent
python3 -m venv .venv && source .venv/bin/activate
make install
cp .env.example .env   # then put your API key in .env
```

**3. Wait about 10 minutes** for the shop to warm up, then check the agent can reach everything:

```bash
make check
```

Every line should say `[ok]`.

**4. Try one investigation.** Break something from the demo's flag page at
http://localhost:8080/feature (for example, turn on `paymentFailure`), wait a few minutes, then:

```bash
make triage ALERT="checkout error rate above 5% for 5 minutes"
```

**5. Run the full test** (optional). `make eval-dry` prints the plan first. The run I published
took about 2 hours and cost under $2:

```bash
python -m evals.harness --only payment-failure,payment-unreachable,product-catalog-failure,ad-high-cpu,email-memory-leak,shipping-slowdown,control \
  --setups deterministic,no-tools-sonnet,agent-haiku,agent-sonnet --runs 2
make report
```

To use Claude on Amazon Bedrock instead, run `pip install -e ".[bedrock]"`, then set
`TRIAGE_PROVIDER=bedrock` and `TRIAGE_AWS_REGION` in `.env`.

## What I'd do next

- Tell the agent when it's on its last round, so it always submits a diagnosis.
- Run more repeats per failure, on a machine with enough memory for the full demo.
- Let it suggest a fix that a person approves, instead of only diagnosing. Right now it never
  changes anything.

## Limitations

- Every failure comes from the demo's built-in fault switches, not from real production
  incidents, and only one thing breaks at a time.
- Claude may have seen the OpenTelemetry demo in its training data. The scrubber, symptom-only
  alerts and no-fault windows limit how much that helps, but can't rule it out.
- Some services log what a fault is doing (shipping logs that it is "delaying international
  shipment"). The scrubber removes flag names, but a line like that is still a strong clue.
- Prices in [`pricing.py`](src/triage/pricing.py) were current on 2026-11-30.

## Project layout

```
src/triage/            the agent
  agent.py             the loop: ask Claude, run the tool calls, repeat
  tools.py             tool definitions, running them in parallel, size limits
  prompts.py           the system prompt
  scrubber.py          removes fault-flag hints from tool results
  resources.py         CPU and memory per container
  backends/            Prometheus, Jaeger, OpenSearch, Docker, runbooks
  cli.py, check.py     the `triage` command and the setup check
src/evals/             the test harness (the agent never imports it)
  harness.py           inject a failure, wait, alert, run every setup, grade, clean up
  baselines.py         the simple rule and the one-prompt baseline
  snapshot.py          the metrics snapshot the baselines read
  flags.py             switches failures on and off through the demo
  telemetry.py         skips windows where monitoring stopped reporting
  leak_check.py        checks every run for hints about the answer
  report.py            results tables
config/scenarios.yaml  the failures and their right answers
runbooks/              one short notes file per service
results/               published results
docs/notes.md          design notes and what went wrong
tests/                 offline tests, no API key or demo needed
```

## License

MIT
