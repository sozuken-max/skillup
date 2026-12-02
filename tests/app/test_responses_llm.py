"""REQ-006 AC-4: options that reason use the Responses API (recorded event streams, no network)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.modules.chat.llm import (
    LlmReply,
    LlmStreamFailed,
    OpenAiLlm,
    OpenAiResponsesLlm,
    TextDelta,
    ToolCall,
    build_llm,
    to_responses_input,
)

pytestmark = pytest.mark.req("REQ-006.AC-4")

TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {"name": "jobs_bq__run_readonly_sql", "description": "SQL", "parameters": {}},
    }
]
MESSAGES: list[dict[str, Any]] = [
    {"role": "system", "content": "You are Mya."},
    {"role": "system", "content": "# Jobs data"},
    {"role": "user", "content": "earlier question"},
    {"role": "assistant", "content": "earlier answer"},
    {"role": "user", "content": "How many listings?"},
    {
        "role": "assistant",
        "content": "Let me check.",
        "tool_calls": [
            {
                "id": "call_1",
                "type": "function",
                "function": {"name": "jobs_bq__run_readonly_sql", "arguments": '{"sql": "x"}'},
            }
        ],
    },
    {"role": "tool", "tool_call_id": "call_1", "content": "<tool_result>45</tool_result>"},
]


class RecordedResponses:
    """Stands in for AsyncOpenAI().responses, replaying recorded stream events."""

    def __init__(self, events: list[Any]) -> None:
        self.events = events
        self.requests: list[dict[str, Any]] = []

    async def create(self, **request: Any) -> Any:
        self.requests.append(request)

        async def replay() -> Any:
            for event in self.events:
                yield event

        return replay()


def client_with(events: list[Any]) -> tuple[Any, RecordedResponses]:
    responses = RecordedResponses(events)
    return SimpleNamespace(responses=responses), responses


def usage(inputs: int, outputs: int, cached: int, reasoning: int) -> Any:
    return SimpleNamespace(
        input_tokens=inputs,
        output_tokens=outputs,
        input_tokens_details=SimpleNamespace(cached_tokens=cached),
        output_tokens_details=SimpleNamespace(reasoning_tokens=reasoning),
    )


def event(kind: str, **fields: Any) -> Any:
    return SimpleNamespace(type=kind, **fields)


def test_messages_become_instructions_and_input_items() -> None:
    instructions, items = to_responses_input(MESSAGES)
    assert instructions == "You are Mya.\n\n# Jobs data"
    assert items == [
        {"role": "user", "content": "earlier question"},
        {"role": "assistant", "content": "earlier answer"},
        {"role": "user", "content": "How many listings?"},
        {"role": "assistant", "content": "Let me check."},
        {
            "type": "function_call",
            "call_id": "call_1",
            "name": "jobs_bq__run_readonly_sql",
            "arguments": '{"sql": "x"}',
        },
        {
            "type": "function_call_output",
            "call_id": "call_1",
            "output": "<tool_result>45</tool_result>",
        },
    ]


@pytest.mark.anyio
async def test_request_carries_reasoning_effort_output_cap_and_store_false() -> None:
    client, responses = client_with(
        [event("response.completed", response=SimpleNamespace(usage=usage(9, 3, 0, 0)))]
    )
    _ = [
        i
        async for i in OpenAiResponsesLlm(client, "gpt-6.2-sol", "low").stream(
            MESSAGES, TOOLS, 6000
        )
    ]
    request = responses.requests[0]
    assert request["reasoning"] == {"effort": "low"}
    assert request["max_output_tokens"] == 6000
    assert request["store"] is False
    assert request["stream"] is True
    assert request["model"] == "gpt-6.2-sol"
    assert request["tools"] == [
        {
            "type": "function",
            "name": "jobs_bq__run_readonly_sql",
            "description": "SQL",
            "parameters": {},
        }
    ]
    assert "reasoning_effort" not in request
    assert "max_completion_tokens" not in request


@pytest.mark.anyio
async def test_text_streams_and_tool_calls_and_usage_are_read() -> None:
    call = SimpleNamespace(type="function_call", call_id="c9", name="t__x", arguments='{"a":1}')
    events = [
        event("response.reasoning_summary_text.delta", delta="thinking"),
        event("response.output_text.delta", delta="Hel"),
        event("response.output_text.delta", delta="lo"),
        event("response.output_item.done", item=SimpleNamespace(type="reasoning")),
        event("response.output_item.done", item=call),
        event("response.completed", response=SimpleNamespace(usage=usage(1000, 300, 800, 250))),
    ]
    client, _ = client_with(events)
    items = [
        i async for i in OpenAiResponsesLlm(client, "gpt-5.6-luna", "medium").stream([], [], 99)
    ]
    assert items[:2] == [TextDelta("Hel"), TextDelta("lo")]
    assert items[2] == LlmReply(
        "Hello",
        (ToolCall("c9", "t__x", '{"a":1}'),),
        1000,
        300,
        cached_input_tokens=800,
        reasoning_tokens=250,
    )


@pytest.mark.anyio
async def test_incomplete_responses_still_return_what_was_written() -> None:
    events = [
        event("response.output_text.delta", delta="Partial"),
        event("response.incomplete", response=SimpleNamespace(usage=usage(10, 32, 0, 30))),
    ]
    client, _ = client_with(events)
    items = [i async for i in OpenAiResponsesLlm(client, "gpt-5.6-luna").stream([], [], 32)]
    reply = items[-1]
    assert isinstance(reply, LlmReply)
    assert (reply.text, reply.output_tokens, reply.reasoning_tokens) == ("Partial", 32, 30)
    assert "reasoning" not in client.responses.requests[0]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("failure", "code"),
    [
        (
            event(
                "response.failed",
                response=SimpleNamespace(error=SimpleNamespace(code="server_error")),
            ),
            "server_error",
        ),
        (event("error", code="rate_limit_exceeded"), "rate_limit_exceeded"),
        (event("error"), "error"),
    ],
)
async def test_stream_failures_raise_with_the_api_code(failure: Any, code: str) -> None:
    client, _ = client_with([event("response.output_text.delta", delta="x"), failure])
    with pytest.raises(LlmStreamFailed) as caught:
        _ = [i async for i in OpenAiResponsesLlm(client, "gpt-6.2-sol", "low").stream([], [], 9)]
    assert caught.value.code == code


def test_options_that_reason_use_the_responses_api() -> None:
    client = SimpleNamespace()
    assert isinstance(build_llm(client, "gpt-6.2-sol", "low"), OpenAiResponsesLlm)
    assert isinstance(build_llm(client, "gpt-5.6-luna", "medium"), OpenAiResponsesLlm)
    assert isinstance(build_llm(client, "gpt-6-luna", "none"), OpenAiLlm)
    assert isinstance(build_llm(client, "gpt-6-luna", None), OpenAiLlm)
