"""Minimal OpenAI-compatible tool-calling LLM wrapper (no agent framework)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from openai import AsyncOpenAI

from backend.app.config import get_settings


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]
    extra_content: dict[str, Any] | None = None


@dataclass
class LLMResponse:
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0


class LLMClient(Protocol):
    async def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> LLMResponse: ...


def estimate_cost_usd(input_tokens: int, output_tokens: int) -> float:
    settings = get_settings()
    in_cost = (input_tokens / 1_000_000.0) * settings.llm_input_cost_per_1m
    out_cost = (output_tokens / 1_000_000.0) * settings.llm_output_cost_per_1m
    return round(in_cost + out_cost, 6)


class OpenAICompatibleLLM:
    def __init__(self, *, base_url: str | None = None, api_key: str | None = None, model: str | None = None) -> None:
        settings = get_settings()
        self.base_url = (base_url or settings.llm_base_url).rstrip("/")
        self.api_key = api_key if api_key is not None else settings.llm_api_key
        self.model = model or settings.llm_model
        self._client = AsyncOpenAI(base_url=self.base_url, api_key=self.api_key or "not-set")

    async def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> LLMResponse:
        import json

        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.1,
            "max_tokens": 300,
        }
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"

        resp = await self._client.chat.completions.create(**kwargs)
        choice = resp.choices[0].message
        tool_calls: list[ToolCall] = []
        if choice.tool_calls:
            for tc in choice.tool_calls:
                try:
                    args = json.loads(tc.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}
                extra = getattr(tc, "model_extra", None) or {}
                extra_content = extra.get("extra_content") if isinstance(extra, dict) else None
                tool_calls.append(
                    ToolCall(
                        id=tc.id,
                        name=tc.function.name,
                        arguments=args,
                        extra_content=extra_content,
                    )
                )

        usage = resp.usage
        return LLMResponse(
            content=choice.content or "",
            tool_calls=tool_calls,
            input_tokens=int(usage.prompt_tokens) if usage else 0,
            output_tokens=int(usage.completion_tokens) if usage else 0,
        )
