from __future__ import annotations

from dataclasses import replace

from fakes import DIAGNOSIS, FakeClient, response, text, tool_use

from triage.agent import REMINDER, Agent
from triage.tools import SUBMIT


def _agent(client: FakeClient, toolbox, settings, **overrides) -> Agent:
    return Agent(client, toolbox, replace(settings, **overrides), "claude-sonnet-5-5")


def test_parallel_tool_calls_then_diagnosis(toolbox, settings) -> None:
    client = FakeClient([
        response(text("Checking metrics and traces."),
                 tool_use("t1", "query_metrics", {"promql": "up", "minutes": 5}),
                 tool_use("t2", "search_traces", {"service": "checkout", "errors_only": True,
                                                  "minutes": 15, "limit": 10})),
        response(tool_use("t3", SUBMIT, DIAGNOSIS)),
    ])
    result = _agent(client, toolbox, settings).investigate("checkout error rate above 5%")

    assert result.status == "diagnosed"
    assert result.diagnosis.root_cause_service == "payment"
    assert result.rounds == 1
    assert [c.name for c in result.tool_calls] == ["query_metrics", "search_traces"]

    second = client.messages.calls[1]["messages"]
    assert second[0]["content"] == "ALERT: checkout error rate above 5%"
    assert [b["type"] for b in second[1]["content"]] == ["text", "tool_use", "tool_use"]
    results = second[2]["content"]
    assert [b["tool_use_id"] for b in results] == ["t1", "t2"]  # both answered in one message
    assert all(b["type"] == "tool_result" for b in results)


def test_reminder_then_diagnosis(toolbox, settings) -> None:
    client = FakeClient([
        response(text("Looks like payment."), stop_reason="end_turn"),
        response(tool_use("t1", SUBMIT, DIAGNOSIS)),
    ])
    result = _agent(client, toolbox, settings).investigate("alert")
    assert result.status == "diagnosed"
    assert client.messages.calls[1]["messages"][-1]["content"][0]["text"] == REMINDER


def test_second_end_turn_fails_the_run(toolbox, settings) -> None:
    client = FakeClient([response(text("a"), stop_reason="end_turn"),
                         response(text("b"), stop_reason="end_turn")])
    result = _agent(client, toolbox, settings).investigate("alert")
    assert result.status == "no_diagnosis"
    assert result.diagnosis is None


def test_round_limit(toolbox, settings) -> None:
    call = tool_use("t", "get_service_status", {})
    client = FakeClient([response(call) for _ in range(4)])
    result = _agent(client, toolbox, settings, max_tool_rounds=2).investigate("alert")
    assert result.status == "round_limit"
    assert result.rounds == 2
    assert len(client.messages.calls) == 3


def test_token_budget(toolbox, settings) -> None:
    client = FakeClient([response(tool_use("t", "get_service_status", {}), input_tokens=5_000)])
    result = _agent(client, toolbox, settings, run_token_budget=1_000).investigate("alert")
    assert result.status == "token_budget"


def test_other_stop_reasons_end_the_run(toolbox, settings) -> None:
    client = FakeClient([response(text("..."), stop_reason="max_tokens")])
    assert _agent(client, toolbox, settings).investigate("alert").status == "stopped:max_tokens"


def test_api_errors_are_recorded(toolbox, settings) -> None:
    client = FakeClient([RuntimeError("overloaded")])
    result = _agent(client, toolbox, settings).investigate("alert")
    assert result.status == "api_error"
    assert "overloaded" in result.error


def test_prompt_caching_breakpoints(toolbox, settings) -> None:
    client = FakeClient([
        response(tool_use("t1", "get_service_status", {})),
        response(tool_use("t2", SUBMIT, DIAGNOSIS)),
    ])
    _agent(client, toolbox, settings).investigate("alert")
    for call in client.messages.calls:
        assert call["system"][0]["cache_control"] == {"type": "ephemeral"}
        assert "cache_control" in call["tools"][-1]
        assert call["messages"][-1]["content"][-1]["cache_control"] == {"type": "ephemeral"}
        breakpoints = str(call).count("'cache_control'")
        assert breakpoints == 3  # tools, system, latest message: under the limit of 4


def test_no_caching_sends_no_breakpoints(toolbox, settings) -> None:
    client = FakeClient([response(tool_use("t1", SUBMIT, DIAGNOSIS))])
    _agent(client, toolbox, settings, prompt_caching=False).investigate("alert")
    assert "cache_control" not in str(client.messages.calls[0])


def test_record_has_usage_and_cost(toolbox, settings) -> None:
    client = FakeClient([response(tool_use("t1", SUBMIT, DIAGNOSIS), input_tokens=1_000_000,
                                  output_tokens=0)])
    record = _agent(client, toolbox, settings).investigate("alert").to_record()
    assert record["usage"]["input_tokens"] == 1_000_000
    assert record["cost_usd"] == 2.0  # Sonnet 5.5: $2 per million input tokens
