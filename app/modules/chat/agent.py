"""The reasoning loop (REQ-001, ADR-0008).

Ask the model; if it wants tools, run them through the MCP toolbox, give it the results as data
and ask again; stop when it answers or a limit is reached. Every step is yielded as an event for
the browser, and answer text as it is written (`answer_delta`, REQ-005). Logs carry IDs and
counts only, never message or answer text (ADR-0005).
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any, cast

from app.core.mcp import Toolbox, ToolOutcome
from app.modules.chat.config import AgentConfig, Limits, ModelOption
from app.modules.chat.llm import Llm, LlmReply, TextDelta, ToolCall
from app.modules.chat.prompts import Prompts

logger = logging.getLogger(__name__)

GENERIC_ERROR = "Sorry, something went wrong on our side. Please try again."

Event = dict[str, Any]


class _LimitReached(Exception):
    def __init__(self, limit: str) -> None:
        self.limit = limit


@dataclass
class _Usage:
    llm_calls: int = 0
    tool_calls: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0


async def run_agent(
    *,
    message: str,
    history: list[dict[str, str]],
    llm: Llm | None,
    toolbox: Toolbox,
    config: AgentConfig,
    prompts: Prompts,
    run_id: str,
    clock: Callable[[], float] = time.monotonic,
    option: ModelOption | None = None,
) -> AsyncIterator[Event]:
    option = option or config.default_option
    yield {"type": "run", "run_id": run_id, "model": option.id}
    try:
        if llm is None:
            raise RuntimeError("no LLM client: OPENAI_API_KEY is not set")
        loop = _loop(message, history, llm, toolbox, config, option, prompts, run_id, clock)
        async for event in loop:
            yield event
    except _LimitReached as limit:
        logger.info("run_limit", extra={"run_id": run_id, "limit": limit.limit})
        yield _done(run_id, prompts.limit_reached, f"limit_{limit.limit}")
    except Exception as error:
        logger.error("run_failed", extra={"run_id": run_id, **error_details(error)})
        yield {"type": "error", "message": GENERIC_ERROR, "run_id": run_id}


def error_details(error: Exception) -> dict[str, object]:
    """What a failure log may say: the exception type and, for API errors (e.g. OpenAI's), the
    HTTP status and the API's error code, type and parameter name. These are fixed labels; the
    error message is never logged, because it can echo request content or credentials."""
    details: dict[str, object] = {"error_type": type(error).__name__}
    status = getattr(error, "status_code", None)
    if isinstance(status, int):
        details["status_code"] = status
    for attribute in ("code", "type", "param"):  # LlmStreamFailed carries `code` too
        value = getattr(error, attribute, None)
        if isinstance(value, str) and value:
            details[f"api_{attribute}"] = value[:80]
    return details


async def _loop(
    message: str,
    history: list[dict[str, str]],
    llm: Llm,
    toolbox: Toolbox,
    config: AgentConfig,
    option: ModelOption,
    prompts: Prompts,
    run_id: str,
    clock: Callable[[], float],
) -> AsyncIterator[Event]:
    limits = config.limits
    started = clock()
    usage = _Usage()
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": _system_prompt(prompts, toolbox)},
        *history,
        {"role": "user", "content": message},
    ]
    tools = toolbox.llm_tools()

    def remaining() -> float:
        left = limits.run_seconds - (clock() - started)
        if left <= 0:
            raise _LimitReached("run_seconds")
        return left

    while True:
        if usage.llm_calls >= limits.llm_calls:
            raise _LimitReached("llm_calls")
        if usage.total_tokens >= limits.total_tokens:
            raise _LimitReached("total_tokens")
        if usage.cost_usd >= limits.cost_usd:
            raise _LimitReached("cost_usd")

        call_started = time.monotonic()
        reply: LlmReply | None = None
        try:
            async with asyncio.timeout(remaining()):
                # Answer text is passed on piece by piece as the model writes it (REQ-005).
                async for item in llm.stream(messages, tools, option.max_output_tokens):
                    if isinstance(item, TextDelta):
                        yield {"type": "answer_delta", "text": item.text}
                    else:
                        reply = item
        except TimeoutError:
            raise _LimitReached("run_seconds") from None
        if reply is None:
            raise RuntimeError("the model stream ended without a reply")
        cost = config.cost_usd(
            option.model, reply.input_tokens, reply.output_tokens, reply.cached_input_tokens
        )
        usage.llm_calls += 1
        usage.total_tokens += reply.input_tokens + reply.output_tokens
        usage.cost_usd += cost
        logger.info(
            "llm_call",
            extra={
                "run_id": run_id,
                "model": llm.model,
                "option": option.id,
                "reasoning_effort": option.reasoning_effort,
                "input_tokens": reply.input_tokens,
                "cached_input_tokens": reply.cached_input_tokens,
                "output_tokens": reply.output_tokens,
                "reasoning_tokens": reply.reasoning_tokens,
                "latency_ms": round((time.monotonic() - call_started) * 1000),
                "cost_usd": cost,
            },
        )

        if not reply.tool_calls:
            yield _done(run_id, reply.text, "answered")
            return

        messages.append(
            {
                "role": "assistant",
                "content": reply.text or None,
                "tool_calls": [
                    {
                        "id": call.id,
                        "type": "function",
                        "function": {"name": call.name, "arguments": call.arguments},
                    }
                    for call in reply.tool_calls
                ],
            }
        )
        for call in reply.tool_calls:
            if usage.tool_calls >= limits.tool_calls:
                raise _LimitReached("tool_calls")
            time_left = remaining()
            usage.tool_calls += 1
            arguments = _parse_arguments(call)
            shown = arguments if arguments is not None else call.arguments
            yield {"type": "tool_call", "tool": call.name, "arguments": shown}
            outcome = await _call_tool(toolbox, call, arguments, time_left, limits)
            yield _tool_result_event(call.name, outcome)
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call.id,
                    "content": prompts.wrap_tool_result(call.name, outcome.content),
                }
            )


def _system_prompt(prompts: Prompts, toolbox: Toolbox) -> str:
    """Mya's instructions plus what the MCP servers say about their data (e.g. the schema)."""
    return f"{prompts.system}\n\n{toolbox.context}" if toolbox.context else prompts.system


def _tool_result_event(tool: str, outcome: ToolOutcome) -> Event:
    event: Event = {"type": "tool_result", "tool": tool, "error": outcome.is_error}
    if outcome.display is None:
        event["content"] = outcome.content
    else:
        # The server chose what the browser sees (e.g. SQL and row count, never raw errors).
        event.update({k: v for k, v in outcome.display.items() if k not in event})
    return event


def _parse_arguments(call: ToolCall) -> dict[str, Any] | None:
    try:
        parsed = json.loads(call.arguments or "{}")
    except json.JSONDecodeError:
        return None
    return cast(dict[str, Any], parsed) if isinstance(parsed, dict) else None


async def _call_tool(
    toolbox: Toolbox,
    call: ToolCall,
    arguments: dict[str, Any] | None,
    time_left: float,
    limits: Limits,
) -> ToolOutcome:
    if arguments is None:
        return ToolOutcome("Tool arguments must be a JSON object.", is_error=True)
    timeout = min(limits.tool_timeout_seconds, time_left)
    try:
        async with asyncio.timeout(timeout):
            return await toolbox.call(call.name, arguments)
    except TimeoutError:
        if timeout < limits.tool_timeout_seconds:
            raise _LimitReached("run_seconds") from None
        return ToolOutcome(f"The tool took longer than {timeout:g} seconds.", is_error=True)


def _done(run_id: str, answer: str, end_reason: str) -> Event:
    return {"type": "done", "run_id": run_id, "answer": answer, "end_reason": end_reason}
