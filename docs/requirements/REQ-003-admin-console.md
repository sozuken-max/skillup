---
id: REQ-003
title: Admin console for agent runs, prompts and limits
status: draft        # draft | approved | deprecated
owner: "@sozuken-max"
issue: 0             # GitHub issue number that tracks the work
---

## Problem
When Mya gives a poor answer, the team can't see which tools it called, what data came back or
which prompt version it used. Changing a prompt or limit needs a PR and a redeploy, which is
slow when tuning in production. Admins need to inspect every step of a run and adjust prompts
and limits on production safely, with history and undo (ADR-0009).

## Acceptance criteria
- **AC-1**: Every `/v2/admin` page and `/v2/admin/api` endpoint returns 401 without a valid Firebase ID token (header, or the `__session` cookie for pages) and 403 with a token that lacks the custom claim `admin: true`. `scripts/grant_admin.py` sets or removes the claim for one user.
- **AC-2**: Every chat run (REQ-001, REQ-002) stores a run record: run ID, internal user ID, start and end time, end reason (`answered`, `limit_<name>`, `error`), config version ID, model, total input and output tokens, estimated cost, and the question.
- **AC-3**: Every run stores its steps in order. An LLM step holds the messages sent, the response text and tool calls, tokens, latency and cost. A tool step holds server, tool, arguments, the result as given to the model, the full row count, any SQL run with its bytes processed, duration and error.
- **AC-4**: `/v2/admin/runs` lists runs newest first, 50 per page, filterable by date range, end reason, user ID and tool used, showing time, user ID, end reason, steps, tokens, cost and the first 80 characters of the question.
- **AC-5**: `/v2/admin/runs/{run_id}` shows every step in order with its timing, tokens and cost, and each tool step's arguments, SQL and returned rows (expandable). It links to the config version the run used.
- **AC-6**: The run and step tables are partitioned by day with a partition expiration of 30 days, so records older than 30 days are deleted automatically. Deleting a user's account deletes their run records, including runs from the last few minutes.
- **AC-7**: `/v2/admin/config` shows each editable item (system prompt and fixed messages, each tool description, each limit, the model, each server and tool on/off) with its file default, its active value and whether they differ.
- **AC-8**: Saving changes creates a new immutable config version with author, time, a required reason (at least 10 characters) and only the changed keys. New runs on every instance use it within 60 seconds. A run already in progress keeps the version it started with.
- **AC-9**: A limit outside its range (minimum 1, maximum the ceiling in code), a model not in the allowlist, an unknown key or a prompt over 20,000 characters is rejected with 422 and nothing is saved.
- **AC-10**: `/v2/admin/config/history` lists versions newest first with author, time and reason, shows the diff of any version against the one before it and against the file defaults, and can activate an earlier version or reset to file defaults. Each of these creates a new version.
- **AC-11**: Before saving, an admin can run a test question against the edited config. The run is stored with end reason prefix `preview`, is shown like any run, and doesn't change the active config.
- **AC-12**: "Export" downloads the active overrides as a zip of files in the repo layout (`app/prompts/...`, `app/config/agent.yaml`), so they can be committed by PR.
- **AC-13**: When the active config differs from the file defaults, every `/v2/admin` page shows a banner naming how many items differ and since when.

## Personal data
Run records hold the user's question, the conversation sent to the model and the answers, which
may contain personal data the user typed. Stored in BigQuery (one region, ADR-0005 and ADR-0010),
readable only by admins, kept 30 days, deleted by partition expiration or with the user's account. Never written to
logs or Cloud Trace. CV text is never stored in run records (ADR-0009). Config versions store the
author's internal user ID, not their email.

## Out of scope
- The chat agent and its SQL tool: REQ-001 and REQ-002. This comes after the v2 MVP.
- Editing hard ceilings, adding new tools or servers, and changing code: these are PRs.
- Usage dashboards and charts beyond the run list.

## Open questions
- ADR-0009 amends ADR-0005 so run records can hold question text. Does the owner accept that, and
  is 30 days the right retention?
- Who gets the admin claim at launch: only the owner, or the whole team?
- Do production edits also apply to staging, or does each environment keep its own versions? The
  proposal is separate versions per environment.
- Should activating a prompt change need a second admin's approval? The proposal is no, given a
  small team, preview runs and one-click revert.
