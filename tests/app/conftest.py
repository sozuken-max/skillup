"""Fakes for chat tests: a scripted LLM (recorded responses, no network) and a test MCP server."""

from __future__ import annotations

import copy
from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from mcp.server.mcpserver import MCPServer

from app.modules.chat.llm import LlmReply, ToolCall

MODEL = "gpt-4o-mini-2024-07-18"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class FakeLlm:
    """Returns scripted replies in order and records every request it gets."""

    model = MODEL

    def __init__(
        self,
        replies: list[LlmReply],
        on_call: Callable[[int], Awaitable[None]] | None = None,
    ) -> None:
        self.replies = list(replies)
        self.on_call = on_call
        self.calls: list[list[dict[str, Any]]] = []
        self.tools: list[list[dict[str, Any]]] = []

    async def complete(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], max_output_tokens: int
    ) -> LlmReply:
        self.calls.append(copy.deepcopy(messages))
        self.tools.append(tools)
        if self.on_call is not None:
            await self.on_call(len(self.calls))
        if not self.replies:
            raise AssertionError("FakeLlm ran out of scripted replies")
        return self.replies.pop(0)


def answer(text: str, tokens: tuple[int, int] = (10, 5)) -> LlmReply:
    return LlmReply(text=text, tool_calls=(), input_tokens=tokens[0], output_tokens=tokens[1])


def call_tools(*calls: tuple[str, str], tokens: tuple[int, int] = (10, 5)) -> LlmReply:
    """A reply asking for tool calls, each given as (tool name, JSON arguments)."""
    return LlmReply(
        text="",
        tool_calls=tuple(
            ToolCall(id=f"call_{i}", name=name, arguments=args)
            for i, (name, args) in enumerate(calls)
        ),
        input_tokens=tokens[0],
        output_tokens=tokens[1],
    )


def echo_server(log: list[str]) -> MCPServer:
    """Test-only MCP server with one tool, `echo`; every call is appended to `log`."""
    server = MCPServer("test")

    @server.tool(description="Echo the text back.")
    def echo(text: str) -> str:  # pyright: ignore[reportUnusedFunction]
        log.append(text)
        return f"echo: {text}"

    return server
