"""Send one tiny real request per model option, built exactly as Mya builds it (REQ-006 AC-7).

Unit tests use recorded replies and can't see what OpenAI accepts; this can. Each request has a
tool, the option's reasoning setting, streaming, and a finished tool call in the history, with
output capped at 32 tokens: about 150 tokens per option. CI runs it only when model settings or
the model wrapper change. Without OPENAI_API_KEY it skips with a warning.

Usage:
    python -m scripts.smoke_openai_models
"""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

import anyio

from app.modules.chat.config import ModelOption, load_agent_config
from app.modules.chat.llm import Llm, LlmReply, build_llm

MAX_OUTPUT_TOKENS = 32  # parameter errors come back before any output is generated
TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "test__add",
            "description": "Add two numbers.",
            "parameters": {
                "type": "object",
                "properties": {"a": {"type": "number"}, "b": {"type": "number"}},
                "required": ["a", "b"],
                "additionalProperties": False,
            },
        },
    }
]
MESSAGES: list[dict[str, Any]] = [
    {"role": "system", "content": "Answer in one short sentence."},
    {"role": "user", "content": "What is 2 + 3?"},
    {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": "call_smoke",
                "type": "function",
                "function": {"name": "test__add", "arguments": '{"a": 2, "b": 3}'},
            }
        ],
    },
    {"role": "tool", "tool_call_id": "call_smoke", "content": "5"},
]

LlmFactory = Callable[[ModelOption], Llm]


async def _ask(llm: Llm) -> LlmReply:
    reply: LlmReply | None = None
    async for item in llm.stream(MESSAGES, TOOLS, MAX_OUTPUT_TOKENS):
        if isinstance(item, LlmReply):
            reply = item
    if reply is None:
        raise RuntimeError("no reply")
    return reply


def check(make_llm: LlmFactory) -> list[str]:
    # One event loop for all options: an HTTP client's pooled connections belong to the loop
    # that opened them, so a fresh loop per option breaks the client (as Mya's server never does).
    return anyio.run(_check_all, make_llm)


async def _check_all(make_llm: LlmFactory) -> list[str]:
    problems: list[str] = []
    for option in load_agent_config().models:
        try:
            reply = await _ask(make_llm(option))
            tokens = reply.input_tokens + reply.output_tokens
            print(f"{option.id} ({option.model}): ok, {tokens} tokens")
        except Exception as error:
            details = [type(error).__name__]
            for attribute in ("status_code", "code", "param"):
                value = getattr(error, attribute, None)
                if value:
                    details.append(f"{attribute}={value}")
            # The requests are synthetic, so the API's message is safe to show in CI logs.
            details.append(str(getattr(error, "message", "") or error).splitlines()[0][:300])
            problems.append(f"{option.id} ({option.model}): {' '.join(details)}")
    return problems


def main(make_llm: LlmFactory | None = None) -> int:
    if make_llm is None:
        key = os.environ.get("OPENAI_API_KEY", "")
        if not key:
            print("::warning::OPENAI_API_KEY is not set; skipping the model smoke test.")
            return 0
        from openai import AsyncOpenAI

        client = AsyncOpenAI(api_key=key, max_retries=1)

        def real_llm(option: ModelOption) -> Llm:
            return build_llm(client, option.model, option.reasoning_effort)

        make_llm = real_llm
    problems = check(make_llm)
    for problem in problems:
        print(f"::error::{problem}")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
