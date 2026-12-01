"""REQ-005 AC-1 to AC-3: answers stream as `answer_delta` events (recorded replies, no network)."""

from __future__ import annotations

import json
import logging
import threading
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from tests.app.conftest import FakeLlm, answer, call_tools, echo_server, pieces
from tests.app.test_chat_agent import run

URL = "/v2/api/chat"


def deltas(events: list[dict[str, Any]]) -> list[str]:
    return [e["text"] for e in events if e["type"] == "answer_delta"]


@pytest.mark.anyio
@pytest.mark.req("REQ-005.AC-1")
async def test_answer_arrives_as_deltas_that_add_up_to_the_answer() -> None:
    text = "Data analysts in Singapore often list SQL, Python and Excel."
    events = await run(FakeLlm([answer(text)]))
    types = [e["type"] for e in events]
    assert types[0] == "run"
    assert types[-1] == "done"
    assert types[1:-1] == ["answer_delta"] * len(pieces(text))
    assert "".join(deltas(events)) == events[-1]["answer"] == text


@pytest.mark.anyio
@pytest.mark.req("REQ-005.AC-1")
async def test_deltas_of_the_final_call_add_up_after_a_tool_step() -> None:
    llm = FakeLlm(
        [
            call_tools(("test__echo", '{"text": "x"}'), text="Let me check."),
            answer("Checked: all good."),
        ]
    )
    events = await run(llm, {"test": echo_server([])})
    after_tools = events[[e["type"] for e in events].index("tool_result") + 1 :]
    assert "".join(deltas(after_tools)) == events[-1]["answer"] == "Checked: all good."


@pytest.mark.req("REQ-005.AC-2")
def test_first_piece_reaches_the_client_before_the_model_call_finishes() -> None:
    hold = threading.Event()
    llm = FakeLlm([answer("First piece then the rest.")], hold=hold)
    client = TestClient(create_app(Settings(environment="ci", version="t"), llm=llm, servers={}))
    received: list[dict[str, Any]] = []
    with client.stream("POST", URL, json={"message": "hi"}) as response:
        lines = response.iter_lines()
        for line in lines:
            received.append(json.loads(line))
            if received[-1]["type"] == "answer_delta":
                break
        assert received[-1] == {"type": "answer_delta", "text": "First"}
        assert llm.finished == 0  # the model call is still running
        hold.set()
        received.extend(json.loads(line) for line in lines if line)
    assert llm.finished == 1
    assert received[-1]["answer"] == "First piece then the rest."


@pytest.mark.anyio
@pytest.mark.req("REQ-005.AC-3")
async def test_text_before_tool_calls_streams_first_and_tokens_are_still_counted(
    caplog: pytest.LogCaptureFixture,
) -> None:
    llm = FakeLlm(
        [
            call_tools(("test__echo", '{"text": "x"}'), text="Let me look.", tokens=(70, 9)),
            answer("Found it.", tokens=(80, 4)),
        ]
    )
    with caplog.at_level(logging.INFO):
        events = await run(llm, {"test": echo_server([])})
    types = [e["type"] for e in events]
    # The pre-tool text comes before the tool call, so the page can turn it into a step.
    assert types.index("answer_delta") < types.index("tool_call")
    assert "".join(deltas(events[: types.index("tool_call")])) == "Let me look."
    logged = [vars(r) for r in caplog.records if r.getMessage() == "llm_call"]
    assert [(r["input_tokens"], r["output_tokens"]) for r in logged] == [(70, 9), (80, 4)]
