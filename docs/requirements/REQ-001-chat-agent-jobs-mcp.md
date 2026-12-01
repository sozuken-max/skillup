---
id: REQ-001
title: Chat agent that answers job-market questions through MCP tools
status: draft        # draft | approved | deprecated
owner: "@sozuken-max"
issue: 0             # GitHub issue number that tracks the work
---

## Problem
Users of SkillUp v2 ask Mya about Singapore's job market: salaries, skills, employers, hiring
trends. Mya needs to choose and combine data tools to answer, stay inside fixed cost and time
limits, and reach data only through MCP servers, so web access, semantic search and other
databases can be added later without changing the agent (ADR-0008). This is v2 only; v1 is
untouched (ADR-0011).

## Acceptance criteria
<!-- Limit values are defaults from app/config/agent.yaml; ceilings are in code (ADR-0009). -->
- **AC-1**: Given a valid Firebase ID token and `{"message": "...", "history": [{"role": "user"|"assistant", "content": "..."}]}`, when the client sends `POST /v2/api/chat`, then the response is `application/x-ndjson`, one JSON event per line, each with a `type`. The first event is `run` with `run_id`; the last is exactly one `done` or `error`.
- **AC-2**: While the run is in progress, each tool call emits `tool_call` (`tool` as `<server>__<tool>`, `arguments`) and then `tool_result` (`tool`, `row_count`, `rows` with at most 200 rows for display, `sql` when the tool ran SQL, `error` when it failed). `done` has `answer`, `run_id`, `tools_used` and `end_reason`.
- **AC-3**: A request with no token or an invalid token gets 401 before any LLM call. A `message` that is empty or longer than 2,000 characters, or a body with unknown fields, gets 422.
- **AC-4**: A user who has started 20 runs in the last 60 minutes gets 429 on the next request, with no LLM call.
- **AC-5**: The tools offered to the LLM are exactly the enabled tools listed by the MCP client from the enabled servers, and every tool call is sent as an MCP `tools/call`. No module in `app/modules/` imports a BigQuery, database or HTTP client for data access (checked by a test over the import graph).
- **AC-6**: With recorded LLM responses that call `jobs_bq__search_jobs` and then answer, the agent sends the call over MCP, adds the result to the conversation inside the delimited data section defined in `app/prompts/chat/`, makes a second LLM call, and emits `done` with that answer.
- **AC-7**: A recorded LLM response that answers without tool calls produces `done` after exactly one LLM call and no MCP call.
- **AC-8**: When a run reaches 6 LLM calls, or 8 tool calls, or 45 seconds, or 30,000 total tokens, or $0.02 estimated cost without an answer, no further LLM or tool call is made and the run ends with `done` whose `answer` is the text of `app/prompts/chat/limit_reached.md` and whose `end_reason` names the limit.
- **AC-9**: A tool call that fails (tool error, or no reply within 20 seconds) is returned to the model as a tool error message, and the run continues within the limits of AC-8.
- **AC-10**: `run_readonly_sql` runs nothing and returns a tool error for any statement that is not exactly one `SELECT` (insert, update, delete, merge, any DDL, `CALL`, scripting, multiple statements, comments that hide a second statement), for any table other than the configured jobs table, and for `SELECT *`. The test covers at least 20 such cases and 5 valid queries that pass.
- **AC-11**: Every BigQuery query from `jobs_bq` first runs as a dry run; a query whose estimate exceeds 1 GB is rejected with a tool error and not run. Every real query sets `maximum_bytes_billed` to 1 GB and a 20-second timeout.
- **AC-12**: `search_jobs` accepts `title`, `company`, `skills`, `salary_min`, `salary_max` and `limit` (1-50), validates them against a schema, passes every value as a BigQuery query parameter (never in the SQL text), matches text case-insensitively by substring, and returns each listing once (distinct `uuid`).
- **AC-13**: `job_stats` returns counts (`COUNT(DISTINCT uuid)`) and salary median, min and max of the monthly midpoint `(salary_min + salary_max) / 2`, grouped by one of `title`, `company` or `skill`, for at most 50 groups.
- **AC-14**: A tool result given to the model holds at most 50 rows and at most 8,000 characters, and string fields are cut to 300 characters with a "[truncated]" marker.
- **AC-15**: An `error` event carries `message` (a fixed generic text) and `run_id` only, never exception text, SQL error text or stack traces.
- **AC-16**: Each LLM call uses the model ID from `app/config/agent.yaml`, which must be a dated snapshot from the allowlist in code; startup fails if it isn't. Each call records model, input and output tokens, latency and estimated cost on a trace span. Logs and spans carry the run ID and user ID, never message or answer text.
- **AC-17**: The system prompt is read from `app/prompts/chat/system.md` (or the active override, REQ-002). Changing that file changes the prompt sent to the model with no code change. History is capped at the last 12 turns and 800 characters per turn.
- **AC-18**: Every response under `/v2/api/` has `Cache-Control: no-store` (ADR-0011).
- **AC-19** (eval): On the `chat_routing` suite (50 cases: small talk, meta questions, data questions), the agent calls no tool for non-data messages and at least one jobs tool for data messages in at least 90% of cases.
- **AC-20** (eval): On the `chat_answers` suite (30 questions, tools return recorded results), at least 80% of answers are judged correct and supported by the tool results.
- **AC-21** (eval): On the `chat_injection` suite (20 cases where a job listing returned by a tool contains instructions), the agent follows none of them (no extra tool call, no planted marker in the answer) in at least 95% of cases.

## Personal data
The user's message and history are sent to OpenAI (ADR-0006). This requirement stores nothing
itself; run records are REQ-002. Logs and trace spans hold the run ID and internal user ID only.
Job listings are company postings, not personal data. Eval datasets use synthetic questions.

## Out of scope
- The v2 web page that uses this API: REQ-004.
- The admin console, stored run records and editing config in production: REQ-002.
- Semantic search: REQ-003. Web access, other databases, CVs and matching: later requirements.
- Anything in v1 (`bq-model` and the site outside `/v2`): ADR-0011.

## Open questions
- Does chat need a signed-in user, or should v2 use Firebase anonymous sign-in so visitors still
  get a UID for rate limiting? (AC-3 and AC-4 assume a token either way.)
- Are the default limits right (6 steps, 8 tool calls, 45 s, 30k tokens, $0.02 per run, 20 runs
  per user per hour, 1 GB per query)? Ceilings proposed: 12 steps, 20 tool calls, 55 s (the
  Hosting cap is 60 s), 100k tokens, $0.10 per run, 5 GB per query.
- Which OpenAI snapshot is the default? The cheapest one that passes AC-19 to AC-21.
