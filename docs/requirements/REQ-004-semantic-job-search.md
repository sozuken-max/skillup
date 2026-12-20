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
  notes), `salary_min`, `salary_max`, `search_text` and `embedding`. The jobs table is never
  altered, because v1 (`bq-model`) reads its schema into its prompt (ADR-0011).
- **`search_text`** is built in the `MERGE` as `title`, then `Skills: ` and `skills_pipe` with
  `|` turned into `, `, then the start of `description_text`, the whole cut to
  6,000 characters. The model reads at most 2,048 tokens and cuts the rest; 6,000 characters of
  English is about 1,500 tokens, which leaves room for long words and non-English text. The
  short fields come first so the cut only ever removes the end of the description. `company` is
  not embedded: it is a filter column only (AC-2).
- **`embedding`** is an autonomous embedding column, which BigQuery fills and keeps in sync in
  background jobs:
  `embedding STRUCT<result ARRAY<FLOAT64>, status STRING> GENERATED ALWAYS AS
  (AI.EMBED(search_text, model => 'embeddinggemma-300m')) STORED OPTIONS (asynchronous = TRUE)`.
  `embeddinggemma-300m` is BigQuery's built-in model (768 dimensions): no Vertex AI endpoint, no
  Cloud resource connection, no Vertex AI API and no Gemini API key. The model is fixed in this
  DDL, not read at runtime.
- **The migration** that creates `job_search` is the SQL file
  `infra/bigquery/001_create_job_search.sql`, applied by hand with `docs/runbook.md` (ADR-0012).
  Changing the model means a new migration that rebuilds the table, so every row is embedded
  again.
- **Refresh, prototype:** `scripts/refresh_job_search.py` runs the `MERGE` in
  `infra/bigquery/merge_job_search.sql` by hand, once to fill the table and again whenever the
  jobs table is replaced. No schedule. It runs as its own service account, which can write
  `job_search` and read the jobs table; v2's `skillup-v2` account stays read-only.
- **Search** is the new in-process MCP server `jobs_semantic` (ADR-0008), next to `jobs_bq`,
  enabled by adding it to `servers` in `app/config/agent.yaml`. It runs one `AI.SEARCH` query per
  call. The agent loop, the LLM wrapper and the chat API don't change.
- **Cost of a search:** with no vector index, a search reads the whole embedding column, about
  rows × dimensions × 8 bytes: 90,000 × 768 × 8 ≈ 553 MB at today's table size (50,000 rows
  would be about 307 MB). No vector index is added below about 1M rows.

