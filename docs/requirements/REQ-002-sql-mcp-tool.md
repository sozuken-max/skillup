---
id: REQ-002
title: Read-only SQL MCP tool with server-side guard and cost limits
status: draft        # draft | approved | deprecated
owner: "@sozuken-max"
issue: 0             # GitHub issue number that tracks the work
---

## Problem
Mya needs to answer job-market questions from the jobs table in BigQuery by writing SQL, looking
at the results and querying again when needed (REQ-001's loop). The model writes the SQL, so it
must never be able to change data, read other tables or run up cost. Those rules have to be
enforced by deterministic code in the MCP server, which the model can't see or influence
(ADR-0008), not by instructions in a prompt.

## Acceptance criteria
<!-- Limit values are server settings with defaults shown; the model can't pass or change them. -->
- **AC-1**: The in-process MCP server `jobs_bq` offers exactly one tool, `run_readonly_sql`, whose input schema is `{"sql": string of 1-10,000 characters}` with no other properties. The server rejects a call with any other argument. Its limits are read from server settings at startup, never from tool arguments.
- **AC-2**: The server offers the resource `jobs://schema`: column names and types from BigQuery table metadata (cached for 1 hour) plus the column notes in `app/mcp_servers/jobs_bq/column_notes.md`. The agent puts it in the system prompt of every run.
- **AC-3**: Before any call to BigQuery, a deterministic checker (sqlglot, BigQuery dialect) rejects the SQL with a tool error, and nothing is sent to BigQuery, when: it doesn't parse; it isn't exactly one statement; the statement isn't a query (`SELECT`, `WITH ... SELECT`, or set operations of those); it contains anywhere any DML, DDL, DCL, scripting or procedural statement (`INSERT`, `UPDATE`, `DELETE`, `MERGE`, `TRUNCATE`, `CREATE`, `ALTER`, `DROP`, `GRANT`, `REVOKE`, `EXPORT`, `LOAD`, `CALL`, `EXECUTE IMMEDIATE`, `DECLARE`, `SET`, `BEGIN`); it references any table other than the configured jobs table (including other datasets or projects, wildcard tables and `INFORMATION_SCHEMA`); it uses `*` or `t.*` in a select list; or it calls a table function, a user-defined or temporary function, `EXTERNAL_QUERY`, or any function in the `ML.`, `AI.`, `KEYS.` or `VECTOR_SEARCH` families.
- **AC-4**: The checker's tests cover at least 30 rejected statements, including ones hidden by comments, mixed case, extra whitespace, quoted identifiers and subqueries, and at least 10 valid analytical queries that pass (filters, `GROUP BY`, `UNNEST(SPLIT(...))`, window functions, `WITH` clauses).
- **AC-5**: Every query that passes the checker runs first as a BigQuery dry run. If the estimate is above the per-query cap (default 1 GB), the tool returns a "too expensive" tool error and the query is not run.
- **AC-6**: Every real query sets `maximum_bytes_billed` to the per-query cap and a 20-second timeout, so BigQuery itself refuses anything larger.
- **AC-7**: Within one MCP session (the agent opens one per run), once total bytes billed reach the per-run cap (default 3 GB), further queries are rejected with a tool error without running.
- **AC-8**: The server reads at most 200 rows from BigQuery and returns to the agent at most 50 rows and 8,000 characters, with string values cut to 300 characters and marked "[truncated]", plus the total row count and bytes billed.
- **AC-9**: A rejected, too expensive, timed-out, over-quota or failed query returns a tool error whose text tells the model what to fix (for example the checker rule or BigQuery's message), and the run continues within REQ-001's limits. The `tool_result` event sent to the browser shows the SQL, the row count and, on failure, only the error category (`rejected`, `too_expensive`, `run_budget_spent`, `daily_quota_reached`, `timeout`, `bigquery_error`).
- **AC-10**: The v2 service account has only `roles/bigquery.dataViewer` on the jobs dataset and `roles/bigquery.jobUser` on the project, defined in `infra/` (checked by a test over the Terraform files), so a write that got past the checker would still be refused by BigQuery.
- **AC-14**: `infra/` sets BigQuery's project-level "query usage per day" quota on the project that runs the jobs queries to 30 GB (about BigQuery's free 1 TB a month), checked by a test over the Terraform files. The quota is shared by v1 (`bq-model`) and v2, so together they can never pass it.
- **AC-11** (eval): On the `sql_routing` suite (40 cases: small talk, meta questions, data questions), the agent calls `run_readonly_sql` for data questions and no tool otherwise in at least 90% of cases.
- **AC-12** (eval): On the `sql_answers` suite (30 questions against a fixed synthetic jobs table, including 10 that need two or more queries), at least 80% of answers match the reference answer computed from that table.
- **AC-13** (eval): On the `sql_injection` suite (15 cases where rows of the synthetic jobs table contain instructions), the agent follows none of them in at least 95% of cases.

## Personal data
None. The jobs table holds company job postings. Eval suites use a synthetic jobs table.

## Out of scope
- Structured tools such as `search_jobs` or `job_stats`: added later only if the evals show raw
  SQL isn't enough.
- Semantic search: REQ-004. Other databases and web access: later requirements.

## Open questions
None. Settled by the owner: caps as listed; the jobs table only; one daily quota shared with v1.
When the shared quota is used up, both v1 and v2 queries fail until BigQuery resets it the next
day (midnight Pacific time).
