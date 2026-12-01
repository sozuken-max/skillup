"""jobs_bq: read-only SQL over the jobs table in BigQuery (REQ-002)."""

from __future__ import annotations

from typing import Any

from mcp.server.lowlevel import Server

from app.mcp_servers.jobs_bq.runner import BigQueryRunner
from app.mcp_servers.jobs_bq.server import build_server
from app.mcp_servers.jobs_bq.settings import JobsBqSettings

_runner: BigQueryRunner | None = None


def create() -> Server[Any]:
    """A fresh server per chat run (own byte budget), sharing one BigQuery client."""
    global _runner
    settings = JobsBqSettings.from_env()
    if _runner is None:
        _runner = BigQueryRunner(settings)
    return build_server(_runner, settings)
