"""REQ-002: the jobs_bq MCP server and its BigQuery runner (fake runners and clients; no
BigQuery, no live LLM)."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest
from google.api_core import exceptions as gexc
from mcp import Client
from mcp_types import CallToolResult, TextContent, TextResourceContents

from app.mcp_servers import REGISTRY, jobs_bq
from app.mcp_servers.jobs_bq.runner import BigQueryRunner, QueryError, QueryResult
from app.mcp_servers.jobs_bq.server import TOOL, build_server
from app.mcp_servers.jobs_bq.settings import GB, JobsBqSettings
from tests.app.conftest import FakeLlm, answer, call_tools
from tests.app.test_chat_agent import run

pytestmark = pytest.mark.anyio

SETTINGS = JobsBqSettings()
T = f"`{SETTINGS.table}`"
GOOD_SQL = f"SELECT title FROM {T} LIMIT 5"


class FakeRunner:
    """Records calls; returns scripted estimates, results or errors."""

    def __init__(
        self,
        rows: list[dict[str, Any]] | None = None,
        estimate: int = 10_000,
        billed: int = 10_000,
        error: QueryError | None = None,
        total_rows: int | None = None,
    ) -> None:
        self.rows = rows if rows is not None else [{"title": "Data Analyst"}]
        self.estimate = estimate
        self.billed = billed
        self.error = error
        self.total_rows = total_rows
        self.calls: list[tuple[Any, ...]] = []

    def columns(self) -> list[tuple[str, str]]:
        self.calls.append(("columns",))
        return [("uuid", "STRING"), ("title", "STRING"), ("salary_min", "INTEGER")]

    def dry_run(self, sql: str) -> int:
        self.calls.append(("dry_run", sql))
        return self.estimate

    def run(self, sql: str, max_bytes: int, timeout: float, max_rows: int) -> QueryResult:
        self.calls.append(("run", sql, max_bytes, timeout, max_rows))
        if self.error:
            raise self.error
        rows = self.rows[:max_rows]
        total = self.total_rows if self.total_rows is not None else len(self.rows)
        return QueryResult(rows=rows, total_rows=total, bytes_billed=self.billed)

    def kinds(self) -> list[str]:
        return [call[0] for call in self.calls if call[0] != "columns"]


async def call(
    runner: FakeRunner, arguments: dict[str, Any], settings: JobsBqSettings = SETTINGS
) -> CallToolResult:
    async with Client(build_server(runner, settings), mode="legacy") as client:
        return await client.call_tool(TOOL, arguments)


def text_of(result: CallToolResult) -> str:
    block = result.content[0]
    assert isinstance(block, TextContent)
    return block.text


# --- AC-1: one tool, sql only, limits from settings ------------------------------------------


@pytest.mark.req("REQ-002.AC-1")
async def test_one_tool_taking_only_sql() -> None:
    async with Client(build_server(FakeRunner(), SETTINGS), mode="legacy") as client:
        tools = (await client.list_tools()).tools
    assert [t.name for t in tools] == ["run_readonly_sql"]
    schema = tools[0].input_schema
    assert schema["required"] == ["sql"]
    assert schema["additionalProperties"] is False
    assert set(schema["properties"]) == {"sql"}
    assert (schema["properties"]["sql"]["minLength"], schema["properties"]["sql"]["maxLength"]) == (
        1,
        10_000,
    )


@pytest.mark.req("REQ-002.AC-1")
@pytest.mark.parametrize(
    "arguments",
    [
        {"sql": GOOD_SQL, "max_bytes": 10**15},
        {"sql": GOOD_SQL, "limit": 100000},
        {"query": GOOD_SQL},
        {},
        {"sql": 42},
        {"sql": ""},
        {"sql": "SELECT title FROM " + T + " " + "x" * 10_000},
    ],
)
async def test_other_or_bad_arguments_are_rejected_without_bigquery(
    arguments: dict[str, Any],
) -> None:
    runner = FakeRunner()
    result = await call(runner, arguments)
    assert result.is_error
    assert runner.kinds() == []


@pytest.mark.req("REQ-002.AC-1")
async def test_limits_come_from_server_settings() -> None:
    runner = FakeRunner(rows=[{"title": f"Job {i}"} for i in range(10)])
    settings = JobsBqSettings(max_rows_returned=3, max_rows_read=7)
    result = await call(runner, {"sql": GOOD_SQL}, settings)
    payload = json.loads(text_of(result))
    assert payload["rows_returned"] == 3
    assert runner.calls[-1][4] == 7


async def test_unknown_tool_name_is_rejected() -> None:
    async with Client(build_server(FakeRunner(), SETTINGS), mode="legacy") as client:
        result = await client.call_tool("drop_everything", {})
    assert result.is_error


# --- AC-2: schema resource, cached, in the system prompt --------------------------------------


@pytest.mark.req("REQ-002.AC-2")
async def test_schema_resource_lists_columns_and_notes() -> None:
    async with Client(build_server(FakeRunner(), SETTINGS), mode="legacy") as client:
        resources = (await client.list_resources()).resources
        assert [str(r.uri) for r in resources] == ["jobs://schema"]
        read = await client.read_resource("jobs://schema")
    content = read.contents[0]
    assert isinstance(content, TextResourceContents)
    text = content.text
    assert SETTINGS.table in text
    assert "- title (STRING)" in text
    assert "COUNT(DISTINCT uuid)" in text  # from column_notes.md
    assert "{table}" not in text


@pytest.mark.req("REQ-002.AC-2")
async def test_schema_is_in_the_system_prompt_of_every_run() -> None:
    llm = FakeLlm([answer("hi"), answer("again")])
    servers = {"jobs_bq": build_server(FakeRunner(), SETTINGS)}
    await run(llm, servers)
    await run(llm, {"jobs_bq": build_server(FakeRunner(), SETTINGS)})
    for request in llm.calls:
        system = request[0]["content"]
        assert "- salary_min (INTEGER)" in system
        assert SETTINGS.table in system


@pytest.mark.req("REQ-002.AC-2")
def test_bigquery_columns_are_cached_for_an_hour() -> None:
    now = [0.0]
    client = FakeBigQueryClient()
    runner = BigQueryRunner(SETTINGS, client_factory=lambda _: client, clock=lambda: now[0])
    assert runner.columns() == [("uuid", "STRING"), ("title", "STRING")]
    now[0] = 3_599
    runner.columns()
    assert client.get_table_calls == 1
    now[0] = 3_600
    runner.columns()
    assert client.get_table_calls == 2


# --- AC-5 / AC-6: dry run first, byte cap and timeout on every real query ----------------------


@pytest.mark.req("REQ-002.AC-5")
async def test_dry_run_comes_first_and_expensive_queries_never_run() -> None:
    runner = FakeRunner(estimate=SETTINGS.max_bytes_per_query + 1)
    result = await call(runner, {"sql": GOOD_SQL})
    assert result.is_error
    assert "too_expensive" in text_of(result)
    assert runner.kinds() == ["dry_run"]


@pytest.mark.req("REQ-002.AC-5")
async def test_affordable_queries_run_after_the_dry_run() -> None:
    runner = FakeRunner(estimate=SETTINGS.max_bytes_per_query)
    result = await call(runner, {"sql": GOOD_SQL})
    assert not result.is_error
    assert runner.kinds() == ["dry_run", "run"]


@pytest.mark.req("REQ-002.AC-6")
async def test_server_passes_the_byte_cap_and_timeout() -> None:
    runner = FakeRunner()
    await call(runner, {"sql": GOOD_SQL})
    _, sql, max_bytes, timeout, max_rows = runner.calls[-1]
    assert (max_bytes, timeout, max_rows) == (1 * GB, 20, 200)
    assert sql == f"SELECT title FROM {T} LIMIT 5"  # the checked, regenerated SQL


@pytest.mark.req("REQ-002.AC-6")
def test_bigquery_runner_sets_maximum_bytes_billed_and_timeout() -> None:
    client = FakeBigQueryClient()
    runner = BigQueryRunner(SETTINGS, client_factory=lambda _: client)
    result = runner.run(GOOD_SQL, max_bytes=1 * GB, timeout=20, max_rows=200)
    config = client.configs[-1]
    assert config.maximum_bytes_billed == 1 * GB
    assert int(config.job_timeout_ms) == 20_000  # the library stores it as a string
    assert client.job.result_args == {"timeout": 20, "max_results": 200}
    assert result == QueryResult(rows=[{"title": "Data Analyst"}], total_rows=1, bytes_billed=123)


def test_bigquery_runner_dry_run_returns_the_estimate() -> None:
    client = FakeBigQueryClient()
    runner = BigQueryRunner(SETTINGS, client_factory=lambda _: client)
    assert runner.dry_run(GOOD_SQL) == 456
    assert client.configs[-1].dry_run is True


# --- AC-7: per-run byte budget -----------------------------------------------------------------


@pytest.mark.req("REQ-002.AC-7")
async def test_run_budget_stops_queries_once_spent_and_resets_per_run() -> None:
    runner = FakeRunner(billed=2 * GB)
    server = build_server(runner, SETTINGS)  # one server = one chat run
    async with Client(server, mode="legacy") as client:
        first = await client.call_tool(TOOL, {"sql": GOOD_SQL})
        second = await client.call_tool(TOOL, {"sql": GOOD_SQL})
        third = await client.call_tool(TOOL, {"sql": GOOD_SQL})
    assert not first.is_error
    assert not second.is_error  # 2 GB spent < 3 GB before it ran
    assert third.is_error
    assert "run_budget_spent" in text_of(third)
    assert runner.kinds() == ["dry_run", "run", "dry_run", "run"]
    fresh = await call(runner, {"sql": GOOD_SQL})  # the next run gets a new server
    assert not fresh.is_error


# --- AC-8: result size --------------------------------------------------------------------------


@pytest.mark.req("REQ-002.AC-8")
async def test_results_are_capped_in_rows_characters_and_values() -> None:
    rows = [{"title": f"Job {i}", "description": "d" * 1000} for i in range(200)]
    runner = FakeRunner(rows=rows, total_rows=5000, billed=777)
    result = await call(runner, {"sql": GOOD_SQL})
    text = text_of(result)
    payload = json.loads(text)
    assert len(text) <= 8_000
    assert len(payload["rows"]) <= 50
    assert payload["row_count"] == 5000
    assert payload["bytes_billed"] == 777
    assert payload["truncated"] is True
    cut = payload["rows"][0]["description"]
    assert cut == "d" * 300 + "... [truncated]"
    assert runner.calls[-1][4] == 200


@pytest.mark.req("REQ-002.AC-8")
async def test_small_results_are_returned_whole() -> None:
    rows = [{"title": f"Job {i}", "n": i} for i in range(5)]
    result = await call(FakeRunner(rows=rows), {"sql": GOOD_SQL})
    payload = json.loads(text_of(result))
    assert payload["rows"] == rows
    assert "truncated" not in payload


# --- AC-9: errors go to the model in full, to the browser as a category only -------------------


@pytest.mark.req("REQ-002.AC-9")
@pytest.mark.parametrize(
    ("runner", "sql", "category"),
    [
        (FakeRunner(), f"SELECT * FROM {T}", "rejected"),
        (FakeRunner(estimate=5 * GB), GOOD_SQL, "too_expensive"),
        (FakeRunner(error=QueryError("timeout", "took too long")), GOOD_SQL, "timeout"),
        (
            FakeRunner(error=QueryError("daily_quota_reached", "quota used up")),
            GOOD_SQL,
            "daily_quota_reached",
        ),
        (
            FakeRunner(error=QueryError("bigquery_error", "Unrecognized name: salry")),
            GOOD_SQL,
            "bigquery_error",
        ),
    ],
)
async def test_failures_reach_the_model_and_the_run_continues(
    runner: FakeRunner, sql: str, category: str
) -> None:
    llm = FakeLlm(
        [call_tools(("jobs_bq__run_readonly_sql", json.dumps({"sql": sql}))), answer("Sorry.")]
    )
    events = await run(llm, {"jobs_bq": build_server(runner, SETTINGS)})
    # The model saw the category and the details, so it can fix the query.
    tool_message = llm.calls[1][-1]["content"]
    assert f"{category}:" in tool_message
    # The browser sees the SQL and the category only, never the details.
    result = next(e for e in events if e["type"] == "tool_result")
    assert result["error"] is True
    assert result["error_category"] == category
    assert result["row_count"] is None
    assert "content" not in result
    assert "salry" not in json.dumps(result)
    assert events[-1]["answer"] == "Sorry."


@pytest.mark.req("REQ-002.AC-9")
async def test_success_shows_sql_and_row_count_to_the_browser() -> None:
    llm = FakeLlm(
        [call_tools(("jobs_bq__run_readonly_sql", json.dumps({"sql": GOOD_SQL}))), answer("ok")]
    )
    events = await run(llm, {"jobs_bq": build_server(FakeRunner(total_rows=42), SETTINGS)})
    result = next(e for e in events if e["type"] == "tool_result")
    assert result == {
        "type": "tool_result",
        "tool": "jobs_bq__run_readonly_sql",
        "error": False,
        "sql": f"SELECT title FROM {T} LIMIT 5",
        "row_count": 42,
    }


@pytest.mark.req("REQ-002.AC-9")
@pytest.mark.parametrize(
    ("error", "category"),
    [
        (gexc.BadRequest("x", errors=[{"reason": "bytesBilledLimitExceeded"}]), "too_expensive"),
        (gexc.Forbidden("Quota exceeded: QueryUsagePerDay"), "daily_quota_reached"),
        (gexc.Forbidden("x", errors=[{"reason": "quotaExceeded"}]), "daily_quota_reached"),
        (gexc.DeadlineExceeded("slow"), "timeout"),
        (TimeoutError(), "timeout"),
        (gexc.BadRequest("Unrecognized name: salry at [1:8]"), "bigquery_error"),
    ],
)
def test_bigquery_errors_map_to_categories(error: Exception, category: str) -> None:
    client = FakeBigQueryClient(fail_with=error)
    runner = BigQueryRunner(SETTINGS, client_factory=lambda _: client)
    with pytest.raises(QueryError) as caught:
        runner.run(GOOD_SQL, max_bytes=GB, timeout=20, max_rows=200)
    assert caught.value.category == category
    if category == "timeout":
        assert client.job.cancelled
    with pytest.raises(QueryError):
        BigQueryRunner(SETTINGS, client_factory=lambda _: FakeBigQueryClient(error)).dry_run("x")


# --- Registry and settings -----------------------------------------------------------------------


async def test_registry_builds_a_fresh_server_without_touching_bigquery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(jobs_bq, "_runner", None)
    first, second = REGISTRY["jobs_bq"](), REGISTRY["jobs_bq"]()
    assert first is not second
    assert jobs_bq._runner is not None  # pyright: ignore[reportPrivateUsage]
    assert jobs_bq._runner._client is None  # pyright: ignore[reportPrivateUsage]


def test_jobs_table_can_be_set_per_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JOBS_TABLE", "proj.ds.tbl")
    assert JobsBqSettings.from_env().table == "proj.ds.tbl"
    assert JobsBqSettings.from_env().project == "proj"
    monkeypatch.setenv("JOBS_TABLE", "not-a-table")
    with pytest.raises(ValueError, match="JOBS_TABLE"):
        JobsBqSettings.from_env()


# --- Fake BigQuery client ------------------------------------------------------------------------


class FakeRows(list[Any]):
    total_rows = 1


class FakeJob:
    def __init__(self, fail_with: Exception | None) -> None:
        self.fail_with = fail_with
        self.result_args: dict[str, Any] = {}
        self.cancelled = False
        self.total_bytes_billed = 123
        self.total_bytes_processed = 456

    def result(self, **kwargs: Any) -> FakeRows:
        self.result_args = kwargs
        if self.fail_with is not None:
            raise self.fail_with
        rows = FakeRows()
        rows.append(SimpleNamespace(items=lambda: [("title", "Data Analyst")]))
        return rows

    def cancel(self) -> None:
        self.cancelled = True


class FakeBigQueryClient:
    def __init__(self, fail_with: Exception | None = None) -> None:
        self.fail_with = fail_with
        self.configs: list[Any] = []
        self.get_table_calls = 0
        self.job = FakeJob(fail_with)

    def get_table(self, table: str) -> Any:
        self.get_table_calls += 1
        fields = [SimpleNamespace(name="uuid", field_type="STRING")]
        fields.append(SimpleNamespace(name="title", field_type="STRING"))
        return SimpleNamespace(schema=fields)

    def query(self, sql: str, job_config: Any) -> FakeJob:
        self.configs.append(job_config)
        if job_config.dry_run and self.fail_with is not None:
            raise self.fail_with
        return self.job


class BrokenColumnsRunner(FakeRunner):
    def columns(self) -> list[tuple[str, str]]:
        raise RuntimeError("BigQuery unreachable")


async def test_unreadable_schema_leaves_chat_working(caplog: pytest.LogCaptureFixture) -> None:
    llm = FakeLlm([answer("Hello!")])
    events = await run(llm, {"jobs_bq": build_server(BrokenColumnsRunner(), SETTINGS)})
    assert events[-1]["answer"] == "Hello!"
    assert "## Columns" not in llm.calls[0][0]["content"]
    warnings = [r for r in caplog.records if r.getMessage() == "mcp_resources_unavailable"]
    assert vars(warnings[0])["server"] == "jobs_bq"
