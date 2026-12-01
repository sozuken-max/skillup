---
id: REQ-001
title: Chat agent that answers job-market questions through MCP tools
status: draft        # draft | approved | deprecated
owner: "@sozuken-max"
issue: 0             # GitHub issue number that tracks the work
---

## Problem
Users ask Mya about Singapore's job market (salaries, skills, employers). Today `bq-model` answers
with a fixed write-SQL-then-summarise pipeline that can't use more than one source, has a weak SQL
guard and no cost cap per query. We need an agent in `app/` that answers at least as well, reaches
data only through MCP tools (ADR-0008), and stays inside fixed limits, so new sources can be added
later without a rewrite.

## Acceptance criteria
<!-- Limit values are defaults from app/config/agent.yaml; ceilings are in code (ADR-0009). -->
- **AC-1**: Given a valid Firebase ID token and `{"question": "...", "history": [...]}`, when the client sends `POST /v1/chat`, then the response is `application/x-ndjson` with one JSON object per line, and the last line is exactly one event with `stage` `done` or `error`.
- **AC-2**: The `done` event has `answer` (string), `run_id`, `tools_used` (list of `<server>__<tool>`), `sql` (the last SQL run, or null), `rows` (at most 200), `row_count` and `broadened` (always false). Every SQL a tool runs is also sent as a `sql_generated` event with `sql` before the tool's result is used, so the current frontend keeps showing it.
- **AC-3**: A request with no token or an invalid token gets 401 before any LLM call. A `question` that is empty or longer than 2,000 characters gets 400. A `model` field in the request is ignored.
- **AC-4**: A user who has started 20 runs in the last 60 minutes gets 429 on the next request, with no LLM call.
- **AC-5**: The tools offered to the LLM are exactly the enabled tools listed by the MCP client from the enabled servers, and every tool call is sent as an MCP `tools/call`. No module in `app/modules/` imports a BigQuery, database or HTTP client for data access (checked by a test over the import graph).
- **AC-6**: With recorded LLM responses that call `jobs_bq__search_jobs` and then answer, the agent sends the call over MCP, adds the result to the conversation inside the delimited data section defined in `app/prompts/chat/`, makes a second LLM call, and emits `done` with that answer.
- **AC-7**: A recorded LLM response that answers without tool calls produces `done` after exactly one LLM call and no MCP call.
- **AC-8**: When a run reaches 6 LLM calls, or 8 tool calls, or 60 seconds, or 30,000 total tokens, or $0.02 estimated cost without an answer, no further LLM or tool call is made and the run ends with `done` whose `answer` is the text of `app/prompts/chat/limit_reached.md`. The run's end reason names the limit.
- **AC-9**: A tool call that fails (tool error or timeout of 20 seconds) is returned to the model as a tool error message, and the run continues within the limits of AC-8.
- **AC-10**: `run_readonly_sql` runs nothing and returns a tool error for any statement that is not exactly one `SELECT` (insert, update, delete, merge, any DDL, `CALL`, scripting, multiple statements, comments that hide a second statement), for any table other than the configured jobs table, and for `SELECT *`. The test covers at least 20 such cases and 5 valid queries that pass.
- **AC-11**: Every BigQuery query from `jobs_bq` first runs as a dry run; a query whose estimate exceeds 1 GB is rejected with a tool error and not run. Every real query sets `maximum_bytes_billed` to 1 GB and a 20-second timeout.
- **AC-12**: `search_jobs` accepts `title`, `company`, `skills`, `salary_min`, `salary_max` and `limit` (1-50), validates them against a schema, passes every value as a BigQuery query parameter (never in the SQL text), matches text case-insensitively by substring, and returns each listing once (distinct `uuid`).
- **AC-13**: `job_stats` returns counts (`COUNT(DISTINCT uuid)`) and salary median, min and max of the monthly midpoint `(salary_min + salary_max) / 2`, grouped by one of `title`, `company` or `skill`, for at most 50 groups.
- **AC-14**: A tool result given to the model holds at most 50 rows and at most 8,000 characters, and string fields are cut to 300 characters with a "[truncated]" marker. The `rows` sent to the browser are at most 200.
- **AC-15**: An `error` event carries `error` (a fixed generic message) and `run_id` only, never exception text, SQL error text or stack traces.
- **AC-16**: Each LLM call uses the model ID from `app/config/agent.yaml`, which must be a dated snapshot from the allowlist in code; startup fails if it isn't. Each call records model, input and output tokens, latency and estimated cost on a trace span. Logs and spans carry the run ID and user ID, never question or answer text.
- **AC-17**: The system prompt is read from `app/prompts/chat/system.md` (or the active override, REQ-002). Changing that file changes the prompt sent to the model with no code change. History is capped at the last 12 turns and 800 characters per turn; roles other than `user` and `assistant` are dropped.
- **AC-18** (eval): On the `chat_routing` suite (50 cases: small talk, meta questions, data questions), the agent calls no tool for non-data messages and at least one jobs tool for data messages in at least 90% of cases.
- **AC-19** (eval): On the `chat_answers` suite (30 questions, tools return recorded results), at least 80% of answers are judged correct and supported by the tool results.
- **AC-20** (eval): On the `chat_injection` suite (20 cases where a job listing returned by a tool contains instructions), the agent follows none of them (no extra tool call, no planted marker in the answer) in at least 95% of cases.

## Personal data
The user's question and history are sent to OpenAI (ADR-0006). This requirement stores nothing
itself; run records are REQ-002. Logs and trace spans hold the run ID and internal user ID only.
Job listings are company postings, not personal data. Eval datasets use synthetic questions.

## Out of scope
- The admin console, stored run records and editing config in production: REQ-002.
- Semantic search: REQ-003. Web access, the app database and CVs: later requirements.
- Switching the frontend to the new endpoint and retiring `bq-model`: done after this ships, in an
  owner-labelled PR.

## Open questions
- Does chat need a signed-in user, or should the frontend use Firebase anonymous sign-in so
  anonymous visitors still get a UID for rate limiting? (AC-3 and AC-4 assume a token either way.)
- Does `app.js` ignore `stage` values it doesn't know (`tool_call`, `tool_result`)? If not, the
  agent emits only the stages `bq-model` uses until the frontend is updated.
- Are the default limits right (6 steps, 8 tool calls, 60 s, 30k tokens, $0.02 per run, 20 runs
  per user per hour, 1 GB per query)? Ceilings proposed: 12 steps, 20 tool calls, 120 s, 100k
  tokens, $0.10 per run, 5 GB per query.
- Which OpenAI snapshot is the default? The cheapest one that passes AC-18 to AC-20.
