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
    output_tokens: int  # includes reasoning tokens
    cached_input_tokens: int = 0  # part of input_tokens served from OpenAI's prompt cache
    reasoning_tokens: int = 0  # part of output_tokens spent reasoning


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

    def __init__(self, client: Any, model: str, reasoning_effort: str | None = None) -> None:
        self._client = client
        self.model = model
        self.reasoning_effort = reasoning_effort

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
        if self.reasoning_effort is not None:
            request["reasoning_effort"] = self.reasoning_effort
        chunks = await self._client.chat.completions.create(**request)
        text: list[str] = []
        calls: dict[int, dict[str, str]] = {}
        input_tokens = output_tokens = cached_tokens = reasoning_tokens = 0
        async for chunk in chunks:
            if chunk.usage:
                input_tokens = chunk.usage.prompt_tokens
                output_tokens = chunk.usage.completion_tokens
                prompt_details = getattr(chunk.usage, "prompt_tokens_details", None)
                output_details = getattr(chunk.usage, "completion_tokens_details", None)
                cached_tokens = int(getattr(prompt_details, "cached_tokens", 0) or 0)
                reasoning_tokens = int(getattr(output_details, "reasoning_tokens", 0) or 0)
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
            cached_input_tokens=cached_tokens,
            reasoning_tokens=reasoning_tokens,
        )


class LlmStreamFailed(RuntimeError):
    """The model API reported a failure mid-stream. `code` is the API's error code label."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def to_responses_input(messages: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    """Chat-style messages (what the agent keeps) as Responses API instructions and input items.

    Tool calls and their results become function_call / function_call_output items. Items carry
    no ids from earlier responses, so no stored state or reasoning items are needed (store=False).
    """
    instructions: list[str] = []
    items: list[dict[str, Any]] = []
    for message in messages:
        role = message["role"]
        if role == "system":
            instructions.append(str(message["content"]))
        elif role == "tool":
            items.append(
                {
                    "type": "function_call_output",
                    "call_id": message["tool_call_id"],
                    "output": str(message["content"]),
                }
            )
        else:
            if message.get("content"):
                items.append({"role": role, "content": str(message["content"])})
            for call in cast(list[dict[str, Any]], message.get("tool_calls") or []):
                items.append(
                    {
                        "type": "function_call",
                        "call_id": call["id"],
                        "name": call["function"]["name"],
                        "arguments": call["function"]["arguments"],
                    }
                )
    return "\n\n".join(instructions), items


class OpenAiResponsesLlm:
    """Streamed Responses API with function calling, for options that reason: OpenAI's Chat
    Completions rejects `reasoning_effort` together with tools for these models (REQ-006).
    `client` is an `openai.AsyncOpenAI`. Nothing is stored at OpenAI (store=False)."""

    def __init__(self, client: Any, model: str, reasoning_effort: str | None = None) -> None:
        self._client = client
        self.model = model
        self.reasoning_effort = reasoning_effort

    async def stream(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], max_output_tokens: int
    ) -> AsyncIterator[TextDelta | LlmReply]:
        instructions, items = to_responses_input(messages)
        request: dict[str, Any] = {
            "model": self.model,
            "instructions": instructions,
            "input": items,
            "max_output_tokens": max_output_tokens,
            "stream": True,
            "store": False,
        }
        if tools:
            request["tools"] = [
                {
                    "type": "function",
                    "name": tool["function"]["name"],
                    "description": tool["function"].get("description", ""),
                    "parameters": tool["function"]["parameters"],
                }
                for tool in tools
            ]
        if self.reasoning_effort is not None:
            request["reasoning"] = {"effort": self.reasoning_effort}
        events = await self._client.responses.create(**request)
        text: list[str] = []
        calls: list[ToolCall] = []
        usage: Any = None
        async for event in events:
            kind = event.type
            if kind == "response.output_text.delta":
                text.append(event.delta)
                yield TextDelta(event.delta)
            elif kind == "response.output_item.done" and event.item.type == "function_call":
                item = event.item
                calls.append(ToolCall(id=item.call_id, name=item.name, arguments=item.arguments))
            elif kind in ("response.completed", "response.incomplete"):
                usage = event.response.usage  # incomplete: output-token cap reached
            elif kind in ("response.failed", "error"):
                error = getattr(getattr(event, "response", None), "error", None) or event
                raise LlmStreamFailed(str(getattr(error, "code", None) or kind))
        input_details = getattr(usage, "input_tokens_details", None)
        output_details = getattr(usage, "output_tokens_details", None)
        yield LlmReply(
            text="".join(text),
            tool_calls=tuple(calls),
            input_tokens=int(getattr(usage, "input_tokens", 0) or 0),
            output_tokens=int(getattr(usage, "output_tokens", 0) or 0),
            cached_input_tokens=int(getattr(input_details, "cached_tokens", 0) or 0),
            reasoning_tokens=int(getattr(output_details, "reasoning_tokens", 0) or 0),
        )


def build_llm(client: Any, model: str, reasoning_effort: str | None) -> Llm:
    """The right wrapper for a model option: Responses API when it reasons (Chat Completions
    rejects reasoning with tools for current models), Chat Completions otherwise."""
    if reasoning_effort not in (None, "none"):
        return OpenAiResponsesLlm(client, model, reasoning_effort)
    return OpenAiLlm(client, model, reasoning_effort)
