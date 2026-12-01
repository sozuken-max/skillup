"""The deterministic SQL checker (REQ-002 AC-3). Runs before anything reaches BigQuery.

It allows exactly one read-only query against one table, and returns the SQL regenerated from
the checked parse tree: BigQuery runs what was checked, not the model's raw text. The service
account's read-only IAM roles are the backstop if this ever misses something.
"""

from __future__ import annotations

import logging

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.expressions.core import Expression

# sqlglot warns (with the SQL) when it falls back to an opaque Command; we reject those anyway.
logging.getLogger("sqlglot").setLevel(logging.ERROR)

# Statement and clause types that write, change schema, grant access, export, load or script.
_FORBIDDEN: tuple[type[Expression], ...] = tuple(
    getattr(exp, name)
    for name in (
        "DML", "DDL", "Insert", "Update", "Delete", "Merge", "TruncateTable", "Create", "Drop",
        "Alter", "Grant", "Revoke", "Export", "LoadData", "Command", "Set", "Declare",
        "Transaction", "Commit", "Rollback", "Use", "Copy", "Cache", "Uncache", "Refresh",
    )
    if hasattr(exp, name)
)  # fmt: skip
_FORBIDDEN_FUNCTIONS = {"EXTERNAL_QUERY", "VECTOR_SEARCH"}
_FORBIDDEN_NAMESPACES = {"ML", "AI", "KEYS", "AEAD"}


class SqlRejected(ValueError):
    """The SQL breaks a rule. The message tells the model what to change."""


def check_sql(sql: str, table: str) -> str:
    """Return the checked query as BigQuery SQL, or raise SqlRejected."""
    try:
        statements = [s for s in sqlglot.parse(sql, read="bigquery") if s is not None]
    except SqlglotError as error:
        raise SqlRejected(f"The SQL could not be parsed: {str(error).splitlines()[0]}") from None
    if len(statements) != 1:
        raise SqlRejected("Send exactly one SQL statement.")
    query = statements[0]

    for node in query.walk():
        if isinstance(node, _FORBIDDEN):
            raise SqlRejected(
                "Only read-only SELECT queries are allowed; no writes, schema changes or scripts."
            )
    if not isinstance(query, exp.Select | exp.SetOperation):
        raise SqlRejected("The statement must be a SELECT query.")

    _check_tables(query, table)
    _check_select_lists(query)
    _check_functions(query)
    return query.sql(dialect="bigquery")


def _check_tables(query: Expression, table: str) -> None:
    allowed = tuple(table.split("."))
    cte_names = {cte.alias_or_name for cte in query.find_all(exp.CTE)}
    for ref in query.find_all(exp.Table):
        if ref.catalog or ref.db:
            if (ref.catalog, ref.db, ref.name) == allowed:
                continue
        elif ref.name and ref.name in cte_names:
            continue
        raise SqlRejected(f"Only the table `{table}` can be queried (use its full name).")


def _check_select_lists(query: Expression) -> None:
    for select in query.find_all(exp.Select):
        for column in select.expressions:
            if isinstance(column, exp.Star) or (
                isinstance(column, exp.Column) and isinstance(column.this, exp.Star)
            ):
                raise SqlRejected("Name the columns you need instead of SELECT *.")


def _check_functions(query: Expression) -> None:
    for call in query.find_all(exp.Anonymous):
        name = call.name.upper()
        if "." in name:
            raise SqlRejected("User-defined functions are not allowed.")
        if name in _FORBIDDEN_FUNCTIONS:
            raise SqlRejected(f"{name} is not allowed.")
    for dot in query.find_all(exp.Dot):
        namespace = dot.this
        if (
            isinstance(namespace, exp.Identifier | exp.Column | exp.Var)
            and namespace.name.upper() in _FORBIDDEN_NAMESPACES
        ):
            raise SqlRejected(f"{namespace.name.upper()}. functions are not allowed.")
