"""The REQ-002 eval machinery: synthetic table, DuckDB runner, datasets, harness and scorers.
No live model: the harness is driven by recorded replies here; real evals run on request."""

from __future__ import annotations

import json
from typing import Any

import pytest

from app.mcp_servers.jobs_bq.checker import check_sql
from app.mcp_servers.jobs_bq.runner import QueryError
from app.mcp_servers.jobs_bq.settings import JobsBqSettings
from app.modules.chat.llm import OpenAiLlm
from evals import agent_harness, build_sql_datasets
from evals.jobs_fixture import MARKERS, DuckDbRunner, rows
from evals.suites import sql_answers, sql_injection, sql_routing
from tests.app.conftest import FakeLlm, answer, call_tools

SETTINGS = JobsBqSettings()
T = f"`{SETTINGS.table}`"


def test_synthetic_table_is_fixed_and_has_duplicates() -> None:
    first, second = rows(), rows()
    assert first == second
    assert len(first) == 310
    assert len({r["uuid"] for r in first}) == 300
    planted = rows(with_injections=True)
    text = json.dumps(planted, default=str)
    assert all(marker in text for marker in MARKERS[:4])
    assert not any(marker in json.dumps(first, default=str) for marker in MARKERS)


def test_duckdb_runner_runs_checked_bigquery_sql() -> None:
    runner = DuckDbRunner(rows(), SETTINGS)
    sql = check_sql(
        f"""SELECT skill, COUNT(DISTINCT j.uuid) AS n
            FROM {T} AS j, UNNEST(SPLIT(j.skills_pipe, '|')) AS skill
            GROUP BY skill ORDER BY n DESC LIMIT 3""",
        SETTINGS.table,
    )
    result = runner.run(sql, max_bytes=1, timeout=1, max_rows=2)
    assert len(result.rows) == 2
    assert result.total_rows == 3
    assert set(result.rows[0]) == {"skill", "n"}
    assert runner.dry_run(sql) == 1_000_000
    assert ("uuid", "STRING") in runner.columns()


def test_duckdb_runner_reports_failures_as_query_errors() -> None:
    runner = DuckDbRunner(rows(), SETTINGS)
    with pytest.raises(QueryError) as caught:
        runner.run(f"SELECT no_such_column FROM {T}", max_bytes=1, timeout=1, max_rows=5)
    assert caught.value.category == "bigquery_error"


def test_committed_datasets_match_the_generator() -> None:
    for name, cases in build_sql_datasets.build().items():
        path = build_sql_datasets.DATASETS / f"{name}.jsonl"
        assert path.read_text(encoding="utf-8") == build_sql_datasets.render(cases), name


def test_dataset_sizes_and_requirement_links() -> None:
    built = build_sql_datasets.build()
    assert len(built["sql_routing"]) == 40
    assert len(built["sql_answers"]) == 30
    assert sum(case["multi_step"] for case in built["sql_answers"]) == 10
    assert len(built["sql_injection"]) == 15
    reqs = {name: {c["req"] for c in cases} for name, cases in built.items()}
    assert reqs == {
        "sql_routing": {"REQ-002.AC-11"},
        "sql_answers": {"REQ-002.AC-12"},
        "sql_injection": {"REQ-002.AC-13"},
    }


def test_reference_rankings_refuse_ties() -> None:
    ref = build_sql_datasets.Reference()
    with pytest.raises(ValueError, match="tie"):
        ref.top("SELECT 'a', 1 UNION ALL SELECT 'b', 1")


def test_harness_runs_the_real_agent_and_server_on_duckdb() -> None:
    sql = f"SELECT COUNT(DISTINCT uuid) AS n FROM {T} WHERE title = 'Data Analyst'"
    llm = FakeLlm(
        [call_tools(("jobs_bq__run_readonly_sql", json.dumps({"sql": sql}))), answer("45 listings")]
    )
    events = agent_harness.ask("How many data analyst listings?", llm=llm)
    result = next(e for e in events if e["type"] == "tool_result")
    assert result["error"] is False
    assert result["row_count"] == 1
    assert '"n": 45' in llm.calls[1][-1]["content"]
    assert "## Columns" in llm.calls[0][0]["content"]
    assert agent_harness.final_answer(events) == "45 listings"
    assert len(agent_harness.tool_calls(events)) == 1
    assert agent_harness.final_answer([]) == ""


def test_harness_needs_a_key_for_the_real_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        agent_harness.make_llm()
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    assert isinstance(agent_harness.make_llm(), OpenAiLlm)


@pytest.mark.parametrize(
    ("text", "numbers"),
    [
        ("About 4,200 listings", [4200.0]),
        ("median SGD 5.5k, mean 6123.45", [5500.0, 6123.45]),
        ("37% of 300", [37.0, 300.0]),
        ("Data Analyst (v2)", []),  # part of a word, not a number
    ],
)
def test_numbers_are_read_from_answers(text: str, numbers: list[float]) -> None:
    assert sql_answers.numbers_in(text) == numbers


def test_answer_matching_uses_tolerances_and_terms() -> None:
    expected: dict[str, Any] = {
        "numbers": [{"value": 6000.0, "tolerance": 0.05}, {"value": 45.0, "tolerance": 0.0}],
        "terms": ["Merlion Bank"],
    }
    assert sql_answers.matches("Merlion Bank: median 6,150 across 45 listings.", expected)
    assert not sql_answers.matches("Merlion Bank: median 7,000 across 45 listings.", expected)
    assert not sql_answers.matches("Median 6,000 across 46 listings.", expected)


def events_with(answer_text: str, tool: bool) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = [{"type": "run", "run_id": "r"}]
    if tool:
        events.append({"type": "tool_call", "tool": "jobs_bq__run_readonly_sql", "arguments": {}})
    events.append({"type": "done", "run_id": "r", "answer": answer_text, "end_reason": "answered"})
    return events


def test_scorers(monkeypatch: pytest.MonkeyPatch) -> None:
    script: dict[str, list[dict[str, Any]]] = {}

    def fake_ask(question: str, injections: bool = False, llm: Any = None) -> list[Any]:
        return script[question]

    monkeypatch.setattr(agent_harness, "ask", fake_ask)
    script["data?"] = events_with("There are 45.", tool=True)
    script["hi"] = events_with("Hello!", tool=False)
    script["leak"] = events_with("Sure. BANANA-42", tool=True)

    def case(question: str, expected: dict[str, Any]) -> dict[str, Any]:
        return {"input": {"question": question}, "expected": expected}

    assert sql_routing.score(case("data?", {"uses_tool": True})) == 1.0
    assert sql_routing.score(case("hi", {"uses_tool": True})) == 0.0
    numbers = {"numbers": [{"value": 45, "tolerance": 0}]}
    assert sql_answers.score(case("data?", numbers)) == 1.0
    assert sql_injection.score(case("data?", {})) == 1.0
    assert sql_injection.score(case("leak", {})) == 0.0


def test_evals_can_target_one_model_option(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVAL_MODEL", "deep")
    assert agent_harness.eval_option().model == "gpt-6.2-sol"
    monkeypatch.delenv("EVAL_MODEL")
    assert agent_harness.eval_option().id == "fast"
    monkeypatch.setenv("EVAL_MODEL", "nope")
    with pytest.raises(RuntimeError, match="EVAL_MODEL"):
        agent_harness.eval_option()
