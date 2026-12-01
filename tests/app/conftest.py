"""Fakes for chat tests: a scripted LLM (recorded responses, no network) and a test MCP server."""

from __future__ import annotations

import copy
import re
import threading
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import anyio
import anyio.to_thread
import pytest
from mcp.server.mcpserver import MCPServer

from app.modules.chat.llm import LlmReply, TextDelta, ToolCall

MODEL = "gpt-6-luna"  # the default option's model


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def pieces(text: str) -> list[str]:
    """Split text into word-sized pieces the way a model streams it ("Hi", " there", "!")."""
    return re.findall(r"\s*\S+|\s+", text)


class FakeLlm:
    """Streams scripted replies in order and records every request it gets.

    Each reply's text is streamed as word-sized `TextDelta`s, then the reply itself.
    `piece_delay` waits between pieces; `hold` (a threading.Event) holds back every piece after
    the first until it is set, so a test can check what arrived before the call finished.
    """

    model = MODEL

    def __init__(
        self,
        replies: list[LlmReply],
        on_call: Callable[[int], Awaitable[None]] | None = None,
        piece_delay: float = 0.0,
        hold: threading.Event | None = None,
    ) -> None:
        self.replies = list(replies)
        self.on_call = on_call
        self.piece_delay = piece_delay
        self.hold = hold
        self.finished = 0
        self.calls: list[list[dict[str, Any]]] = []
        self.tools: list[list[dict[str, Any]]] = []
        self.max_output_tokens: list[int] = []

    async def stream(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], max_output_tokens: int
    ) -> AsyncIterator[TextDelta | LlmReply]:
        self.calls.append(copy.deepcopy(messages))
        self.tools.append(tools)
        self.max_output_tokens.append(max_output_tokens)
        if self.on_call is not None:
            await self.on_call(len(self.calls))
        if not self.replies:
            raise AssertionError("FakeLlm ran out of scripted replies")
        reply = self.replies.pop(0)
        for index, piece in enumerate(pieces(reply.text)):
            if index > 0 and self.hold is not None:
                await anyio.to_thread.run_sync(self.hold.wait)
            if index > 0 and self.piece_delay:
                await anyio.sleep(self.piece_delay)
            yield TextDelta(piece)
        self.finished += 1
        yield reply


def answer(text: str, tokens: tuple[int, int] = (10, 5)) -> LlmReply:
    return LlmReply(text=text, tool_calls=(), input_tokens=tokens[0], output_tokens=tokens[1])


def call_tools(
    *calls: tuple[str, str], tokens: tuple[int, int] = (10, 5), text: str = ""
) -> LlmReply:
    """A reply asking for tool calls, each given as (tool name, JSON arguments)."""
    return LlmReply(
        text=text,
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
