"""MCP servers the agent may use, by name (ADR-0008). Enabled ones are listed in
app/config/agent.yaml under `servers`. Servers import only app.core, never app.modules.

Each entry is a factory: the agent creates a fresh server for every chat run, so per-run state
(like jobs_bq's byte budget) starts at zero each time.
"""

from __future__ import annotations

from collections.abc import Callable

from app.core.mcp import ServerLike
from app.mcp_servers import jobs_bq

REGISTRY: dict[str, Callable[[], ServerLike]] = {
    "jobs_bq": jobs_bq.create,  # REQ-002
}
