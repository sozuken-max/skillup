"""MCP servers the agent may use, by name (ADR-0008). Enabled ones are listed in
app/config/agent.yaml under `servers`. Servers import only app.core, never app.modules."""

from __future__ import annotations

from collections.abc import Callable

from mcp.server.mcpserver import MCPServer

# name -> factory. REQ-002 adds "jobs_bq".
REGISTRY: dict[str, Callable[[], MCPServer]] = {}