## Acceptance criteria
<!-- Limit values are server settings with defaults shown; the model can't pass or change them. -->
- **AC-1**: The in-process MCP server `jobs_semantic` offers exactly one tool, `semantic_search_jobs`, whose input schema has `query` (string, 1-500 characters, required) and the optional `company` (string, 1-200 characters), `salary_min` and `salary_max` (integers, 0-1,000,000, monthly SGD) and `limit` (integer, 1-20, default 10), with no other properties. The server rejects a call that breaks the schema, or whose `salary_min` is above its `salary_max`, with a tool error and sends nothing to BigQuery.
- **AC-2**: Each call runs exactly one BigQuery query: `AI.SEARCH` over a base-table query on the configured `job_search` table, with `column_to_search` set to `search_text` (the source text column, not `embedding`), `distance_type => 'COSINE'`, `mode => 'VECTOR'` and `top_k` set to `limit`. The query text, the filters and `top_k` are all passed as BigQuery query parameters; no argument value appears in the SQL text. The base-table query uses only `SELECT`, `FROM` and `WHERE`, applies the optional filters (`company` contained in `company`, case-insensitive; salary range overlapping `salary_min`-`salary_max`) and excludes rows whose `embedding.result` is NULL, and it filters on no other part of the embedding column. The app loads no embedding model and calls no embedding API itself.
- **AC-3**: The tool returns at most `limit` distinct listings (by `uuid`), ordered by `distance` ascending (cosine distance, lower is closer), each with only `uuid`, `title`, `company`, `salary_min`, `salary_max` and `distance`. It never returns the embedding column, `search_text` or any description text. Only listings that pass the filters of AC-2 are returned. String values are cut to 300 characters and marked "[truncated]", and the whole result to 8,000 characters.
- **AC-4**: The `MERGE` keeps `job_search` in step with the jobs table: listings new to the jobs table are inserted; a listing is updated only when its `title`, `company`, `salary_min`, `salary_max` or `search_text` actually changed, so unchanged rows keep their embeddings; listings no longer in the jobs table are deleted. A listing that appears twice in the jobs table gives one row. A second run straight after the first changes no rows. The `MERGE` never writes to the jobs table. Tested against the synthetic jobs table of `evals/jobs_fixture.py`.
- **AC-5**: The migration that creates `job_search` defines `embedding` as `STRUCT<result ARRAY<FLOAT64>, status STRING> GENERATED ALWAYS AS (AI.EMBED(search_text, model => 'embeddinggemma-300m')) STORED OPTIONS (asynchronous = TRUE)`, and names no Vertex AI endpoint and no connection. A test reads the migration file and checks this. No runtime setting chooses the model.
- **AC-6**: Every search query sets `maximum_bytes_billed` to 1 GB (matching REQ-002) and a 10-second timeout. Within one MCP session (one chat run), once bytes billed reach the per-run cap (default 2 GB, about 3 searches at today's table size), further searches are rejected with a tool error without running. On a rejected, over-budget, timed-out or failed search the tool returns a tool error within 10 seconds, the run continues within REQ-001's limits, and the agent can still use `run_readonly_sql` (REQ-002).
- **AC-7**: The `tool_result` event sent to the browser shows the search text, the filters and the number of listings returned and, on failure, only the error category (`rejected`, `run_budget_spent`, `timeout`, `bigquery_error`). Logs carry the run ID, counts, bytes billed and latency, never the search text or results (ADR-0005).
- **AC-8** (eval): On the `semantic_search` suite (30 queries against a synthetic `job_search` table, each with hand-labelled relevant listings, at least 10 worded with none of the words in the relevant titles), recall@10 is at least 0.7.
- **AC-9** (eval): On the `semantic_routing` suite (30 cases), the agent calls `semantic_search_jobs` for at least 80% of "find jobs like ..." questions that describe work in their own words, and `run_readonly_sql`, not semantic search, for at least 80% of counting, salary and ranking questions. The `sql_routing` suite (REQ-002 AC-11) still scores at least 90% with both servers enabled.
- **AC-10**: `scripts/refresh_job_search.py`, after running the `MERGE`, prints the number of `job_search` rows in each embedding state, read from the `embedding` column: embedded (`result` not NULL), errored (`result` NULL and `status` not empty) and pending (`result` NULL and `status` empty or NULL). It exits non-zero when any row is errored. With `--check` it prints the counts without running the `MERGE`.

## Personal data
None stored. Only job listings are embedded. A user's search text may contain personal details
they typed. It goes to BigQuery as a query parameter and is embedded inside BigQuery by the
built-in model: it is not sent to Vertex AI or any other service, and it is not stored or logged
by this server (AC-7). It shows in the browser's `tool_result` event, which stays in page memory
like the rest of the chat (REQ-001). Run records that may keep it are REQ-003's decision. Eval
datasets use a synthetic `job_search` table built from `evals/jobs_fixture.py` (ADR-0005).

## Out of scope
- Matching CVs to jobs by embedding: a later requirement that touches personal data.
- Hybrid search (`mode => 'HYBRID'`) and reranking (`rerank => TRUE`) in `AI.SEARCH`.
- A vector index: not added below about 1M rows.
- Refreshing `job_search` on a schedule or automatically when the jobs table is updated: a later
  requirement, once the jobs table has an update process.
- Changing `run_readonly_sql`: its checker keeps rejecting `AI.`, `ML.` and `VECTOR_SEARCH`
  functions (REQ-002 AC-3); semantic search goes only through this tool.

## Deployment prerequisites
Set up by hand with `docs/runbook.md` (ADR-0012), checked at deploy time, not by tests:
- The `skillup_app_staging` and `skillup_app_prod` datasets exist in the jobs table's location,
  and `embeddinggemma-300m` and `AI.SEARCH` are available there.
- `skillup-v2` has `roles/bigquery.dataViewer` on `job_search` only, in addition to REQ-002's
  grants.
- A `skillup-job-search-refresh` service account runs the `MERGE`, with
  `roles/bigquery.dataEditor` on `job_search`, `roles/bigquery.dataViewer` on the jobs table and
  `roles/bigquery.jobUser` on the project.
- `scripts/refresh_job_search.py --check` reports no pending or errored rows before
  `jobs_semantic` is added to `servers` in `app/config/agent.yaml`.

## Risks
- **Preview features.** Google's `AI.EMBED` reference lists the function and its built-in
  `embeddinggemma-300m` model as Preview, and the `AI.SEARCH` reference also says Preview: no SLA,
  and syntax may change. Some news posts and a third-party blog report them as generally
  available; until Google's own pages say GA, treat them as Preview. GA fallback: switch
  `embedding` to a Vertex AI text-embedding model, fill it in the `MERGE`, and search it with
  `VECTOR_SEARCH`, embedding the query inline with `AI.EMBED(@query, ...)`. That model is billed
  per request by Vertex AI and needs an ADR first (ADR-0007).
- **Not free.** The built-in model sends nothing to Vertex AI and has no Vertex AI charge, but it
  runs on BigQuery compute. Background embedding jobs are billed to the project like DML under
  on-demand pricing (or to a background reservation, which we don't have). Their job IDs start
  with `gc_`, so Billing reports can separate them. Google's pages don't give a separate price
  for the model; the first full embedding of the table is measured and recorded in
  `docs/cost.md`.
- **Model suited to short text.** Google's docs say `embeddinggemma-300m` works best on short
  strings (128 tokens or fewer); `search_text` is up to about 1,500 tokens. AC-8 shows whether
  this is good enough; if not, embed less of the description.
- **Shared quota.** At about 553 MB a search, the 30 GB a day project quota shared with v1 and
  `run_readonly_sql` (REQ-002) covers about 50 searches a day with nothing left for SQL, and the
  free 1 TB a month about 1,800 searches.

## Open questions
Settled by the owner: model (`embeddinggemma-300m` through autonomous embedding generation),
search function (`AI.SEARCH`), no vector index below about 1M rows, embedded text (title,
skills, description; company is a filter, not embedded), manual refresh with no schedule.

Still open:
1. **Row count.** The owner reports about 90,000 rows (400 MB as Parquet). Confirm the number of
   distinct listings with `SELECT COUNT(*), COUNT(DISTINCT uuid)` on the jobs table; it sets the
   bytes per search.
2. **Monthly cost cap** for embedding and searches, recorded in `docs/cost.md`.
3. **Bytes billed per search**, measured with a dry run on a staging copy. Whether `AI.SEARCH`
   also bills for reading `search_text` isn't documented; if it does, a search reads about
   another 0.5 GB and the 1 GB cap of AC-6 would refuse every search.
4. **Query parameter for the search text.** Google's docs don't say whether `AI.SEARCH` accepts
   its query value as a query parameter. AC-2 requires one; check on staging before approval.
5. **Pending rows.** Google's docs say a failed row has a NULL `result` and an error in
   `status`; they don't describe a row still waiting for its first embedding. AC-10 assumes a
   NULL `result` with an empty `status`; check on staging.
6. **Eval data in BigQuery.** `AI.SEARCH` has no DuckDB equivalent, so AC-8 and AC-9 need a
   synthetic table in `skillup_app_staging`, read by a CI eval key. Proposal: a separate
   `job_search_eval` table built once from `evals/jobs_fixture.py`, rebuilt only when the
   fixture changes, run only with the `run-evals` label like the other suites.
