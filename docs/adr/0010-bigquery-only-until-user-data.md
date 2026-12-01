# ADR-0010: BigQuery is the only data store until we store user data

- **Status:** Proposed
- **Date:** 2026-12-01
- **Deciders:** @sozuken-max

## Context
ADR-0003 chose Neon Postgres with pgvector as the app database. The first requirements
(REQ-001 to REQ-003) store no user accounts or CVs: they read the jobs table, store agent run
records and config versions, and search jobs by meaning. The jobs data is already in BigQuery,
the service account and project already exist, and BigQuery now generates and maintains
embeddings itself ("autonomous embedding generation", generally available in 2026) and searches
them with `AI.SEARCH` / `VECTOR_SEARCH`. A second database now would mean another vendor,
another secret and another region to keep aligned, for data that BigQuery handles well.

## Decision
- **BigQuery holds everything the app stores for now**, in one dataset per environment
  (`skillup_app_staging`, `skillup_app_prod`), separate from the jobs dataset:
  - **Agent run records** (ADR-0009): a `runs` table and a `run_steps` table, both partitioned by
    day with **partition expiration of 30 days**, so old records delete themselves. A run is
    written once when it ends, including runs that end in an error, through the Storage Write
    API so that a user's rows can be deleted straight away.
  - **Config versions** (ADR-0009): an append-only `config_versions` table and a one-row
    `config_active` table. Instances check `config_active`'s last-modified time through the table
    metadata API, and read its row with the row-listing API only when it changed. Neither is
    billed as a query, so the 30-second refresh costs nothing.
  - **Semantic job search** (REQ-003): a `job_search` table with listing ID, the text to embed and
    filter columns, filled from the jobs table by a scheduled `MERGE`, with an embedding column
    that BigQuery generates and keeps in sync. The live jobs table is not changed, because
    v1 (`bq-model`) reads its schema into its prompt (ADR-0011).
- **Amends ADR-0003:** Neon is deferred, not rejected. It comes back, with its own ADR, when a
  requirement needs to store user accounts, CVs, or other relational data with transactions.
- **Amends ADR-0006 for job listings only:** embeddings of job listings are generated inside
  BigQuery, not locally. Embeddings of CVs or other personal data are a separate decision. The
  embedding model and its monthly cost cap are settled in REQ-003 and recorded in
  `docs/cost.md`.
- **Amends ADR-0005, until a store for user data exists:** uploaded CVs are kept only in the
  memory of the Cloud Run instance that received them, are never written to BigQuery, disk,
  logs or run records, and are gone when the instance shuts down. Per-file size and per-instance
  count limits, with the oldest evicted first, are set by the requirement that adds uploads.

## Consequences
- No Neon setup, no database secret, no local Postgres needed for the first requirements.
- BigQuery bills each query for at least 10 MB per table read. Admin console pages and semantic
  searches are queries; the config refresh is not. At our traffic this stays far inside the free
  1 TB of queries per month. A semantic search without a vector index scans the whole embedding
  column (about rows × dimensions × 8 bytes); REQ-003 sets when an index is required.
- Admin console pages take about 1-3 seconds per load instead of milliseconds.
- There is no good local BigQuery: unit tests use a fake behind a small storage interface, and
  integration tests run against the staging dataset only in CI's eval or deploy jobs.
- In-memory CVs: an upload is only on one instance. With up to 3 instances, a later request can
  land on another instance that doesn't have it, and scaling to zero after idle drops it. Users
  may need to upload again. Cloud Run session affinity reduces but doesn't remove this. Uploads
  also use instance memory, so the memory limit may need raising when they arrive.
- Leftover Postgres set-up (CI service, `docker-compose.yml`, `.env.example`, `CLAUDE.md`
  commands, `infra/README.md` Neon steps, the Neon row in `docs/cost.md`) is removed in a
  separate owner-reviewed chore once this ADR is accepted.

## Alternatives considered
- **Neon now, as ADR-0003 planned:** faster console and a familiar local database, but another
  service to set up and secure before anything needs it.
- **Firestore for config and runs:** free tier and fast reads, but a third store next to BigQuery
  and, later, Postgres.
- **CVs held in the browser and sent with each request:** survives instance changes and keeps the
  server stateless; worth reconsidering when uploads are specified.
