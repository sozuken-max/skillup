"""The one LLM wrapper (ADR-0006). The agent depends on the `Llm` protocol; tests use recorded
replies, production uses `OpenAiLlm`.

Replies stream (REQ-005): `stream()` yields the answer text in pieces as the model writes it,
then exactly one `LlmReply` with the full text, any tool calls and the token counts, so the
agent can enforce limits and log cost exactly as without streaming.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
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


@dataclass(frozen=True)
class TextDelta:
    text: str


class Llm(Protocol):
    model: str

    def stream(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], max_output_tokens: int
    ) -> AsyncIterator[TextDelta | LlmReply]: ...


class OpenAiLlm:
    """Streamed Chat Completions with function calling. `client` is an `openai.AsyncOpenAI`."""

    def __init__(self, client: Any, model: str) -> None:
        self._client = client
        self.model = model

    async def stream(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], max_output_tokens: int
    ) -> AsyncIterator[TextDelta | LlmReply]:
        request: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_completion_tokens": max_output_tokens,
            "stream": True,
            # The final chunk carries the token counts; without them limits and cost can't work.
            "stream_options": {"include_usage": True},
        }
        if tools:
            request["tools"] = tools
        chunks = await self._client.chat.completions.create(**request)
        text: list[str] = []
        calls: dict[int, dict[str, str]] = {}
        input_tokens = output_tokens = 0
        async for chunk in chunks:
            if chunk.usage:
                input_tokens = chunk.usage.prompt_tokens
                output_tokens = chunk.usage.completion_tokens
            for choice in chunk.choices:
                delta = choice.delta
                if delta.content:
                    text.append(delta.content)
                    yield TextDelta(delta.content)
                # Tool calls arrive in fragments keyed by index: id and name first, then the
                # arguments JSON a few characters at a time.
                for fragment in cast(list[Any], delta.tool_calls or []):
                    call = calls.setdefault(fragment.index, {"id": "", "name": "", "arguments": ""})
                    if fragment.id:
                        call["id"] = fragment.id
                    if fragment.function is not None:
                        call["name"] += fragment.function.name or ""
                        call["arguments"] += fragment.function.arguments or ""
        yield LlmReply(
            text="".join(text),
            tool_calls=tuple(ToolCall(**calls[i]) for i in sorted(calls) if calls[i]["name"]),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
