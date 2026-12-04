"""The agent loop, written directly against the Messages API (no agent framework).

1. Send the system prompt, the tools and the alert.
2. While the model asks for tools (stop_reason == "tool_use"), run every tool_use block in the
   response in parallel and send all the tool_result blocks back in one user message.
3. Stop as soon as the model calls submit_diagnosis. If it ends its turn without calling it,
   remind it once; a second miss fails the run. Round and token limits also end the run.
"""

from __future__ import annotations

import copy
import time
from dataclasses import asdict, dataclass, field
from typing import Any

from triage.config import Settings
from triage.pricing import Usage, cost_usd
from triage.prompts import system_prompt
from triage.tools import SUBMIT, Toolbox, ToolOutcome, tool_definitions

REMINDER = (
    "You ended your turn without calling submit_diagnosis. Call submit_diagnosis now with your "
    "best diagnosis from the evidence you have."
)
_CACHE = {"type": "ephemeral"}


@dataclass
class Diagnosis:
    root_cause_service: str
    fault_type: str
    summary: str
    evidence: list[str]
    next_step: str
    confidence: str

    @classmethod
    def from_input(cls, data: dict[str, Any]) -> Diagnosis:
        return cls(
            root_cause_service=str(data.get("root_cause_service", "")),
            fault_type=str(data.get("fault_type", "")),
            summary=str(data.get("summary", "")),
            evidence=[str(e) for e in data.get("evidence", [])],
            next_step=str(data.get("next_step", "")),
            confidence=str(data.get("confidence", "")),
        )


@dataclass
class RunResult:
    status: str  # diagnosed | no_diagnosis | round_limit | token_budget | stopped:<reason> | api_error
    model: str
    diagnosis: Diagnosis | None = None
    rounds: int = 0
    tool_calls: list[ToolOutcome] = field(default_factory=list)
    transcript: list[dict[str, Any]] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    latency_s: float = 0.0
    error: str | None = None

    @property
    def cost_usd(self) -> float | None:
        return cost_usd(self.model, self.usage)

    def to_record(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "model": self.model,
            "diagnosis": asdict(self.diagnosis) if self.diagnosis else None,
            "rounds": self.rounds,
            "tool_calls": [asdict(c) for c in self.tool_calls],
            "transcript": self.transcript,
            "usage": self.usage.as_dict(),
            "cost_usd": self.cost_usd,
            "latency_s": round(self.latency_s, 2),
            "error": self.error,
        }


def block_param(block: Any) -> dict[str, Any]:
    """Turn a response content block back into a request block for the next turn."""
    kind = getattr(block, "type", None)
    if kind == "text":
        return {"type": "text", "text": block.text}
    if kind == "tool_use":
        return {"type": "tool_use", "id": block.id, "name": block.name, "input": block.input}
    if hasattr(block, "model_dump"):
        return block.model_dump(exclude_none=True)
    raise ValueError(f"unsupported content block: {kind}")


def _with_moving_breakpoint(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Copy of messages with a cache breakpoint on the last block of the last user message, so
    each round reads the previous rounds from cache instead of paying for them again."""
    out = copy.deepcopy(messages)
    last = out[-1]
    if isinstance(last["content"], str):
        last["content"] = [{"type": "text", "text": last["content"]}]
    last["content"][-1]["cache_control"] = _CACHE
    return out


class Agent:
    def __init__(self, client: Any, toolbox: Toolbox, settings: Settings, model: str,
                 metric_catalog: list[str] | None = None):
        self.client = client
        self.toolbox = toolbox
        self.settings = settings
        self.model = model
        self.tools = tool_definitions(settings.prompt_caching)
        prompt = system_prompt(settings.max_tool_rounds, metric_catalog)
        self.system: Any = (
            [{"type": "text", "text": prompt, "cache_control": _CACHE}]
            if settings.prompt_caching
            else prompt
        )

    def _call(self, messages: list[dict[str, Any]]) -> Any:
        if self.settings.prompt_caching:
            messages = _with_moving_breakpoint(messages)
        return self.client.messages.create(
            model=self.model,
            max_tokens=self.settings.max_output_tokens,
            system=self.system,
            tools=self.tools,
            messages=messages,
        )

    def investigate(self, alert: str) -> RunResult:
        result = RunResult(status="no_diagnosis", model=self.model)
        messages: list[dict[str, Any]] = [{"role": "user", "content": f"ALERT: {alert}"}]
        reminded = False
        started = time.perf_counter()
        try:
            while True:
                response = self._call(messages)
                result.usage.add(response.usage)
                blocks = list(response.content)
                messages.append({"role": "assistant", "content": [block_param(b) for b in blocks]})
                tool_uses = [b for b in blocks if getattr(b, "type", None) == "tool_use"]
                result.transcript.append({
                    "round": result.rounds,
                    "stop_reason": response.stop_reason,
                    "text": " ".join(getattr(b, "text", "") for b in blocks
                                     if getattr(b, "type", None) == "text")[:2000],
                    "tool_calls": [{"name": b.name, "input": b.input} for b in tool_uses],
                })

                submit = next((b for b in tool_uses if b.name == SUBMIT), None)
                if submit is not None:
                    result.diagnosis = Diagnosis.from_input(dict(submit.input))
                    result.status = "diagnosed"
                    break

                if result.usage.total_input + result.usage.output_tokens > self.settings.run_token_budget:
                    result.status = "token_budget"
                    break

                if response.stop_reason == "tool_use":
                    if result.rounds >= self.settings.max_tool_rounds:
                        result.status = "round_limit"
                        break
                    result.rounds += 1
                    outcomes = self.toolbox.run_many([(b.id, b.name, dict(b.input)) for b in tool_uses])
                    result.tool_calls.extend(outcomes)
                    messages.append({"role": "user", "content": [o.as_block() for o in outcomes]})
                    continue

                if response.stop_reason == "end_turn" and not reminded:
                    reminded = True
                    messages.append({"role": "user", "content": REMINDER})
                    continue

                result.status = ("no_diagnosis" if response.stop_reason == "end_turn"
                                 else f"stopped:{response.stop_reason}")
                break
        except Exception as exc:
            result.status = "api_error"
            result.error = f"{exc.__class__.__name__}: {str(exc)[:300]}"
        result.latency_s = time.perf_counter() - started
        return result
