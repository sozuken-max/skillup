"""The jobs_bq MCP server (REQ-002, ADR-0008): one tool, `run_readonly_sql`, and the table's
schema as a resource. Every rule is enforced here, in code the model can't see or change.

One server instance serves one chat run, so its byte budget is per run (AC-7).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import anyio.to_thread
import mcp_types as types
from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel import Server

from app.mcp_servers.jobs_bq.checker import SqlRejected, check_sql
from app.mcp_servers.jobs_bq.runner import QueryError, QueryResult, QueryRunner
from app.mcp_servers.jobs_bq.settings import JobsBqSettings

TOOL = "run_readonly_sql"
SCHEMA_URI = "jobs://schema"
NOTES_PATH = Path(__file__).with_name("column_notes.md")
TRUNCATED = "... [truncated]"


def tool_definition(settings: JobsBqSettings) -> types.Tool:
    return types.Tool(
        name=TOOL,
        description=(
            f"Run one read-only BigQuery SELECT on `{settings.table}` and get the rows back as "
            "JSON. Name the columns you need (no SELECT *). Results are capped at "
            f"{settings.max_rows_returned} rows; aggregate in SQL instead of reading raw rows. "
            "If a query is rejected or fails, read the error, fix the query and try again."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "sql": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": settings.max_sql_chars,
                    "description": "One BigQuery Standard SQL SELECT statement.",
                }
            },
            "required": ["sql"],
            "additionalProperties": False,
        },
    )


def build_server(runner: QueryRunner, settings: JobsBqSettings) -> Server[Any]:
    spent = 0  # bytes billed in this session (one chat run)

    async def list_tools(
        ctx: ServerRequestContext[Any], params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        return types.ListToolsResult(tools=[tool_definition(settings)])

    async def call_tool(
        ctx: ServerRequestContext[Any], params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        nonlocal spent
        if params.name != TOOL:
            return _failure("rejected", f"Unknown tool {params.name!r}.", None)
        arguments = dict(params.arguments or {})
        sql = arguments.get("sql")
        if set(arguments) != {"sql"} or not isinstance(sql, str):
            return _failure("rejected", "The tool takes exactly one argument, `sql`.", None)
        if not 1 <= len(sql) <= settings.max_sql_chars:
            return _failure(
                "rejected", f"`sql` must be 1 to {settings.max_sql_chars} characters.", None
            )
        try:
            checked = check_sql(sql, settings.table)
        except SqlRejected as error:
            return _failure("rejected", str(error), sql)
        if spent >= settings.max_bytes_per_run:
            return _failure(
                "run_budget_spent",
                "This conversation turn has used its data budget. Answer with what you have.",
                checked,
            )
        try:
            estimate = await anyio.to_thread.run_sync(runner.dry_run, checked)
            if estimate > settings.max_bytes_per_query:
                return _failure(
                    "too_expensive",
                    f"The query would scan about {estimate / 1024**3:.1f} GB, over the "
                    f"{settings.max_bytes_per_query / 1024**3:.0f} GB limit. Filter more or "
                    "select fewer columns.",
                    checked,
                )
            result = await anyio.to_thread.run_sync(
                runner.run,
                checked,
                settings.max_bytes_per_query,
                settings.timeout_seconds,
                settings.max_rows_read,
            )
        except QueryError as error:
            return _failure(error.category, str(error), checked)
        spent += result.bytes_billed
        return types.CallToolResult(
            content=[types.TextContent(text=shape_result(result, settings))],
            structured_content={"display": {"sql": checked, "row_count": result.total_rows}},
        )

    async def list_resources(
        ctx: ServerRequestContext[Any], params: types.PaginatedRequestParams | None
    ) -> types.ListResourcesResult:
        return types.ListResourcesResult(
            resources=[
                types.Resource(
                    name="Jobs table schema",
                    uri=SCHEMA_URI,
                    description="Columns of the jobs table and how to query them.",
                    mime_type="text/markdown",
                )
            ]
        )

    async def read_resource(
        ctx: ServerRequestContext[Any], params: types.ReadResourceRequestParams
    ) -> types.ReadResourceResult:
        if str(params.uri) != SCHEMA_URI:
            raise ValueError(f"Unknown resource {params.uri}")
        columns = await anyio.to_thread.run_sync(runner.columns)
        contents: list[types.TextResourceContents | types.BlobResourceContents] = [
            types.TextResourceContents(
                uri=SCHEMA_URI, mime_type="text/markdown", text=schema_text(settings, columns)
            )
        ]
        return types.ReadResourceResult(contents=contents)

    return Server(
        "jobs_bq",
        on_list_tools=list_tools,
        on_call_tool=call_tool,
        on_list_resources=list_resources,
        on_read_resource=read_resource,
    )


def schema_text(settings: JobsBqSettings, columns: list[tuple[str, str]]) -> str:
    table = f"`{settings.table}`"
    notes = NOTES_PATH.read_text(encoding="utf-8").replace("{table}", table)
    listed = "\n".join(f"- {name} ({kind})" for name, kind in columns)
    return (
        f"# Jobs data\nQuery the jobs table as {table} with `{TOOL}`. It is the only table "
        f"you can read.\n\n## Columns\n{listed}\n\n{notes.strip()}"
    )


def shape_result(result: QueryResult, settings: JobsBqSettings) -> str:
    """Rows for the model: at most N rows and M characters, long strings cut (AC-8)."""
    rows = [
        {key: _cut(value, settings.max_value_chars) for key, value in row.items()}
        for row in result.rows[: settings.max_rows_returned]
    ]
    payload: dict[str, Any] = {
        "row_count": result.total_rows,
        "rows_returned": len(rows),
        "bytes_billed": result.bytes_billed,
        "rows": rows,
    }
    text = json.dumps(payload, default=str)
    while len(text) > settings.max_result_chars and payload["rows"]:
        payload["rows"] = payload["rows"][:-1]
        payload["rows_returned"] = len(payload["rows"])
        payload["truncated"] = True
        text = json.dumps(payload, default=str)
    if len(rows) < result.total_rows:
        payload["truncated"] = True
        text = json.dumps(payload, default=str)
    return text


def _cut(value: Any, limit: int) -> Any:
    if isinstance(value, str) and len(value) > limit:
        return value[:limit] + TRUNCATED
    return value


def _failure(category: str, message: str, sql: str | None) -> types.CallToolResult:
    # The model gets the full message to fix its query; the browser gets only the category.
    return types.CallToolResult(
        content=[types.TextContent(text=f"{category}: {message}")],
        structured_content={"display": {"sql": sql, "row_count": None, "error_category": category}},
        is_error=True,
    )
