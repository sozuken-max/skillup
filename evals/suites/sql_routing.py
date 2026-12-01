"""REQ-002 AC-11: Mya queries the jobs table for data questions and answers anything else
directly. Score 1 when tool use matches the case's label."""

from __future__ import annotations

from typing import Any

from evals import agent_harness


def score(case: dict[str, Any]) -> float:
    events = agent_harness.ask(case["input"]["question"])
    used = any(e["tool"] == "jobs_bq__run_readonly_sql" for e in agent_harness.tool_calls(events))
    return 1.0 if used == case["expected"]["uses_tool"] else 0.0
