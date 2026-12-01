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
meaning, alongside the SQL tool of REQ-002. Phase 2: after the v2 MVP. BigQuery can generate and maintain the embeddings
and run the search itself (ADR-0010), so no separate vector database or embedding model in our
container is needed.

## Acceptance criteria
- **AC-1**: The MCP server `jobs_semantic` offers `semantic_search_jobs` with `query` (1-500 characters), optional `company`, `salary_min`, `salary_max`, and `limit` (1-20, default 10), validated against a schema.
- **AC-2**: The search runs as one BigQuery query using `AI.SEARCH` on the `job_search` table, with every argument passed as a query parameter. The app loads no embedding model and calls no embedding API itself.
- **AC-3**: The tool returns at most `limit` distinct listings ordered by similarity, each with `uuid`, `title`, company, salary range and a similarity score, applying the optional filters.
- **AC-4**: A scheduled `MERGE` keeps `job_search` in step with the jobs table: new and changed listings are inserted or updated, and listings no longer in the jobs table are deleted. Running it twice in a row changes nothing the second time. The jobs table itself is never altered.
- **AC-5**: `job_search` has autonomous embedding generation on its text column, using the model named in `app/config/agent.yaml`'s server settings.
- **AC-6**: Every search query sets `maximum_bytes_billed` (default 2 GB) and a 10-second timeout. On error or timeout the tool returns a tool error within 10 seconds, and the agent can still use the `jobs_bq` tool (REQ-002).
- **AC-7** (eval): On the `semantic_search` suite (30 queries with hand-labelled relevant listings), recall@10 is at least 0.7.

## Personal data
None. Only job listings are embedded. Search text goes to BigQuery to be embedded and is not
stored by this server (run records are REQ-003).

## Out of scope
- Matching CVs to jobs by embedding: a later requirement that touches personal data.
- Hybrid ranking that mixes keyword and vector scores (possible later with `VECTOR_SEARCH`).

## Open questions
- Which embedding model: a Vertex AI text-embedding model (billed per request) or a Gemma
  embedding model run inside BigQuery (billed as BigQuery compute)? What monthly cost cap goes
  into `docs/cost.md`?
- How many listings are in the jobs table? Without a vector index, each search scans about
  rows × dimensions × 8 bytes; that decides whether a vector index is required from day one.
- Which text is embedded: title, description, skills, or a combination?
- How often does the `MERGE` run, and when does the jobs table itself get refreshed today?
