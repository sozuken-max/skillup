# ADR-0008: Chat agent that reaches data only through MCP tool servers

- **Status:** Proposed
- **Date:** 2026-12-01
- **Deciders:** @sozuken-max

## Context
In v1, the chatbot "Mya" lives in `bq-model/`, a separate Flask service. It runs a fixed pipeline: one
LLM call writes BigQuery SQL (or a canned reply), a keyword blocklist checks it, BigQuery runs it,
an optional "broaden" retry runs, and a second LLM call summarises the rows. The model cannot
choose tools, call more than one, or use any source but one table. Adding web access, a semantic
search store or the app's own database would mean rewriting that pipeline each time. The SQL
guard is a keyword list with no bytes cap, which conflicts with ADR-0007.

v2 is built separately in this repo and doesn't change or depend on v1 (ADR-0011).

## Decision
- **Build the chat agent in `app/`** as part of v2 (ADR-0011).
- **Agent loop** in `app/modules/chat/`: the LLM is offered a list of tools, it either answers or
  calls tools, the results are added to the conversation, and this repeats until it answers or a
  limit is hit (steps, tool calls, tokens, wall-clock time, estimated cost). Limits have defaults
  in a config file and hard ceilings in code (REQ-001). We write this loop ourselves (about 200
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
  - `jobs_bq` (REQ-002, the MVP): one tool, `run_readonly_sql`, guarded by a deterministic
    sqlglot checker (one read-only query, jobs table only), a dry run, `maximum_bytes_billed`,
    per-run and row caps; plus the schema and column notes as a resource. The column notes start
    from what v1 learned about the jobs table, copied into v2, never imported. Structured tools
    (`search_jobs`, `job_stats`) are added only if evals show raw SQL isn't enough.
  - `jobs_semantic` (REQ-004, phase 2): semantic job search with BigQuery's `AI.SEARCH` over embeddings
    that BigQuery generates and keeps in sync (ADR-0010).
  - Later, each with its own requirement: `web` (search and fetch), `app_db` (courses, skills,
    user profile).
- **API contract:** v2 defines its own chat event stream at `/v2/api/chat` (REQ-001), with no
  compatibility with v1's formats.

## Consequences
- Adding a data source means writing one MCP server and enabling it in config; the agent, the
  LLM wrapper and the API contract don't change.
- More LLM calls per question than today in the worst case, bounded by the step and cost limits.
  Simple questions take one or two calls, as today.
- Runtime dependencies are kept to a minimum, each with its reason in the PR: `fastapi` and
  `uvicorn` (ADR-0001), `mcp` (protocol), `openai` (ADR-0006), `google-cloud-bigquery` (jobs
  table), `sqlglot` (SQL checking, no dependencies of its own). Later: `jinja2` with the admin
  console. Sign-in, when added, verifies Firebase ID tokens with `google-auth`, which
  `google-cloud-bigquery` already installs, instead of `firebase-admin`.
- No JavaScript build: the v2 page is plain HTML with one small script.
- BigQuery is billed per byte scanned. The per-query cap keeps worst-case use well inside the free
  monthly allowance; REQ-002 adds a BigQuery row to `docs/cost.md`.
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
