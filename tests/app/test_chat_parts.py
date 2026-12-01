"""Unit tests for the chat building blocks: OpenAI wrapper (recorded responses), toolbox,
rate limiter, startup wiring and failure paths. No network."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anyio
import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from mcp.server.mcpserver import MCPServer

from app.core.config import Settings
from app.core.mcp import Toolbox
from app.main import create_app
from app.modules.chat import api as chat_api
from app.modules.chat.agent import GENERIC_ERROR, run_agent
from app.modules.chat.config import ConfigError, load_agent_config
from app.modules.chat.llm import LlmReply, OpenAiLlm, TextDelta, ToolCall
from app.modules.chat.ratelimit import RateLimiter, client_ip
from tests.app.conftest import FakeLlm, answer, call_tools
from tests.app.test_chat_agent import PROMPTS, config_with, run


class RecordedCompletions:
    """Stands in for AsyncOpenAI().chat.completions, replaying recorded stream chunks."""

    def __init__(self, chunks: list[Any]) -> None:
        self.chunks = chunks
        self.requests: list[dict[str, Any]] = []

    async def create(self, **request: Any) -> Any:
        self.requests.append(request)

        async def replay() -> Any:
            for chunk in self.chunks:
                yield chunk

        return replay()


def openai_client(chunks: list[Any]) -> tuple[Any, RecordedCompletions]:
    completions = RecordedCompletions(chunks)
    return SimpleNamespace(chat=SimpleNamespace(completions=completions)), completions


def chunk(content: str | None = None, tool_calls: list[Any] | None = None) -> Any:
    delta = SimpleNamespace(content=content, tool_calls=tool_calls)
    return SimpleNamespace(choices=[SimpleNamespace(delta=delta)], usage=None)


def fragment(index: int, call_id: str | None, name: str | None, arguments: str | None) -> Any:
    function = (
        None
        if name is None and arguments is None
        else SimpleNamespace(name=name, arguments=arguments)
    )
    return SimpleNamespace(index=index, id=call_id, function=function)


def usage_chunk(prompt: int, completion: int) -> Any:
    usage = SimpleNamespace(prompt_tokens=prompt, completion_tokens=completion)
    return SimpleNamespace(choices=[], usage=usage)


async def collect(llm: OpenAiLlm, tools: list[dict[str, Any]]) -> list[Any]:
    return [item async for item in llm.stream([{"role": "user", "content": "q"}], tools, 99)]


@pytest.mark.anyio
async def test_openai_wrapper_streams_text_then_the_full_reply() -> None:
    client, completions = openai_client(
        [chunk("Hel"), chunk("lo"), chunk(None), usage_chunk(11, 7)]
    )
    items = await collect(OpenAiLlm(client, "m-1"), [])
    assert items[:2] == [TextDelta("Hel"), TextDelta("lo")]
    assert items[2] == LlmReply(text="Hello", tool_calls=(), input_tokens=11, output_tokens=7)
    assert len(items) == 3
    assert completions.requests[0] == {
        "model": "m-1",
        "messages": [{"role": "user", "content": "q"}],
        "max_completion_tokens": 99,
        "stream": True,
        "stream_options": {"include_usage": True},
    }


@pytest.mark.anyio
async def test_openai_wrapper_assembles_streamed_tool_calls() -> None:
    client, completions = openai_client(
        [
            chunk(tool_calls=[fragment(0, "c1", "t__x", '{"a"'), fragment(1, "c2", "t__y", "")]),
            chunk(tool_calls=[fragment(0, None, None, ":1}"), fragment(1, None, None, "{}")]),
            chunk(tool_calls=[fragment(2, "c3", None, None)]),  # never named: dropped
        ]
    )
    tools = [{"type": "function", "function": {"name": "t__x"}}]
    items = await collect(OpenAiLlm(client, "m-1"), tools)
    reply = items[-1]
    assert isinstance(reply, LlmReply)
    assert reply.tool_calls == (
        ToolCall(id="c1", name="t__x", arguments='{"a":1}'),
        ToolCall(id="c2", name="t__y", arguments="{}"),
    )
    assert (reply.text, reply.input_tokens, reply.output_tokens) == ("", 0, 0)
    assert completions.requests[0]["tools"] == tools


def test_app_builds_an_openai_client_when_a_key_is_set() -> None:
    app = create_app(Settings(environment="ci", version="t", openai_api_key="sk-test"))
    assert app.title == "SkillUp v2"


def test_settings_repr_hides_the_key() -> None:
    assert "sk-test" not in repr(Settings(environment="ci", version="t", openai_api_key="sk-test"))


def test_missing_config_file_fails(tmp_path: Path) -> None:
    with pytest.raises(ConfigError):
        load_agent_config(tmp_path / "missing.yaml")


@pytest.mark.anyio
async def test_slow_tool_times_out_and_the_model_hears_about_it() -> None:
    server = MCPServer("slow")

    @server.tool(description="Never finishes in time.")
    async def wait() -> str:  # pyright: ignore[reportUnusedFunction]
        await anyio.sleep(5)
        return "late"

    llm = FakeLlm([call_tools(("slow__wait", "{}")), answer("Gave up on the tool.")])
    with anyio.fail_after(4):
        events = await run(llm, {"slow": server}, config_with(tool_timeout_seconds=0.2))
    result = next(e for e in events if e["type"] == "tool_result")
    assert result["error"] is True
    assert "longer than 0.2 seconds" in result["content"]
    assert events[-1]["answer"] == "Gave up on the tool."


@pytest.mark.anyio
async def test_toolbox_lists_tools_with_server_prefix() -> None:
    server = MCPServer("s")

    @server.tool(description="Add.")
    def add(a: int, b: int) -> int:  # pyright: ignore[reportUnusedFunction]
        return a + b

    async with Toolbox.open({"calc": server}) as toolbox:
        assert [spec.name for spec in toolbox.specs] == ["calc__add"]
        assert toolbox.llm_tools()[0]["function"]["parameters"]["required"] == ["a", "b"]
        outcome = await toolbox.call("calc__add", {"a": 2, "b": 3})
        assert (outcome.content, outcome.is_error) == ("5", False)


def test_server_start_failure_ends_the_stream_with_the_generic_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Broken:
        @staticmethod
        def open(servers: Any) -> Any:
            raise RuntimeError("cannot start MCP server: secret detail")

    monkeypatch.setattr(chat_api, "Toolbox", Broken)
    app = create_app(Settings(environment="ci", version="t"), llm=FakeLlm([]), servers={})
    response = TestClient(app).post("/v2/api/chat", json={"message": "hi"})
    last = json.loads(response.text.splitlines()[-1])
    assert last["message"] == GENERIC_ERROR
    assert "secret" not in response.text


def test_rate_limiter_window_and_memory_cap() -> None:
    now = [0.0]
    limiter = RateLimiter(limit=1, window_seconds=10, clock=lambda: now[0], max_clients=2)
    assert limiter.allow("a")
    assert not limiter.allow("a")
    now[0] = 10.0
    assert limiter.allow("a")  # the earlier run left the window
    assert limiter.allow("b")
    assert limiter.allow("c")  # forgets "a", the least recently seen
    assert limiter.allow("a")


def make_request(headers: dict[str, str], client: tuple[str, int] | None) -> Request:
    scope: dict[str, Any] = {
        "type": "http",
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
        "client": client,
    }
    return Request(scope)


def test_client_ip_uses_the_last_forwarded_address() -> None:
    spoofed = make_request({"X-Forwarded-For": "1.2.3.4, 203.0.113.7"}, ("10.0.0.1", 1))
    assert client_ip(spoofed) == "203.0.113.7"
    assert client_ip(make_request({}, ("10.0.0.1", 1))) == "10.0.0.1"
    assert client_ip(make_request({}, None)) == "unknown"


def test_prompts_wrap_tool_results_without_format_errors() -> None:
    wrapped = PROMPTS.wrap_tool_result("t__x", "a {brace} b")
    assert "a {brace} b" in wrapped
    assert 'tool="t__x"' in wrapped


class NoFinalReply:
    """A model stream that breaks off after some text, without the final reply."""

    model = "gpt-4o-mini-2024-07-18"

    async def stream(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], max_output_tokens: int
    ) -> AsyncIterator[TextDelta | LlmReply]:
        yield TextDelta("partial")


@pytest.mark.anyio
async def test_stream_without_a_final_reply_ends_with_the_generic_error() -> None:
    async with Toolbox.open({}) as toolbox:
        events = [
            e
            async for e in run_agent(
                message="hi",
                history=[],
                llm=NoFinalReply(),
                toolbox=toolbox,
                config=load_agent_config(),
                prompts=PROMPTS,
                run_id="r",
            )
        ]
    assert events[-1] == {"type": "error", "message": GENERIC_ERROR, "run_id": "r"}
