# ADR-0009: Editable agent configuration and stored agent runs, with an admin console

- **Status:** Proposed
- **Date:** 2026-12-01
- **Deciders:** @sozuken-max

## Context
The chat agent (ADR-0008) is controlled by its system prompt, tool descriptions and loop limits.
The team wants to (a) read and edit these as plain files, (b) see every step of a production run
with the data the tools loaded, and (c) change prompts and limits on production without a
redeploy. Cloud Run's filesystem is per instance and lost on restart, so production edits cannot
be written to files there. ADR-0006 wants prompts versioned and checked by evals. ADR-0005 says
logs and traces carry IDs only.

## Decision
- **Defaults are files in the repo**, changed by PR (evals run as usual):
  - `app/prompts/chat/*.md`: Mya's system prompt and fixed messages (e.g. step limit reached).
  - `app/prompts/tools/<server>__<tool>.md`: the tool descriptions the model sees. A file here
    replaces the description the MCP server provides.
  - `app/config/agent.yaml`: loop limits, the model (from an allowlist of pinned snapshot IDs),
    and which servers and tools are enabled.
- **Hard ceilings live in code** (for example at most 12 steps, $0.10 per run). Nothing at runtime
  can go above them; raising one is a PR.
- **Production edits are versioned overrides in BigQuery** (ADR-0010). Each save creates an immutable config
  version (author, time, required reason, the changed keys only). The effective config is file
  defaults plus the active version. Instances re-read it at most every 30 seconds; a run uses one
  version from start to end and records its ID. History, diff, revert and "reset to file
  defaults" are built in.
- **Drift is visible.** The console shows which values differ from the repo files and can export
  them as files in the repo layout, so a change that worked is committed by PR and evals run on
  it. An override is meant to be temporary.
- **Run records are stored in BigQuery** (ADR-0010): one row per run (user ID, times, end
  reason, config version, model, tokens, estimated cost) and one row per step (LLM input and
  output, tool calls with arguments, the result given to the model, row counts, timings, errors).
- **This amends ADR-0005 for run records only.** They hold the user's question and the answers,
  which can contain personal data. They are kept 30 days (partition expiration), deleted with the
  user's account, readable only by admins, and kept out of logs and Cloud Trace, which still
  carry IDs only. CV text never goes into run records: once CV features exist, a tool that reads
  a CV returns a document ID in the record instead of the text.
- **Admin console** at `/v2/admin` (ADR-0011), served by the same FastAPI app as server-rendered
  pages (Jinja2 and htmx, no frontend build). Sign-in is Firebase (ADR-0004), carried in the
  `__session` cookie because Firebase Hosting forwards no other cookie. Access needs the custom claim
  `admin: true`, granted only by the owner with a script.

## Consequences
- Prompts are easy to find and edit (plain Markdown), and production can be tuned in minutes.
- A production prompt edit skips evals until it is exported and merged. Mitigation: a preview run
  before saving, a required reason, one-click revert, and the drift banner.
- New dependency: `jinja2` (admin pages). Storage uses `google-cloud-bigquery`, already needed
  by REQ-001.
- Storage: at about 20 KB per run, 100 runs a day for 30 days is about 60 MB, well inside
  BigQuery's free 10 GB. Partition expiration deletes old runs, so there is no cleanup job.
- The question text is now stored personal data: account deletion (ADR-0005) must cover it.

## Alternatives considered
- **Edit files on the server:** not possible on Cloud Run (per-instance, lost on restart).
- **Environment variables or Secret Manager:** a redeploy per change, no history or diff, no UI.
- **Hosted LLM observability or prompt tools (e.g. Langfuse Cloud, LangSmith):** good UIs, but a
  third party would hold user questions, and self-hosting needs an always-on service (ADR-0007).
  Worth revisiting if our console becomes a burden.
- **Store only IDs in run records:** follows ADR-0005 as written but makes the console useless
  for seeing what the agent actually did.
