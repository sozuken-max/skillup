---
id: REQ-004
title: v2 web app at /v2 with the chat page
status: draft        # draft | approved | deprecated
owner: "@sozuken-max"
issue: 0             # GitHub issue number that tracks the work
---

## Problem
SkillUp v2 needs its own front door at `https://skillup-3fc42.web.app/v2/`, separate from v1
(ADR-0011), where users can sign in and talk to Mya and see what she looked up. It also has to
prove the hosting set-up works end to end (rewrite, streaming, caching) before more v2 features
are built on it.

## Acceptance criteria
- **AC-1**: `GET /v2/` returns the v2 chat page from the v2 Cloud Run service. `GET /v2/healthz` returns 200 with `{"status": "ok"}` without touching dependencies; `GET /v2/readyz` returns 200 only when BigQuery answers a metadata call within 3 seconds, otherwise 503.
- **AC-2**: A signed-out visitor sees a sign-in screen using the existing Firebase project; after signing in, the chat page sends the user's ID token with every `/v2/api/` call.
- **AC-3**: The chat page sends the message and the last 12 turns to `POST /v2/api/chat` and renders events as they arrive: each `tool_call` as a step line (tool and main arguments), each `tool_result` as a row count with an expandable table and the SQL if any, then the answer.
- **AC-4**: On staging, through Firebase Hosting, the first `tool_call` or `done` event of a chat reaches the browser before the run ends (checked by a browser test with a tool that waits 5 seconds). If Hosting buffers the stream, the page uses the Cloud Run URL for chat instead (ADR-0011), and this test passes against that.
- **AC-5**: Static files under `/v2/static/` have content-hashed names and `Cache-Control: public, max-age=31536000, immutable`; HTML pages have `Cache-Control: no-store`.
- **AC-6**: A browser test that records every network request from `/v2/` pages finds none to v1 paths or to `bq-model`.
- **AC-7**: A response of 401, 429, 504 or a dropped connection shows a plain message for that case (sign in again, slow down, took too long, connection lost) and a retry button that resends the last message.
- **AC-8**: At 360 px wide the page has no horizontal scroll and the message box stays visible while the answer streams (browser test).

## Personal data
The user's messages and Mya's answers are kept in the page's memory only, not in browser storage,
and are gone when the tab closes. The ID token is handled by the Firebase SDK. Server-side
storage of runs is REQ-002.

## Out of scope
- The chat API and agent: REQ-001. The admin console: REQ-002.
- Any change to v1 pages. The one-time `/v2` rewrite in the v1 Hosting config is an owner task
  (ADR-0011), not part of this requirement's code.
- CV upload and job matching: later requirements.

## Open questions
- Frontend stack: server-rendered pages with htmx (same as the admin console, no build step) or a
  JavaScript framework? The proposal is server-rendered with a small script for streaming.
- Look and feel: reuse v1's styling, or a new design?
- Anonymous chat (see REQ-001): if allowed, AC-2's sign-in screen becomes optional.
- Where does the v1 Hosting config live, and who adds the `/v2` rewrite?
