# Runs the agent inside the demo's Docker network, where every backend is reachable by name.
#   docker build -t incident-triage-agent .
#   docker run --rm --network opentelemetry-demo \
#     -v /var/run/docker.sock:/var/run/docker.sock:ro -e ANTHROPIC_API_KEY \
#     incident-triage-agent "checkout error rate above 5% for 5 minutes"
FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
COPY runbooks ./runbooks
COPY config ./config
RUN pip install --no-cache-dir -e ".[bedrock]"

ENV TRIAGE_PROMETHEUS_URL=http://prometheus:9090 \
    TRIAGE_JAEGER_URL=http://jaeger:16686/jaeger/ui \
    TRIAGE_OPENSEARCH_URL=http://opensearch:9200 \
    TRIAGE_RUNS_DIR=/app/runs

ENTRYPOINT ["triage"]
