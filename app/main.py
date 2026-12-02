"""App factory. Every route lives under /v2 so the service can later sit behind Firebase Hosting
at skillup-3fc42.web.app/v2 without URL changes (ADR-0011)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path

from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from openai import AsyncOpenAI

from app.core.config import Settings, load_settings
from app.core.logging import configure_logging
from app.core.mcp import ServerLike
from app.mcp_servers import REGISTRY
from app.modules.chat.api import ChatService, build_router
from app.modules.chat.config import AgentConfig, ConfigError, load_agent_config
from app.modules.chat.llm import Llm, build_llm
from app.modules.chat.prompts import Prompts, load_prompts
from app.modules.chat.ratelimit import RateLimiter

PREFIX = "/v2"
STATIC_DIR = Path(__file__).parent / "static"
NO_STORE = {"Cache-Control": "no-store"}


def create_app(
    settings: Settings | None = None,
    *,
    llm: Llm | None = None,
    agent_config: AgentConfig | None = None,
    prompts: Prompts | None = None,
    servers: Mapping[str, Callable[[], ServerLike]] | None = None,
) -> FastAPI:
    """Build the app. Fails (and so the container fails to start) on invalid agent config.

    `llm` (used for every model option), `agent_config`, `prompts` and `servers` (name ->
    server factory) are for tests;
    production reads them from app/config/agent.yaml, app/prompts/chat/ and app/mcp_servers.
    """
    settings = settings or load_settings()
    # Before any MCP server is built: MCPServer only configures logging if none is set up yet.
    configure_logging()
    config = agent_config or load_agent_config()
    if servers is None:
        unknown = [name for name in config.servers if name not in REGISTRY]
        if unknown:
            raise ConfigError(f"unknown MCP servers in agent config: {unknown}")
        servers = {name: REGISTRY[name] for name in config.servers}
    llms: dict[str, Llm | None] = {option.id: llm for option in config.models}
    if llm is None and settings.openai_api_key:
        client = AsyncOpenAI(api_key=settings.openai_api_key)
        llms = {
            option.id: build_llm(client, option.model, option.reasoning_effort)
            for option in config.models
        }

    # No generated docs in deployed environments: nothing to expose yet, and less to keep public.
    show_docs = settings.environment in ("local", "ci")
    app = FastAPI(
        title="SkillUp v2",
        version=settings.version,
        docs_url=f"{PREFIX}/api/docs" if show_docs else None,
        redoc_url=None,
        openapi_url=f"{PREFIX}/api/openapi.json" if show_docs else None,
    )

    @app.middleware("http")
    async def no_store_under_v2(  # pyright: ignore[reportUnusedFunction]
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        # API answers and pages are per request; never let a browser or CDN cache them, errors
        # included (REQ-001 AC-12, ADR-0011).
        response = await call_next(request)
        if request.url.path.startswith(PREFIX):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    router = APIRouter(prefix=PREFIX)

    # Not /healthz: Cloud Run's front end intercepts that exact path (ADR-0011).
    @router.get("/healthz")
    def healthz() -> dict[str, str]:  # pyright: ignore[reportUnusedFunction]
        return {"status": "ok", "version": settings.version}

    @router.get("/readyz")
    def readyz() -> dict[str, str]:  # pyright: ignore[reportUnusedFunction]
        # No external checks yet. BigQuery is checked here once REQ-002 adds it.
        return {"status": "ready"}

    @router.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:  # pyright: ignore[reportUnusedFunction]
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        return HTMLResponse(html, headers=NO_STORE)

    app.include_router(router)
    # The page's two libraries (Markdown and its sanitizer), served by v2 itself so the page never
    # loads anything from elsewhere (REQ-001 AC-14, REQ-007).
    app.mount(f"{PREFIX}/vendor", StaticFiles(directory=STATIC_DIR / "vendor"), name="vendor")
    app.include_router(
        build_router(
            ChatService(
                llms=llms,
                config=config,
                prompts=prompts or load_prompts(),
                servers=servers,
                rate_limiter=RateLimiter(config.runs_per_hour_per_ip),
            )
        )
    )

    # Visitors to the bare run.app URL land on v2. Behind Firebase Hosting (phase 2) only /v2
    # paths reach this service, so this redirect never shadows v1's pages.
    @app.get("/", include_in_schema=False)
    def root() -> RedirectResponse:  # pyright: ignore[reportUnusedFunction]
        return RedirectResponse(f"{PREFIX}/", status_code=307)

    return app


app = create_app()
