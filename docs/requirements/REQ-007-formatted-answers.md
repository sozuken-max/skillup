---
id: REQ-007
title: Answers show as formatted Markdown, sanitized
status: approved        # draft | approved | deprecated
owner: "@sozuken-max"
issue: 30            # GitHub issue number that tracks the work
---

## Problem
Mya's answers are shown as plain text, so a comparison the model writes as a table shows up as
pipes and dashes, and bold or lists show as asterisks. Showing the model's output as HTML is a
risk: the output can echo text from job listings, so planted markup could run code in the page.

## Acceptance criteria
- **AC-1**: The page shows the answer's Markdown as formatting: a Markdown table becomes a table with its header and cells, and bold, lists and links render. This holds while the answer streams in and after `done` (browser test with a recorded reply).
- **AC-2**: Formatting is sanitized before it is shown. With a recorded reply containing `<script>`, `<img onerror>`, `<iframe>`, a `javascript:` link and an inline `onclick`, no script runs, none of those elements or attributes are in the page, and no request leaves `/v2/`. Links that remain open in a new tab with `rel="noopener noreferrer nofollow"`.
- **AC-3**: The Markdown and sanitizer libraries are served by v2 at `/v2/vendor/` (pinned copies in the repository), so REQ-001 AC-14 still holds.
- **AC-4**: The system prompt asks for Markdown, with a table when comparing or ranking several items, and no HTML. Steps (tool calls and thinking aloud) stay plain text.

## Personal data
None new. Rendering happens in the browser on text the page already has.

## Out of scope
- Charts and images in answers (images would load from other sites).
- Formatting quality of the model's answers: tuned through the prompt, measured by evals later.

## Open questions
None.
