"""App factory. Every route lives under /v2 so the service can later sit behind Firebase Hosting
at skillup-3fc42.web.app/v2 without URL changes (ADR-0011)."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, FastAPI, Response
from fastapi.responses import HTMLResponse, RedirectResponse

from app.core.config import Settings, load_settings
from app.core.logging import configure_logging

PREFIX = "/v2"
STATIC_DIR = Path(__file__).parent / "static"
NO_STORE = {"Cache-Control": "no-store"}


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    configure_logging()
    # No generated docs in deployed environments: nothing to expose yet, and less to keep public.
    show_docs = settings.environment in ("local", "ci")
    app = FastAPI(
        title="SkillUp v2",
        version=settings.version,
        docs_url=f"{PREFIX}/api/docs" if show_docs else None,
        redoc_url=None,
        openapi_url=f"{PREFIX}/api/openapi.json" if show_docs else None,
    )
    router = APIRouter(prefix=PREFIX)

    # Not /healthz: Cloud Run's front end intercepts that exact path (ADR-0011).
    @router.get("/healthz")
    def healthz(response: Response) -> dict[str, str]:
        response.headers.update(NO_STORE)
        return {"status": "ok", "version": settings.version}

    @router.get("/readyz")
    def readyz(response: Response) -> dict[str, str]:
        # No dependencies yet. Checks for BigQuery and OpenAI are added with REQ-001/REQ-002.
        response.headers.update(NO_STORE)
        return {"status": "ready"}

    @router.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        return HTMLResponse(html, headers=NO_STORE)

    app.include_router(router)

    # Visitors to the bare run.app URL land on v2. Behind Firebase Hosting (phase 2) only /v2
    # paths reach this service, so this redirect never shadows v1's pages.
    @app.get("/", include_in_schema=False)
    def root() -> RedirectResponse:
        return RedirectResponse(f"{PREFIX}/", status_code=307)

    return app


app = create_app()
