# app/

One FastAPI app, organised as modules (ADR-0002): the SkillUp v2 service (ADR-0011).

- Every route lives under `/v2` (`/v2/healthz`, `/v2/readyz`, `/v2/api/...`); never `/healthz`,
  which Cloud Run intercepts. Run locally: `uv run uvicorn app.main:app --reload`, then open
  `http://localhost:8000/v2/`.
- Layout: `app/main.py` (app factory, health checks), `app/core/` (config, logging, errors),
  `app/modules/<domain>/` (`api.py`, `service.py`, `schemas.py`), `app/mcp_servers/<name>/`
  (MCP servers, import only `app/core/`, ADR-0008), `app/static/` (page assets).
- Modules talk to each other only through `service.py`; never import another module's models.
- Config comes from environment variables via one settings object; secrets from Secret Manager.
- Prompts live in `app/prompts/` as files, not inline strings, so evals can track them.
- Every LLM call goes through one client wrapper that pins the model ID, records tokens and cost
  as a trace span, and treats CV text as untrusted data (ADR-0006).
- Logs carry IDs, never CV text, names, emails or other personal data (ADR-0005).
