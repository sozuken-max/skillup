"""The one LLM wrapper (ADR-0006). The agent depends on the `Llm` protocol; tests use recorded
replies, production uses `OpenAiLlm`. Token counts come back with every reply so the agent can
enforce limits and log cost."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, cast


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str  # JSON text, exactly as the model produced it


@dataclass(frozen=True)
class LlmReply:
    text: str
    tool_calls: tuple[ToolCall, ...]
    input_tokens: int
    output_tokens: int


class Llm(Protocol):
    model: str

    async def complete(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], max_output_tokens: int
    ) -> LlmReply: ...


class OpenAiLlm:
    """Chat Completions with function calling. `client` is an `openai.AsyncOpenAI`."""

    def __init__(self, client: Any, model: str) -> None:
        self._client = client
        self.model = model

    async def complete(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], max_output_tokens: int
    ) -> LlmReply:
        request: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_completion_tokens": max_output_tokens,
        }
        if tools:
            request["tools"] = tools
        response = await self._client.chat.completions.create(**request)
        message = response.choices[0].message
        calls = tuple(
            ToolCall(id=call.id, name=call.function.name, arguments=call.function.arguments)
            for call in cast(list[Any], message.tool_calls or [])
            if call.type == "function"
        )
        usage = response.usage
        return LlmReply(
            text=message.content or "",
            tool_calls=calls,
            input_tokens=usage.prompt_tokens if usage else 0,
            output_tokens=usage.completion_tokens if usage else 0,
        )
