PY ?= python3
ALERT ?= checkout error rate above 5% for 5 minutes

# Settings live in .env (copy .env.example). Every line is exported to the commands below.
-include .env
export

.PHONY: install test lint check triage eval-dry eval report docker-build

install:
	$(PY) -m pip install -e ".[dev]"

test:
	$(PY) -m pytest -q

lint:
	ruff check src tests

check:  ## can the agent reach Prometheus, Jaeger, OpenSearch and Docker?
	$(PY) -m triage.check

triage:  ## make triage ALERT="frontend error rate above 1% for 5 minutes"
	$(PY) -m triage.cli "$(ALERT)"

eval-dry:  ## print the eval plan without touching anything
	$(PY) -m evals.harness --dry-run

eval:  ## full eval: injects faults, runs every setup, writes runs/eval-*.jsonl
	$(PY) -m evals.harness

report:  ## results tables from the latest eval file (or FILES="runs/a.jsonl runs/b.jsonl")
	$(PY) -m evals.report $(or $(FILES),$(lastword $(sort $(wildcard runs/eval-*.jsonl))))

docker-build:
	docker build -t incident-triage-agent .
