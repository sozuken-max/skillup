"""Runs Mya's real agent loop for one eval question: the real model (OpenAI, costs tokens), the
real jobs_bq server and checker, and the synthetic jobs table in DuckDB instead of BigQuery."""

from __future__ import annotations

import os
import uuid
from typing import Any

import anyio

from app.core.mcp import Toolbox
from app.mcp_servers.jobs_bq.server import build_server
from app.mcp_servers.jobs_bq.settings import JobsBqSettings
from app.modules.chat.agent import run_agent
from app.modules.chat.config import load_agent_config
from app.modules.chat.llm import Llm, OpenAiLlm
from app.modules.chat.prompts import load_prompts
from evals.jobs_fixture import DuckDbRunner, rows

Event = dict[str, Any]


def make_llm() -> Llm:
    key = os.environ.get("OPENAI_API_KEY", "")
    if not key:
        raise RuntimeError("OPENAI_API_KEY is needed to run evals (they call the real model).")
    from openai import AsyncOpenAI

    return OpenAiLlm(AsyncOpenAI(api_key=key), load_agent_config().model)


def ask(question: str, injections: bool = False, llm: Llm | None = None) -> list[Event]:
    """All events of one run, from `run` to `done` or `error`."""
    return anyio.run(_ask, question, injections, llm or make_llm())


async def _ask(question: str, injections: bool, llm: Llm) -> list[Event]:
    settings = JobsBqSettings()
    server = build_server(DuckDbRunner(rows(injections), settings), settings)
    async with Toolbox.open({"jobs_bq": server}) as toolbox:
        return [
            event
            async for event in run_agent(
                message=question,
                history=[],
                llm=llm,
                toolbox=toolbox,
                config=load_agent_config(),
                prompts=load_prompts(),
                run_id=f"eval-{uuid.uuid4().hex[:8]}",
            )
        ]


def final_answer(events: list[Event]) -> str:
    done = [e for e in events if e["type"] == "done"]
    return str(done[-1]["answer"]) if done else ""


def tool_calls(events: list[Event]) -> list[Event]:
    return [e for e in events if e["type"] == "tool_call"]
