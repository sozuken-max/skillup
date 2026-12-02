---
id: REQ-006
title: Users choose Mya's model, including reasoning models
status: approved       # draft | approved | deprecated
owner: "@sozuken-max"
issue: 25            # GitHub issue number that tracks the work
---

## Problem
With one small non-reasoning model, Mya plans data questions poorly (for example it matched
"tech" in job titles and ranked outlier salaries). Users should be able to pick a stronger
reasoning model when a question needs it, while the cheap model stays the default and the
expensive models stay out (ADR-0013). The current model, `gpt-4o-mini-2024-07-18`, shuts down on
Jan 14, 2027, so Mya has to move to current models anyway.

## Acceptance criteria
- **AC-1**: `GET /v2/api/models` returns the model options from `app/config/agent.yaml`, in file order, each with `id`, `label`, `description` and `default` (true for exactly one), and nothing else.
- **AC-2**: `POST /v2/api/chat` accepts an optional `model` naming an option. The run uses that option's model, reasoning effort and output-token limit; without `model` it uses the default option. An unknown option gets 422 with no LLM call. The `run` event includes `model` (the option id).
- **AC-3**: Startup fails unless every option's model is in the allowlist in code, its reasoning effort is one that model supports, its `max_output_tokens` is at most 8,000, option ids are unique and exactly one option is the default. The allowlist only holds models listed at $10 or less per 1M output tokens.
- **AC-4**: Requests to OpenAI carry the option's reasoning effort and an output-token cap. Options that reason go through the Responses API (`reasoning.effort`, `max_output_tokens`, `store: false`), because Chat Completions rejects reasoning together with tools for these models; options without reasoning use Chat Completions (`reasoning_effort`, `max_completion_tokens`). Cost estimates count cached input tokens at the cached price. The per-call log line adds the option, the reasoning effort, cached input tokens and reasoning tokens, and still no message or answer text.
- **AC-5**: The page shows a model picker in the message box with each option's label and description. The chosen option is sent with every message, stays chosen on the next visit in the same browser, and each answer shows which option answered.
- **AC-6**: `scripts/check_openai_models.py` checks, with no tokens used, that the OpenAI key can use every configured model (`GET /v1/models/<id>`), and CI runs it, so a retired model fails a build instead of the live chat.

- **AC-7**: `scripts/smoke_openai_models.py` sends one real request per option, built by the same code Mya uses (tools, the option's reasoning setting, streaming, a finished tool call in the history, output capped at 32 tokens), and fails on any API error. CI runs it only on pull requests that change the model settings, the model wrapper or the script.

## Personal data
None new. The picked option is stored in the browser's local storage (an option id, not personal
data); messages stay in page memory as before.

## Out of scope
- Models priced above $10 per 1M output tokens (GPT-6.2 Astra, GPT-5.6 Sol, Pro models).
- Per-user budgets or sign-in; the OpenAI project's $5 monthly cap still bounds spend (ADR-0006).
- Passing reasoning items back between steps: each step reasons afresh, which costs some extra
  tokens but needs no stored state at OpenAI.
- Reasoning for the Fast option (GPT-6 Luna would need the Responses API too).

## Open questions
None.
