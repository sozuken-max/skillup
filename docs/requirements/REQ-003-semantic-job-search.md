---
id: REQ-003
title: Semantic job search as an MCP tool
status: draft        # draft | approved | deprecated
owner: "@sozuken-max"
issue: 0             # GitHub issue number that tracks the work
---

## Problem
Keyword matching misses jobs that describe the same work in other words ("ML engineer" vs
"machine learning developer", "data wrangling" vs "ETL"). Mya should be able to find jobs by
meaning, alongside the SQL tools of REQ-001. The vector store isn't set up yet, so this
requirement can't be approved until its open questions are settled.

## Acceptance criteria
<!-- Provisional: depend on the store chosen in Open questions. -->
- **AC-1**: The MCP server `jobs_semantic` offers `semantic_search_jobs` with `query` (1-500 characters), optional `salary_min`, `salary_max`, `company`, and `limit` (1-20, default 10).
- **AC-2**: The query is embedded in the container with the same local model used to embed the listings (ADR-0006); no embedding API is called.
- **AC-3**: The tool returns at most `limit` distinct listings ordered by similarity, each with `uuid`, `title`, company, salary range and a similarity score between 0 and 1, applying the optional filters before ranking.
- **AC-4**: A sync job embeds listings that are new or changed in the jobs table since its last run, and removes listings no longer there. Running it twice in a row changes nothing the second time.
- **AC-5**: When the store is unreachable, the tool returns a tool error within 5 seconds and the agent can still use the `jobs_bq` tools (REQ-001 AC-9).
- **AC-6** (eval): On the `semantic_search` suite (30 queries with hand-labelled relevant listings), recall@10 is at least 0.7.

## Personal data
None. Only job listings are embedded. Queries are not stored by this server (run records are
REQ-002).

## Out of scope
- Matching CVs to jobs by embedding: a later requirement that touches personal data.
- Hybrid ranking that mixes keyword and vector scores.

## Open questions
- Where do vectors live: pgvector on Neon (ADR-0003) or BigQuery `VECTOR_SEARCH` next to the
  jobs table? Neon's free plan has 1 GB; the number of listings and the vector size decide
  whether it fits. A new store would need an ADR.
- Which embedding model, and its size in the container image (cold starts, ADR-0007)?
- Which text is embedded: title, description, skills, or a combination?
- How often does the sync run, and what triggers it?
