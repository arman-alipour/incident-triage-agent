"""Builds the Messages API client: the Claude API directly, or Claude in Amazon Bedrock."""

from __future__ import annotations

from typing import Any

from triage.config import Settings


def make_client(settings: Settings) -> Any:
    import anthropic

    if settings.provider == "anthropic":
        return anthropic.Anthropic()  # reads ANTHROPIC_API_KEY
    if settings.provider == "bedrock":
        # Bedrock model IDs carry a provider prefix: anthropic.claude-sonnet-5-5.
        # Credentials come from AWS_BEARER_TOKEN_BEDROCK or the standard AWS credential chain.
        return anthropic.AnthropicBedrockMantle(aws_region=settings.aws_region)
    raise ValueError(f"unknown provider: {settings.provider!r} (use 'anthropic' or 'bedrock')")


def model_id(settings: Settings) -> str:
    if settings.provider == "bedrock" and not settings.model.startswith("anthropic."):
        return f"anthropic.{settings.model}"
    return settings.model
