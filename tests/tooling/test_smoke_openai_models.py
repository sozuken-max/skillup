"""REQ-006 AC-7: the real-request smoke test, driven here by fake models (no tokens spent)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest

from app.modules.chat.config import ModelOption
from app.modules.chat.llm import LlmReply, OpenAiLlm, OpenAiResponsesLlm, TextDelta
from scripts import smoke_openai_models as smoke

pytestmark = pytest.mark.req("REQ-006.AC-7")


class Rejected(Exception):
    status_code = 400
    code = None
    param = "reasoning_effort"


class Fake:
    def __init__(self, option: ModelOption, fail: bool) -> None:
        self.model = option.model
        self.fail = fail
        self.seen: list[tuple[list[dict[str, Any]], list[dict[str, Any]], int]] = []

    async def stream(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], max_output_tokens: int
    ) -> AsyncIterator[TextDelta | LlmReply]:
        self.seen.append((messages, tools, max_output_tokens))
        if self.fail:
            raise Rejected("Unsupported parameter with tools")
        yield TextDelta("5")
        yield LlmReply("5", (), 120, 8)


def test_every_option_gets_one_small_request_with_a_tool_and_a_tool_result(
    capsys: pytest.CaptureFixture[str],
) -> None:
    made: list[Fake] = []

    def make(option: ModelOption) -> Any:
        made.append(Fake(option, fail=False))
        return made[-1]

    assert smoke.main(make) == 0
    assert [f.model for f in made] == ["gpt-6-luna", "gpt-5.6-luna", "gpt-6.2-sol"]
    messages, tools, cap = made[0].seen[0]
    assert cap == 32
    assert tools[0]["function"]["name"] == "test__add"
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "tool"]
    assert "fast (gpt-6-luna): ok, 128 tokens" in capsys.readouterr().out


def test_an_api_rejection_fails_with_its_details(capsys: pytest.CaptureFixture[str]) -> None:
    def make(option: ModelOption) -> Any:
        return Fake(option, fail=option.id == "deep")

    assert smoke.main(make) == 1
    out = capsys.readouterr().out
    assert (
        "::error::deep (gpt-6.2-sol): Rejected status_code=400 param=reasoning_effort "
        "Unsupported parameter with tools"
    ) in out


def test_a_stream_without_a_reply_fails() -> None:
    class Silent:
        model = "m"

        async def stream(
            self,
            messages: list[dict[str, Any]],
            tools: list[dict[str, Any]],
            max_output_tokens: int,
        ) -> AsyncIterator[TextDelta | LlmReply]:
            yield TextDelta("x")

    assert smoke.check(lambda option: Silent()) == [
        f"{o}: RuntimeError no reply"
        for o in ("fast (gpt-6-luna)", "reasoning (gpt-5.6-luna)", "deep (gpt-6.2-sol)")
    ]


def test_without_a_key_it_skips(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert smoke.main() == 0
    assert "skipping" in capsys.readouterr().out


def test_with_a_key_it_builds_the_same_wrappers_as_mya(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    built: list[Any] = []

    def capture(make: Any) -> list[str]:
        from app.modules.chat.config import load_agent_config

        built.extend(make(option) for option in load_agent_config().models)
        return []

    monkeypatch.setattr(smoke, "check", capture)
    assert smoke.main() == 0
    assert [type(llm) for llm in built] == [OpenAiLlm, OpenAiResponsesLlm, OpenAiResponsesLlm]


def test_all_options_share_one_event_loop() -> None:
    import asyncio

    loops: list[int] = []

    class LoopRecorder:
        model = "m"

        async def stream(
            self,
            messages: list[dict[str, Any]],
            tools: list[dict[str, Any]],
            max_output_tokens: int,
        ) -> AsyncIterator[TextDelta | LlmReply]:
            loops.append(id(asyncio.get_running_loop()))
            yield LlmReply("ok", (), 1, 1)

    assert smoke.check(lambda option: LoopRecorder()) == []
    assert len(loops) == 3
    assert len(set(loops)) == 1
