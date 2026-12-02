"""REQ-001: the reasoning loop, its limits, prompts and logging (no network, no live LLM)."""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import anyio
import pytest

from app.core.logging import JsonFormatter
from app.core.mcp import ServerLike, Toolbox
from app.modules.chat.agent import GENERIC_ERROR, run_agent
from app.modules.chat.config import AgentConfig, load_agent_config
from app.modules.chat.prompts import Prompts, load_prompts
from tests.app.conftest import FakeLlm, answer, call_tools, echo_server

pytestmark = pytest.mark.anyio

PROMPTS = load_prompts()


def kinds(events: list[dict[str, Any]]) -> list[str]:
    """Event types, leaving out streamed answer pieces (covered by REQ-005's tests)."""
    return [e["type"] for e in events if e["type"] != "answer_delta"]


def config_with(**limits: float) -> AgentConfig:
    base = load_agent_config()
    return base.model_copy(update={"limits": base.limits.model_copy(update=limits)})


async def run(
    llm: FakeLlm,
    servers: Mapping[str, ServerLike] | None = None,
    config: AgentConfig | None = None,
    prompts: Prompts = PROMPTS,
    message: str = "hello",
    history: Sequence[dict[str, str]] = (),
    clock: Any = None,
    option: Any = None,
) -> list[dict[str, Any]]:
    extra: dict[str, Any] = {} if clock is None else {"clock": clock}
    if option is not None:
        extra["option"] = option
    async with Toolbox.open(servers or {}) as toolbox:
        return [
            event
            async for event in run_agent(
                message=message,
                history=list(history),
                llm=llm,
                toolbox=toolbox,
                config=config or load_agent_config(),
                prompts=prompts,
                run_id="run-1",
                **extra,
            )
        ]


@pytest.mark.req("REQ-001.AC-5")
async def test_agent_calls_tools_over_mcp_and_feeds_results_back_as_data() -> None:
    calls: list[str] = []
    llm = FakeLlm(
        [
            call_tools(("test__echo", '{"text": "one"}')),
            call_tools(("test__echo", '{"text": "two"}')),
            answer("Both echoed."),
        ]
    )
    events = await run(llm, {"test": echo_server(calls)})

    assert len(llm.calls) == 3
    assert calls == ["one", "two"]  # two MCP tools/call requests reached the server
    assert kinds(events) == [
        "run",
        "tool_call",
        "tool_result",
        "tool_call",
        "tool_result",
        "done",
    ]
    events = [e for e in events if e["type"] != "answer_delta"]
    assert events[1] == {"type": "tool_call", "tool": "test__echo", "arguments": {"text": "one"}}
    assert events[2] == {
        "type": "tool_result",
        "tool": "test__echo",
        "content": "echo: one",
        "error": False,
    }
    assert events[-1] == {
        "type": "done",
        "run_id": "run-1",
        "answer": "Both echoed.",
        "end_reason": "answered",
    }
    # The tool is offered under its MCP server name, and its result reaches the model wrapped in
    # the data section from app/prompts/chat/tool_result.md.
    assert llm.tools[0][0]["function"]["name"] == "test__echo"
    tool_message = llm.calls[1][-1]
    assert tool_message["role"] == "tool"
    assert tool_message["tool_call_id"] == "call_0"
    assert tool_message["content"] == PROMPTS.tool_result.replace("{tool}", "test__echo").replace(
        "{content}", "echo: one"
    )


@pytest.mark.req("REQ-001.AC-5")
async def test_tool_errors_and_bad_arguments_go_back_to_the_model() -> None:
    calls: list[str] = []
    llm = FakeLlm(
        [
            call_tools(("test__echo", "not json"), ("test__echo", '{"wrong": 1}'), ("nope", "{}")),
            answer("Recovered."),
        ]
    )
    events = await run(llm, {"test": echo_server(calls)})
    results = [e for e in events if e["type"] == "tool_result"]
    assert [r["error"] for r in results] == [True, True, True]
    assert "JSON object" in results[0]["content"]
    assert "Unknown tool" in results[2]["content"]
    assert calls == []
    assert events[-1]["answer"] == "Recovered."


