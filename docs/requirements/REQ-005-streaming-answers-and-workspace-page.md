---
id: REQ-005
title: Answers stream word by word, in a workspace-style chat page
status: approved       # draft | approved | deprecated
owner: "@sozuken-max"
issue: 21            # GitHub issue number that tracks the work
---

## Problem
Mya feels slow: the page waits until the whole answer is written before showing anything, so a
reply that takes several seconds looks frozen. The page is also a bare chat box. It should look
like a career workspace, with room for the features to come (CV upload, job explorer, saved
conversations, data sources), without showing features that don't exist yet.

## Acceptance criteria
- **AC-1**: While the model writes an answer, `POST /v2/api/chat` emits `answer_delta` events (`text`) as the pieces arrive, before `done`. Joined in order, the deltas of the final model call equal `done.answer`.
- **AC-2**: With a recorded streamed reply whose second piece is held back, the first `answer_delta` reaches the client before the model call finishes.
- **AC-3**: Text the model writes before asking for tools is shown as a step, not as the answer. Tokens are still counted for every streamed call, so REQ-001's limits and its per-call log line work unchanged.
- **AC-4**: The page shows the answer growing as `answer_delta` events arrive (browser test with a reply streamed in pieces).
- **AC-5**: The page has a sidebar (product name, "New conversation", "Home") and a top bar. Before the first message it shows a start screen: a heading, the message box and three suggested prompts. After the first message the start screen gives way to the conversation, with the message box kept at the bottom.
- **AC-6**: Clicking a suggested prompt sends its text as a message.
- **AC-7**: "New conversation" clears the conversation on screen and in memory: the next request has an empty `history`, and the start screen shows again.
- **AC-8**: Features not built yet (CV upload, My resume, Job explorer, recent conversations, data-source status, enterprise knowledge, account) are present in the page but hidden, each behind one flag in the page script. While its flag is off, none of them is visible or reachable with the keyboard.

## Personal data
None new. Messages stay in the page's memory only (REQ-001); suggested prompts are fixed text.

## Out of scope
- Building the hidden features: CV upload and matching, job explorer, saved conversations, data
  sources and accounts each get their own requirement.
- Cold starts: the first request after the service has been idle still takes a few seconds while
  Cloud Run starts it (min instances 0, ADR-0007).

## Open questions
None.
