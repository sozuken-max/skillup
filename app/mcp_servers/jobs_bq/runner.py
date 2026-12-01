"""Runs checked queries. `BigQueryRunner` is production; tests and evals use other runners with
the same three methods. Blocking calls: the server runs them in a worker thread."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol, cast

from app.mcp_servers.jobs_bq.settings import JobsBqSettings


@dataclass(frozen=True)
class QueryResult:
    rows: list[dict[str, Any]]  # at most the rows requested
    total_rows: int
    bytes_billed: int


class QueryError(Exception):
    """A query failed. `category` is what the browser sees; the message goes to the model."""

    def __init__(self, category: str, message: str) -> None:
        super().__init__(message)
        self.category = category


class QueryRunner(Protocol):
    def columns(self) -> list[tuple[str, str]]: ...

    def dry_run(self, sql: str) -> int: ...

    def run(self, sql: str, max_bytes: int, timeout: float, max_rows: int) -> QueryResult: ...


class BigQueryRunner:
    """Talks to BigQuery as the service's own account (read-only roles, ADR-0012)."""

    def __init__(
        self,
        settings: JobsBqSettings,
        client_factory: Callable[[str], Any] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._settings = settings
        self._client_factory = client_factory or _bigquery_client
        self._client: Any = None
        self._clock = clock
        self._columns: list[tuple[str, str]] = []
        self._columns_at = float("-inf")

    @property
    def client(self) -> Any:
        if self._client is None:  # created on first use, not at app start
            self._client = self._client_factory(self._settings.project)
        return self._client

    def columns(self) -> list[tuple[str, str]]:
        now = self._clock()
        if now - self._columns_at >= self._settings.schema_cache_seconds:
            table = self.client.get_table(self._settings.table)
            self._columns = [(field.name, field.field_type) for field in table.schema]
            self._columns_at = now
        return self._columns

    def dry_run(self, sql: str) -> int:
        from google.cloud import bigquery

        config = bigquery.QueryJobConfig(dry_run=True, use_query_cache=False)
        try:
            job = self.client.query(sql, job_config=config)
        except Exception as error:
            raise _query_error(error) from None
        return int(job.total_bytes_processed or 0)

    def run(self, sql: str, max_bytes: int, timeout: float, max_rows: int) -> QueryResult:
        from google.cloud import bigquery

        config = bigquery.QueryJobConfig(maximum_bytes_billed=max_bytes)
        config.job_timeout_ms = int(timeout * 1000)
        job: Any = None
        try:
            job = self.client.query(sql, job_config=config)
            rows = job.result(timeout=timeout, max_results=max_rows)
            data = [dict(row.items()) for row in rows]
            return QueryResult(
                rows=data,
                total_rows=int(rows.total_rows or len(data)),
                bytes_billed=int(job.total_bytes_billed or 0),
            )
        except Exception as error:
            if job is not None and _is_timeout(error):
                job.cancel()
            raise _query_error(error) from None


def _bigquery_client(project: str) -> Any:
    from google.cloud import bigquery

    return bigquery.Client(project=project)


def _is_timeout(error: Exception) -> bool:
    import concurrent.futures

    from google.api_core import exceptions as gexc

    return isinstance(error, concurrent.futures.TimeoutError | TimeoutError | gexc.DeadlineExceeded)


def _query_error(error: Exception) -> QueryError:
    """Map a BigQuery failure to a category the browser may see and a message for the model."""
    if _is_timeout(error):
        return QueryError("timeout", "The query took too long. Make it simpler or more selective.")
    reasons = {
        str(e.get("reason", ""))
        for e in cast(list[dict[str, Any]], getattr(error, "errors", None) or [])
    }
    message = str(getattr(error, "message", "") or error).splitlines()[0][:500]
    if "bytesBilledLimitExceeded" in reasons:
        return QueryError("too_expensive", "The query would scan too much data. Filter more.")
    if "quotaExceeded" in reasons or "QueryUsagePerDay" in message:
        return QueryError(
            "daily_quota_reached", "Today's query quota is used up. Answer without new queries."
        )
    return QueryError("bigquery_error", f"BigQuery rejected the query: {message}")
