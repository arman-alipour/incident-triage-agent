"""Cost per run from the token usage the API reports.

Prices in USD per million tokens, from the Claude prompt caching docs (checked 2026-11-30):
https://platform.claude.com/docs/en/build-with-claude/prompt-caching
Re-check before publishing numbers; prices change. Haiku 5.5 is priced higher above 100K
prompt tokens, which these runs never reach.
"""

from __future__ import annotations

from dataclasses import dataclass

PRICES: dict[str, dict[str, float]] = {
    "claude-sonnet-5-5": {"input": 2.00, "cache_write": 2.50, "cache_read": 0.10, "output": 10.00},
    "claude-haiku-5-5": {"input": 0.10, "cache_write": 0.125, "cache_read": 0.01, "output": 0.50},
}


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0

    def add(self, usage: object) -> None:
        for name in ("input_tokens", "output_tokens", "cache_creation_input_tokens",
                     "cache_read_input_tokens"):
            setattr(self, name, getattr(self, name) + (getattr(usage, name, 0) or 0))

    @property
    def total_input(self) -> int:
        return self.input_tokens + self.cache_creation_input_tokens + self.cache_read_input_tokens

    def as_dict(self) -> dict[str, int]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_creation_input_tokens": self.cache_creation_input_tokens,
            "cache_read_input_tokens": self.cache_read_input_tokens,
        }


def cost_usd(model: str, usage: Usage) -> float | None:
    """None when the model has no price entry, so a missing price never shows up as $0."""
    prices = PRICES.get(model.removeprefix("anthropic."))
    if prices is None:
        return None
    total = (
        usage.input_tokens * prices["input"]
        + usage.cache_creation_input_tokens * prices["cache_write"]
        + usage.cache_read_input_tokens * prices["cache_read"]
        + usage.output_tokens * prices["output"]
    )
    return round(total / 1_000_000, 6)