@pytest.mark.req("REQ-001.AC-6")
async def test_direct_answer_makes_one_llm_call_and_no_mcp_call() -> None:
    calls: list[str] = []
    llm = FakeLlm([answer("Hi! How can I help?")])
    events = await run(llm, {"test": echo_server(calls)})
    assert len(llm.calls) == 1
    assert calls == []
    assert kinds(events) == ["run", "done"]
    assert events[-1]["answer"] == "Hi! How can I help?"
    assert events[-1]["end_reason"] == "answered"


def assert_stopped_by(events: list[dict[str, Any]], limit: str) -> None:
    assert events[-1] == {
        "type": "done",
        "run_id": "run-1",
        "answer": PROMPTS.limit_reached,
        "end_reason": f"limit_{limit}",
    }


@pytest.mark.req("REQ-001.AC-7")
async def test_llm_call_limit_stops_the_run() -> None:
    calls: list[str] = []
    llm = FakeLlm([call_tools(("test__echo", '{"text": "x"}'))] * 5)
    events = await run(llm, {"test": echo_server(calls)}, config_with(llm_calls=2))
    assert len(llm.calls) == 2
    assert len(calls) == 2
    assert_stopped_by(events, "llm_calls")


@pytest.mark.req("REQ-001.AC-7")
async def test_tool_call_limit_stops_the_run() -> None:
    calls: list[str] = []
    llm = FakeLlm([call_tools(("test__echo", '{"text": "a"}'), ("test__echo", '{"text": "b"}'))])
    events = await run(llm, {"test": echo_server(calls)}, config_with(tool_calls=1))
    assert calls == ["a"]
    assert len(llm.calls) == 1
    assert_stopped_by(events, "tool_calls")


@pytest.mark.req("REQ-001.AC-7")
async def test_token_limit_stops_the_run() -> None:
    calls: list[str] = []
    llm = FakeLlm([call_tools(("test__echo", '{"text": "a"}'), tokens=(90, 20)), answer("x")])
    events = await run(llm, {"test": echo_server(calls)}, config_with(total_tokens=100))
    assert len(llm.calls) == 1
    assert_stopped_by(events, "total_tokens")


@pytest.mark.req("REQ-001.AC-7")
async def test_cost_limit_stops_the_run() -> None:
    calls: list[str] = []
    llm = FakeLlm([call_tools(("test__echo", '{"text": "a"}'), tokens=(1000, 1000)), answer("x")])
    events = await run(llm, {"test": echo_server(calls)}, config_with(cost_usd=0.0001))
    assert len(llm.calls) == 1
    assert_stopped_by(events, "cost_usd")


@pytest.mark.req("REQ-001.AC-7")
async def test_time_limit_stops_the_run_before_the_next_step() -> None:
    now = [0.0]

    async def slow(_: int) -> None:
        now[0] += 46  # the model call took 46 s

    calls: list[str] = []
    llm = FakeLlm([call_tools(("test__echo", '{"text": "a"}'))], on_call=slow)
    events = await run(llm, {"test": echo_server(calls)}, clock=lambda: now[0])
    assert calls == []
    assert len(llm.calls) == 1
    assert_stopped_by(events, "run_seconds")


@pytest.mark.req("REQ-001.AC-7")
async def test_time_limit_cuts_off_a_hanging_model_call() -> None:
    async def hang(_: int) -> None:
        await anyio.sleep(5)

    llm = FakeLlm([answer("too late")], on_call=hang)
    with anyio.fail_after(3):
        events = await run(llm, config=config_with(run_seconds=0.2))
    assert len(llm.calls) == 1
    assert_stopped_by(events, "run_seconds")


