"""Limits of the jobs_bq server (REQ-002). Read once at startup; the model can't change them:
the tool takes only `sql`."""

from __future__ import annotations

import os
from dataclasses import dataclass

GB = 1024**3


@dataclass(frozen=True)
class JobsBqSettings:
    # The one table the tool may read, as project.dataset.table.
    table: str = "skillup-506706.databricks_mcf_jobs.mcf_jobs"
    max_sql_chars: int = 10_000
    max_bytes_per_query: int = 1 * GB  # dry-run estimate and maximum_bytes_billed
    max_bytes_per_run: int = 3 * GB  # bytes billed across one MCP session (one chat run)
    timeout_seconds: float = 20
    max_rows_read: int = 200  # rows fetched from BigQuery
    max_rows_returned: int = 50  # rows given to the model
    max_result_chars: int = 8_000  # size of the result text given to the model
    max_value_chars: int = 300  # each string value
    schema_cache_seconds: float = 3_600

    @property
    def project(self) -> str:
        return self.table.split(".")[0]

    @classmethod
    def from_env(cls) -> JobsBqSettings:
        """Only the table can be changed per environment, with JOBS_TABLE."""
        table = os.environ.get("JOBS_TABLE", cls.table)
        if table.count(".") != 2:
            raise ValueError(f"JOBS_TABLE must be project.dataset.table, got {table!r}")
        return cls(table=table)
