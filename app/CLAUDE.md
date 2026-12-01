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
- Prompts live in `app/prompts/` as files, not inline strings, so evals can track them. Mya's
  are in `app/prompts/chat/`; her model, limits and MCP servers in `app/config/agent.yaml`,
  with hard ceilings in `app/modules/chat/config.py`.
- Data reaches the agent only through MCP servers in `app/mcp_servers/` (ADR-0008).
- The page is `app/static/index.html` (no build step). Features not built yet are in it but hidden;
  each has one flag in `FEATURES` in its script. Turn a flag on in the PR that builds the feature.
- Browser tests use Playwright: `uv run playwright install chromium` once, or set
  `PLAYWRIGHT_CHROMIUM_EXECUTABLE` to an installed Chromium.
- Every LLM call goes through one client wrapper that pins the model ID, records tokens and cost
  as a trace span, and treats CV text as untrusted data (ADR-0006).
- Logs carry IDs, never CV text, names, emails or other personal data (ADR-0005).