@pytest.mark.req("REQ-001.AC-9")
async def test_system_prompt_comes_from_the_prompt_file(tmp_path: Path) -> None:
    for name, text in {
        "system.md": "You are TestBot, a prompt read from a file.",
        "limit_reached.md": "limit",
        "tool_result.md": "[{tool}] {content}",
    }.items():
        (tmp_path / name).write_text(text + "\n")
    llm = FakeLlm([answer("ok")])
    await run(llm, prompts=load_prompts(tmp_path), history=[{"role": "user", "content": "earlier"}])
    assert llm.calls[0][0] == {
        "role": "system",
        "content": "You are TestBot, a prompt read from a file.",
    }
    assert llm.calls[0][1:] == [
        {"role": "user", "content": "earlier"},
        {"role": "user", "content": "hello"},
    ]


@pytest.mark.req("REQ-001.AC-10")
async def test_each_llm_call_logs_one_line_with_ids_and_counts_only(
    caplog: pytest.LogCaptureFixture,
) -> None:
    private_message = "my secret question about salaries"
    private_history = "an earlier private turn"
    private_answer = "a private answer text"
    calls: list[str] = []
    llm = FakeLlm(
        [
            call_tools(("test__echo", '{"text": "tool data"}'), tokens=(120, 30)),
            answer(private_answer, tokens=(200, 40)),
        ]
    )
    with caplog.at_level(logging.INFO):
        await run(
            llm,
            {"test": echo_server(calls)},
            message=private_message,
            history=[{"role": "user", "content": private_history}],
        )

    llm_lines = [r for r in caplog.records if r.getMessage() == "llm_call"]
    assert len(llm_lines) == 2
    first = vars(llm_lines[0])
    assert first["run_id"] == "run-1"
    assert first["model"] == "gpt-6-luna"
    assert (first["input_tokens"], first["output_tokens"]) == (120, 30)
    assert first["latency_ms"] >= 0
    assert first["cost_usd"] == pytest.approx((120 * 0.10 + 30 * 0.50) / 1_000_000)

    formatted = "\n".join(JsonFormatter().format(r) for r in caplog.records)
    for text in (private_message, private_history, private_answer, "tool data"):
        assert text not in formatted


@pytest.mark.req("REQ-001.AC-11")
async def test_failure_yields_a_generic_error_event_only(caplog: pytest.LogCaptureFixture) -> None:
    async def boom(_: int) -> None:
        raise RuntimeError("internal detail: api key sk-123 rejected")

    llm = FakeLlm([answer("never")], on_call=boom)
    with caplog.at_level(logging.INFO):
        events = await run(llm)
    assert events[-1] == {"type": "error", "message": GENERIC_ERROR, "run_id": "run-1"}
    assert "internal detail" not in json.dumps(events)
    assert "sk-123" not in "\n".join(JsonFormatter().format(r) for r in caplog.records)


@pytest.mark.req("REQ-001.AC-11")
async def test_missing_model_client_yields_the_generic_error() -> None:
    async with Toolbox.open({}) as toolbox:
        events = [
            e
            async for e in run_agent(
                message="hi",
                history=[],
                llm=None,
                toolbox=toolbox,
                config=load_agent_config(),
                prompts=PROMPTS,
                run_id="run-1",
            )
        ]
    assert events[-1] == {"type": "error", "message": GENERIC_ERROR, "run_id": "run-1"}


class FakeApiError(Exception):
    """Shaped like openai.APIStatusError: status code plus fixed error labels."""

    status_code = 400
    code = "unsupported_parameter"
    type = "invalid_request_error"
    param = "reasoning_effort"


@pytest.mark.req("REQ-001.AC-10")
async def test_api_failures_log_status_and_error_labels_but_no_message(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def reject(_: int) -> None:
        raise FakeApiError("Unsupported value in message: 'my private question'")

    with caplog.at_level(logging.INFO):
        events = await run(
            FakeLlm([answer("never")], on_call=reject), message="my private question"
        )
    assert events[-1]["message"] == GENERIC_ERROR
    line = vars(next(r for r in caplog.records if r.getMessage() == "run_failed"))
    assert line["error_type"] == "FakeApiError"
    assert (line["status_code"], line["api_code"]) == (400, "unsupported_parameter")
    assert (line["api_type"], line["api_param"]) == ("invalid_request_error", "reasoning_effort")
    formatted = "\n".join(JsonFormatter().format(r) for r in caplog.records)
    assert "private" not in formatted
