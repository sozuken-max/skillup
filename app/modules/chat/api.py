"""POST /v2/api/chat: streams a run as newline-delimited JSON events (REQ-001)."""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from app.core.mcp import ServerLike, Toolbox
from app.modules.chat.agent import GENERIC_ERROR, run_agent
from app.modules.chat.config import AgentConfig
from app.modules.chat.llm import Llm
from app.modules.chat.prompts import Prompts
from app.modules.chat.ratelimit import RateLimiter, client_ip
from app.modules.chat.schemas import ChatRequest

logger = logging.getLogger(__name__)

NO_STORE = {"Cache-Control": "no-store"}


@dataclass(frozen=True)
class ChatService:
    llm: Llm | None
    config: AgentConfig
    prompts: Prompts
    # Factories: each run gets fresh server instances, so per-run limits start at zero.
    servers: Mapping[str, Callable[[], ServerLike]]
    rate_limiter: RateLimiter


def build_router(service: ChatService) -> APIRouter:
    router = APIRouter(prefix="/v2/api")

    @router.post("/chat")
    async def chat(body: ChatRequest, request: Request) -> Response:  # pyright: ignore[reportUnusedFunction]
        if not service.rate_limiter.allow(client_ip(request)):
            return JSONResponse(
                {"detail": "Too many messages. Please wait and try again."},
                status_code=429,
                headers=NO_STORE,
            )
        run_id = uuid.uuid4().hex
        return StreamingResponse(
            _stream(service, body, run_id),
            media_type="application/x-ndjson",
            headers={**NO_STORE, "X-Accel-Buffering": "no"},
        )

    return router


async def _stream(service: ChatService, body: ChatRequest, run_id: str) -> AsyncIterator[str]:
    try:
        servers = {name: create() for name, create in service.servers.items()}
        async with Toolbox.open(servers) as toolbox:
            async for event in run_agent(
                message=body.message,
                history=body.recent_history(),
                llm=service.llm,
                toolbox=toolbox,
                config=service.config,
                prompts=service.prompts,
                run_id=run_id,
            ):
                yield json.dumps(event) + "\n"
    except Exception as error:  # MCP servers failed to start: nothing was streamed but `run`
        logger.error("run_failed", extra={"run_id": run_id, "error_type": type(error).__name__})
        yield json.dumps({"type": "error", "message": GENERIC_ERROR, "run_id": run_id}) + "\n"
