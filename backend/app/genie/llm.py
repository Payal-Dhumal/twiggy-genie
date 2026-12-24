"""Minimal OpenAI-compatible tool-calling LLM wrapper (no agent framework)."""

from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator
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

    async def stream_complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> AsyncIterator[str | LLMResponse]:
        """Stream text tokens as they arrive and yield a final LLMResponse with reassembled tool calls.

        Preserves `extra_content` (e.g. Gemini `thought_signature`) on streamed tool calls.
        """
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.1,
            "max_tokens": 300,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"

        stream = await self._client.chat.completions.create(**kwargs)
        text_parts: list[str] = []
        tc_acc: dict[int, dict[str, Any]] = {}
        input_tokens = 0
        output_tokens = 0

        async for chunk in stream:
            usage = getattr(chunk, "usage", None)
            if usage:
                input_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
                output_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
            choices = getattr(chunk, "choices", None) or []
            if not choices:
                continue
            delta = choices[0].delta
            content_piece = getattr(delta, "content", None)
            if content_piece:
                text_parts.append(content_piece)
                yield content_piece
            delta_tcs = getattr(delta, "tool_calls", None) or []
            for tc_delta in delta_tcs:
                idx = int(getattr(tc_delta, "index", 0) or 0)
                slot = tc_acc.setdefault(
                    idx,
                    {"id": "", "name": "", "arguments": "", "extra_content": None},
                )
                if getattr(tc_delta, "id", None):
                    slot["id"] = tc_delta.id
                fn = getattr(tc_delta, "function", None)
                if fn is not None:
                    if getattr(fn, "name", None):
                        slot["name"] += fn.name
                    if getattr(fn, "arguments", None):
                        slot["arguments"] += fn.arguments
                extra = getattr(tc_delta, "model_extra", None) or {}
                if isinstance(extra, dict) and extra.get("extra_content"):
                    if isinstance(slot["extra_content"], dict) and isinstance(extra["extra_content"], dict):
                        slot["extra_content"].update(extra["extra_content"])
                    else:
                        slot["extra_content"] = extra["extra_content"]

        tool_calls: list[ToolCall] = []
        for idx in sorted(tc_acc.keys()):
            slot = tc_acc[idx]
            try:
                args = json.loads(slot["arguments"] or "{}")
            except json.JSONDecodeError:
                args = {}
            tool_calls.append(
                ToolCall(
                    id=slot["id"],
                    name=slot["name"],
                    arguments=args,
                    extra_content=slot["extra_content"],
                )
            )

        yield LLMResponse(
            content="".join(text_parts),
            tool_calls=tool_calls,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )


def make_default_llm() -> LLMClient:
    """Return FakeLLM when LLM_PROVIDER=fake (for deterministic E2E/CI tests)."""
    if os.getenv("LLM_PROVIDER", "").lower() == "fake":
        return ScriptedDeterministicLLM()
    return OpenAICompatibleLLM()


class ScriptedDeterministicLLM:
    """Minimal deterministic LLM used when LLM_PROVIDER=fake in Playwright/CI."""

    async def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> LLMResponse:
        last_user = next((m.get("content", "") for m in reversed(messages) if m.get("role") == "user"), "")
        low = str(last_user).lower()
        has_tool_result = any(m.get("role") == "tool" for m in messages)
        if not has_tool_result and any(k in low for k in ("find", "show", "suggest", "search", "veg", "spicy", "dinner", "lunch", "dosa", "biryani")):
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="fake-search-1",
                        name="search_restaurants",
                        arguments={"query": None, "limit": 5},
                    )
                ]
            )
        if has_tool_result:
            return LLMResponse(content="Here are some options that match your preferences.")
        return LLMResponse(content="I'm Genie (test mode). Tell me what you'd like to eat!")
