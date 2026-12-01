# ADR-0008: Chat agent that reaches data only through MCP tool servers

- **Status:** Proposed
- **Date:** 2026-12-01
- **Deciders:** @sozuken-max

## Context
The chatbot "Mya" lives in `bq-model/`, a separate Flask service. It runs a fixed pipeline: one
LLM call writes BigQuery SQL (or a canned reply), a keyword blocklist checks it, BigQuery runs it,
an optional "broaden" retry runs, and a second LLM call summarises the rows. The model cannot
choose tools, call more than one, or use any source but one table. Adding web access, a semantic
search store or the app's own database would mean rewriting that pipeline each time. The SQL
guard is a keyword list with no bytes cap, which conflicts with ADR-0007.

`bq-model/` must not be edited (CLAUDE.md), so any change is a new build.

## Decision
- **Build the chat agent in `app/`**, in parallel with `bq-model`, and retire `bq-model` once
  the frontend has switched over (an owner-labelled PR).
- **Agent loop** in `app/modules/chat/`: the LLM is offered a list of tools, it either answers or
  calls tools, the results are added to the conversation, and this repeats until it answers or a
  limit is hit (steps, tool calls, tokens, wall-clock time, estimated cost). Limits have defaults
  in a config file and hard ceilings in code (ADR-0009). We write this loop ourselves (about 200
  lines) so each step can be limited, recorded and replayed.
- **Every tool is an MCP tool.** The agent has no data-source client of its own: it talks to an
  MCP client (`app/core/mcp/`) that connects to the configured MCP servers, lists their tools,
  turns them into LLM tool schemas (named `<server>__<tool>`) and routes each call. We use the
  official MCP Python SDK.
- **Servers live in `app/mcp_servers/<name>/`** and import only `app/core/` (config, logging),
  never `app/modules/`, so any of them can move to its own service later.
- **Transport: in-process first.** Servers run inside the app container over the SDK's in-memory
  transport: real MCP messages, no network, no extra service. A server that needs its own
  resources later moves to its own Cloud Run service (min instances 0) over streamable HTTP; only
  its entry in the server config changes.
- **Each server enforces its own limits.** Read-only access, query parsing, byte and row caps,
  timeouts, domain allowlists and user scoping are code in the server, not instructions in a
  prompt. Tool results return to the model inside delimited data sections and are treated as
  untrusted data, like CV text (ADR-0006).
- **First servers:**
  - `jobs_bq` (REQ-001): `search_jobs` (structured, parameterised SQL), `job_stats`,
    `run_readonly_sql` (parsed with sqlglot, single SELECT, allowed table only, dry run,
    `maximum_bytes_billed`), and the schema plus column notes as a resource. The column notes
    are copied from `bq-model/schema_glossary.py`, not imported.
  - `jobs_semantic` (REQ-003): semantic job search with BigQuery's `AI.SEARCH` over embeddings
    that BigQuery generates and keeps in sync (ADR-0010).
  - Later, each with its own requirement: `web` (search and fetch), `app_db` (courses, skills,
    user profile).
- **Frontend contract:** the chat endpoint streams the same newline-delimited JSON `stage`
  events as `bq-model` (`done` and `error` keep their shape), so `app.js` can switch by changing
  one URL.

## Consequences
- Adding a data source means writing one MCP server and enabling it in config; the agent, the
  LLM wrapper and the frontend contract don't change.
- More LLM calls per question than today in the worst case, bounded by the step and cost limits.
  Simple questions take one or two calls, as today.
- New runtime dependencies (each with its reason in the PR): `fastapi`, `uvicorn`, `pydantic`
  (ADR-0001), `mcp` (protocol), `openai` (ADR-0006), `google-cloud-bigquery` (jobs table),
  `sqlglot` (SQL parsing), `firebase-admin` (ID tokens, ADR-0004).
- BigQuery is billed per byte scanned. The per-query cap keeps worst-case use well inside the free
  monthly allowance; REQ-001 adds a BigQuery row to `docs/cost.md`.
- In-process servers share the app's memory and CPU. Revisit when a server needs a heavy model,
  a long-lived connection pool, or its own scaling.

## Alternatives considered
- **Keep the fixed pipeline and add branches per source:** grows into a hand-written router;
  every new source touches every step.
- **Plain function tools without MCP:** less code now, but no standard boundary, so splitting a
  tool into its own service later means a rewrite.
- **OpenAI Agents SDK:** has MCP support, but its tracing sends run data to OpenAI by default
  and it controls the loop, which makes our limits and step records harder to own.
- **Each MCP server as its own Cloud Run service from day one:** more deploys and cold starts
  for no benefit yet; still free at idle, so we can move to it per server.
