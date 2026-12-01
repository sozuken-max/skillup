---
id: REQ-001
title: v2 chat MVP - chat page, streaming API and reasoning loop
status: approved        # draft | approved | deprecated
owner: "@sozuken-max"
issue: 19            # GitHub issue number that tracks the work
---

## Problem
SkillUp v2 needs a working chat with Mya on its own Cloud Run service (ADR-0011): a page to talk
to her, an API that streams what she is doing, and a reasoning loop that can call MCP tools
several times, read the results and decide what to do next, inside fixed time and cost limits
(ADR-0008). The first data tool comes in REQ-002; this requirement delivers the page, the API
and the loop, tested with a test-only MCP server.

## Acceptance criteria
<!-- Limit values are defaults from app/config/agent.yaml; ceilings are in code. -->
- **AC-1**: `GET /v2/` returns the chat page from the v2 service. `GET /v2/healthz` returns 200 with `{"status": "ok"}` without calling any dependency.
- **AC-2**: `POST /v2/api/chat` with `{"message": "...", "history": [{"role": "user"|"assistant", "content": "..."}]}` returns `application/x-ndjson`, one JSON event per line, each with a `type`. The first event is `run` with `run_id`; the last is exactly one `done` (`answer`, `run_id`, `end_reason`) or `error`.
- **AC-3**: A `message` that is empty or longer than 2,000 characters, a role other than `user` or `assistant`, or an unknown field gets 422 with no LLM call. Only the last 12 history turns are used, each cut to 800 characters.
- **AC-4**: A client IP that started 20 runs in the last 60 minutes on the same instance gets 429 with no LLM call.
- **AC-5**: With a test MCP server offering an `echo` tool and recorded LLM responses that call it twice and then answer, the agent makes exactly 3 LLM calls and 2 MCP `tools/call` requests, emits a `tool_call` (`tool`, `arguments`) and a `tool_result` (`tool`, `content`, `error`) event for each, and ends with `done`. Each tool result reaches the model inside the delimited data section defined in `app/prompts/chat/`.
- **AC-6**: A recorded LLM response that answers without tool calls produces `done` after exactly one LLM call and no MCP call.
- **AC-7**: When a run reaches 45 seconds, 6 LLM calls, 8 tool calls, 30,000 total tokens or $0.02 estimated cost without an answer, no further LLM or tool call is made, and the run ends with `done` whose `answer` is the text of `app/prompts/chat/limit_reached.md` and whose `end_reason` names the limit.
- **AC-8**: Limits and the model are read from `app/config/agent.yaml` at startup. Startup fails if a limit is above its ceiling in code (55 s, 12 LLM calls, 20 tool calls, 100,000 tokens, $0.10) or the model is not a dated snapshot in the allowlist in code. The default model is the cheapest allowlisted snapshot that passes REQ-002's evals.
- **AC-9**: The system prompt is read from `app/prompts/chat/system.md`. Changing that file changes the prompt sent to the model with no code change.
- **AC-10**: Each LLM call writes one structured log line with `run_id`, model, input and output tokens, latency and estimated cost. No log line contains message, history or answer text.
- **AC-11**: An `error` event carries only `message` (a fixed generic text) and `run_id`, never exception text or stack traces.
- **AC-12**: Responses from `/v2/api/` and the HTML page have `Cache-Control: no-store`.
- **AC-13**: The page renders events as they arrive: each tool call as a step line, then the answer. A 422, 429, 500 or dropped connection shows a plain message for that case and a retry button that resends the last message. At 360 px wide there is no horizontal scroll (browser test).
- **AC-14**: A browser test that records every request made by the `/v2/` page finds none to v1 paths or `bq-model`.

## Personal data
The user's messages and Mya's answers are sent to OpenAI (ADR-0006) and kept in the page's memory
only, not in browser storage; they are gone when the tab closes. The server stores nothing and
logs only IDs and counts. Tests use synthetic messages.

## Out of scope
- Data tools: REQ-002. Admin console and stored runs: REQ-003. Semantic search: REQ-004.
- Sign-in. The owner accepted an MVP without sign-in; it is protected by the per-IP limit, Cloud
  Run's maximum of 3 instances and the $5 monthly OpenAI cap (ADR-0006, ADR-0007). Sign-in is a
  later requirement, due before the link is shared publicly.
- Serving through Firebase Hosting at `skillup-3fc42.web.app/v2` (phase 2, ADR-0011).

## Open questions
None.
