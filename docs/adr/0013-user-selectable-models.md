# ADR-0013: Users choose from a short list of allowlisted models

- **Status:** Proposed
- **Date:** 2026-12-01
- **Deciders:** @sozuken-max

## Context
ADR-0006 pins one model by a dated snapshot ID. Three things changed: the owner wants users to
pick stronger reasoning models for hard questions; OpenAI's current models (GPT-6.x, GPT-5.6)
are published as fixed snapshot IDs without dates (`gpt-6.2-sol`); and the pinned
`gpt-4o-mini-2024-07-18` is deprecated, shutting down on Jan 14, 2027 (replacement `gpt-6-luna`).

## Decision
- **Options, not raw model names.** `app/config/agent.yaml` lists a few options (id, label,
  description, model, reasoning effort, output-token limit), one of them the default. The page
  offers these; a request may name an option, never a model.
- **Allowlist in code.** `app/modules/chat/config.py` holds the models an option may use, with
  their prices and supported reasoning efforts. Only models listed at **$10 or less per 1M output
  tokens** are allowed, so the most expensive models can't be configured. Adding one is a PR.
- **Pinning.** An allowlisted ID must be a fixed snapshot as OpenAI lists it: a dated ID where
  OpenAI publishes one, otherwise the model ID OpenAI lists as its own (only) snapshot. Never a
  family alias such as `gpt-5.6` that OpenAI documents as routing to another model.
- **Starting options:** Fast (GPT-6 Luna, no reasoning, default), Reasoning (GPT-5.6 Luna) and
  Deep reasoning (GPT-6.2 Sol, low effort).
- **Two OpenAI APIs.** Chat Completions rejects a reasoning effort together with tools for current
  models (found in production: HTTP 400 on `reasoning_effort`). Options that reason use the
  Responses API with `store: false`; Fast (reasoning off) stays on Chat Completions. Both sit
  behind the same wrapper interface. A real-request smoke test in CI, run only when model
  settings or the wrapper change, catches this class of error before it ships.
- **Shared limits.** The per-run limits (time, calls, tokens, cost) apply to every option; the
  default cost limit per run rises from $0.02 to $0.06 so reasoning runs can finish.
- **Retirement check.** CI checks with zero tokens that every configured model is still
  available, so a shutdown breaks a build, not the live chat.

## Consequences
- Better answers on demand, at up to about 20x the per-token output price of the default.
- The $5 monthly OpenAI cap now buys fewer questions when users pick Deep reasoning. Revisit with
  sign-in and per-user budgets.
- Evals can run per option; thresholds apply to the default option.
- Supersedes ADR-0006's "dated snapshot ID" wording and its single-model assumption.

## Alternatives considered
- **Free-text model field:** any model, any price; unacceptable without per-user budgets.
- **Responses API now:** lets GPT-6 Luna reason with tools, but means a second LLM wrapper; worth
  it only if evals show the Fast option needs it.
- **One stronger default model:** simpler, but makes every question cost more.
