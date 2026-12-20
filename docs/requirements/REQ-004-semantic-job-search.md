---
id: REQ-004
title: Semantic job search as an MCP tool
status: draft        # draft | approved | deprecated
owner: "@sozuken-max"
issue: 0             # GitHub issue number that tracks the work
---

## Problem
Keyword matching misses jobs that describe the same work in other words ("ML engineer" vs
"machine learning developer", "data wrangling" vs "ETL"). Mya should be able to find jobs by
meaning, alongside the SQL tool of REQ-002. BigQuery can generate and maintain the embeddings
and run the search itself (ADR-0010), so no separate vector database, no embedding model in our
container and no embedding API call from the app is needed.

## Design
How the pieces fit, so the criteria below read in context:
- **`job_search` table** in the app dataset of each environment (`skillup_app_staging`,
  `skillup_app_prod`, ADR-0010), one row per listing (`uuid`, deduplicated): `uuid`, `title`,
  `company` (`COALESCE(NULLIF(hiring_company_name, ''), employer_name)`, as in the jobs_bq column
  notes), `salary_min`, `salary_max`, `search_text`, and `embedding`. The jobs table is never
  altered, because v1 (`bq-model`) reads its schema into its prompt (ADR-0011).
- **`search_text`** is built in SQL as `title`, then `Company: ` and `company`, then `Skills: `
  and `skills_pipe` with `|` turned into `, `, then `description_text`, cut to 6,000 characters
  (inside the model's 2,048-token input limit). Title, company and skills come first so a long
  description can't push them out.
- **`embedding`** is an autonomous embedding column (`AI.EMBED`, generated and kept in sync by
  BigQuery) using BigQuery's built-in `embeddinggemma-300m` model: no Cloud resource
  connection, no Vertex AI calls and no Vertex AI charge; the work runs on BigQuery compute.
- **Refresh only when the jobs table changes.** The jobs table isn't updated today, so the
  `MERGE` from the jobs table into `job_search` runs once by hand to fill it, and again by hand
  whenever the jobs table is replaced. No schedule. Running it automatically on a table update
  (for example a function triggered by the load) is a later requirement. It runs as its own
  service account, which can write `job_search` and read the jobs table; v2's `skillup-v2`
  account stays read-only.
- **DDL and the `MERGE`** live as SQL files in `infra/bigquery/` and are applied by hand with
  `docs/runbook.md` (ADR-0012), like the other manual deploy steps.
- **Search** is the new in-process MCP server `jobs_semantic` (ADR-0008), next to `jobs_bq`,
  enabled by adding it to `servers` in `app/config/agent.yaml`. The agent loop, the LLM wrapper
  and the chat API don't change.

## Acceptance criteria
<!-- Limit values are server settings with defaults shown; the model can't pass or change them. -->
- **AC-1**: The in-process MCP server `jobs_semantic` offers exactly one tool, `semantic_search_jobs`, whose input schema has `query` (string, 1-500 characters, required) and the optional `company` (string, 1-200 characters), `salary_min` and `salary_max` (integers, 0-1,000,000, monthly SGD) and `limit` (integer, 1-20, default 10), with no other properties. The server rejects a call that breaks the schema, or whose `salary_min` is above its `salary_max`, with a tool error and sends nothing to BigQuery.
- **AC-2**: The search runs as one BigQuery query using `AI.SEARCH` on the configured `job_search` table. The app loads no embedding model and calls no embedding API itself. `company`, `salary_min`, `salary_max` and `limit` are passed as query parameters. `query` is passed as a query parameter where `AI.SEARCH` accepts one; otherwise it is written into the statement only by one quoting function, whose tests show that text with quotes, backslashes, newlines, comment markers and SQL keywords produces a statement whose only string literal is that exact text.
- **AC-3**: The tool returns at most `limit` distinct listings (by `uuid`) ordered by similarity, most similar first, each with `uuid`, `title`, `company`, `salary_min`, `salary_max` and a similarity score. With `company` set, only listings whose `company` contains it (case-insensitive) are returned; with `salary_min` or `salary_max` set, only listings whose salary range overlaps the requested range. String values are cut to 300 characters and marked "[truncated]", and the whole result to 8,000 characters.
- **AC-4**: The `MERGE` in `infra/bigquery/`, run by hand, keeps `job_search` in step with the jobs table: new listings are inserted, listings whose `title`, `company`, salary or `search_text` changed are updated, and listings no longer in the jobs table are deleted. A listing that appears twice in the jobs table gives one row. Running it twice in a row changes nothing the second time. It never writes to the jobs table. Tested against the synthetic jobs table of `evals/jobs_fixture.py`.
- **AC-5**: The `job_search` DDL in `infra/bigquery/` defines `embedding` as an autonomous embedding column on `search_text` with the built-in `embeddinggemma-300m` model, names no connection and no Vertex AI endpoint, and a test checks the file says so.
- **AC-6**: Every search query sets `maximum_bytes_billed` to the per-query cap (default 1 GB) and a 10-second timeout. Within one MCP session (one chat run), once bytes billed reach the per-run cap (default 2 GB), further searches are rejected with a tool error without running. On a rejected, over-budget, timed-out or failed search the tool returns a tool error within 10 seconds, the run continues within REQ-001's limits, and the agent can still use `run_readonly_sql` (REQ-002).
- **AC-7**: The `tool_result` event sent to the browser shows the search text, the filters and the number of listings returned and, on failure, only the error category (`rejected`, `run_budget_spent`, `timeout`, `bigquery_error`). Logs carry the run ID, counts, bytes billed and latency, never the search text or results (ADR-0005).
- **AC-8** (eval): On the `semantic_search` suite (30 queries against a synthetic `job_search` table, each with hand-labelled relevant listings, at least 10 worded with none of the words in the relevant titles), recall@10 is at least 0.7.
- **AC-9** (eval): On the `semantic_routing` suite (30 cases), the agent calls `semantic_search_jobs` for at least 80% of "find jobs like ..." questions that describe work in their own words, and `run_readonly_sql`, not semantic search, for at least 80% of counting, salary and ranking questions. The `sql_routing` suite (REQ-002 AC-11) still scores at least 90% with both servers enabled.

## Personal data
None stored. Only job listings are embedded. A user's search text may contain personal details
they typed: it goes to BigQuery inside the query to be embedded, and the server doesn't store or
log it (AC-7). It shows in the browser's `tool_result` event, which stays in page memory like the
rest of the chat (REQ-001). Run records that may keep it are REQ-003's decision. Eval datasets use
a synthetic `job_search` table built from `evals/jobs_fixture.py` (ADR-0005).

## Out of scope
- Matching CVs to jobs by embedding: a later requirement that touches personal data.
- `AI.SEARCH`'s hybrid mode (keyword and vector scores together): add later if the evals show
  meaning-only search misses exact-title queries.
- Refreshing `job_search` automatically when the jobs table is updated: a later requirement,
  once the jobs table has an update process.
- Changing `run_readonly_sql`: its checker keeps rejecting `AI.`, `ML.` and `VECTOR_SEARCH`
  functions (REQ-002 AC-3); semantic search goes only through this tool.

## Deployment prerequisites
Set up by hand with `docs/runbook.md` (ADR-0012), checked at deploy time, not by tests:
- The `skillup_app_staging` and `skillup_app_prod` datasets exist in the jobs table's location.
- `skillup-v2` has `roles/bigquery.dataViewer` on `job_search` only, in addition to REQ-002's
  grants.
- A `skillup-job-search-refresh` service account runs the `MERGE`, with
  `roles/bigquery.dataEditor` on `job_search`, `roles/bigquery.dataViewer` on the jobs table and
  `roles/bigquery.jobUser` on the project.
- `docs/cost.md` gets a row for embedding generation, `job_search` storage and searches.
- The `MERGE` has been run once, and every row of `job_search` has its embedding, before
  `jobs_semantic` is added to `servers` in `app/config/agent.yaml`.

## Open questions
Settled by the owner: embed title, company, skills and description; refresh only when the
jobs table is updated (by hand for now, no schedule); the jobs table has about 90,000 rows
(400 MB as Parquet).

Proposed answers are in **bold**; the owner confirms or changes each one before approval.
1. **Embedding model.** **`embeddinggemma-300m`, BigQuery's built-in model**: no connection, no
   Vertex AI charge, no new paid service (ADR-0007), 768 dimensions. To check before approval:
   that it is available in the jobs dataset's region, and how BigQuery bills it under on-demand
   pricing (slot time or bytes). The paid alternative is a bad fit at this size:
   `gemini-embedding-001` at about $0.00015 per 1,000 input tokens would cost roughly $10-20
   just to embed 90,000 listings of up to 1,500 tokens, two to four months of the whole $5
   OpenAI budget, and would need its own ADR (ADR-0007).
2. **Search cost at 90,000 rows: a vector index or something else is needed.** Without one,
   every search reads the whole embedding column: 90,000 × 768 × 8 bytes, about **550 MB per
   search**. BigQuery's free 1 TB a month then covers about 1,800 searches, and the 30 GB a day
   project quota shared with v1 and `run_readonly_sql` (REQ-002) about 50 a day, with nothing
   left for SQL. To check before approval, with dry runs on a staging copy:
   - whether `AI.SEARCH` on an autonomous embedding column can use a vector index, and what a
     search then bills (Google's docs say `CREATE AI INDEX` isn't allowed on such tables);
   - if it can't: **fill a plain `embedding` column with `AI.EMBED` inside the `MERGE`** (only
     new and changed rows are embedded), add `CREATE VECTOR INDEX` on it, and search with
     `VECTOR_SEARCH`, embedding the query with `AI.EMBED` in the same statement. AC-2 and AC-5
     then name those functions instead of `AI.SEARCH` and autonomous embedding.
   The per-query (1 GB) and per-run (2 GB) caps in AC-6 are then set from the measured bytes
   per search.
3. **`query` as a parameter.** Whether `AI.SEARCH` (or `AI.EMBED`, under option 2) accepts the
   search text as a query parameter or only as a string literal. AC-2 covers both; the answer
   decides which branch is built.
4. **Eval data in BigQuery.** `AI.SEARCH` has no DuckDB equivalent, so AC-8 and AC-9 need a
   synthetic table in `skillup_app_staging`, read by a CI eval key. **Proposal: a separate
   `job_search_eval` table built once from `evals/jobs_fixture.py`, rebuilt only when the
   fixture changes**, run only with the `run-evals` label like the other suites.
