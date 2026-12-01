# ADR-0011: v2 is a separate product path, served from Cloud Run under /v2

- **Status:** Proposed
- **Date:** 2026-12-01
- **Deciders:** @sozuken-max

## Context
SkillUp v1 is live: the frontend at `https://skillup-3fc42.web.app` (Firebase Hosting, deployed
from outside this repo) calls `bq-model`, a separate Cloud Run service. The new backend in
`app/` was first designed to replace `bq-model` behind the v1 frontend, which forced it to copy
v1's request and event formats. We want v2 designed cleanly, built as small working revisions
with few dependencies, and running next to v1 without either constraining the other. ADR-0002
left open how the frontend is hosted and talks to the API.

## Decision
- **Two independent paths:**
  - **v1:** the site at `https://skillup-3fc42.web.app/` plus `bq-model`. Frozen: no new
    requirements and no changes from this repo. It runs until the owner decides to retire it;
    that decision is not tied to any v2 requirement.
  - **v2:** built from this repo as one Cloud Run service that serves its own page, API and
    later the admin console.
- **v2 owes v1 nothing.** No v2 requirement may require v1's request fields, event formats,
  endpoints or behaviour. v1 code may be read for knowledge (for example the jobs table column
  notes), never imported.
- **MVP: served straight from Cloud Run** at its own URL
  (`https://skillup-v2-<id>.<region>.run.app/v2/`). No Firebase Hosting change, no dependency on
  the v1 Hosting config.
- **Every route lives under `/v2`** from day one (`/v2/`, `/v2/api/...`, `/v2/admin/...`,
  `/v2/healthz`), so URLs don't change when v2 later moves behind Hosting.
- **Phase 2: behind Firebase Hosting.** One rewrite in the v1 Hosting config sends every path
  under `/v2` on `skillup-3fc42.web.app` to the v2 service. Because of the rules below, that move
  needs no code change.
- **Rules that keep the Hosting move a config change:**
  - Agent runs finish within 55 seconds at most (REQ-001); Hosting ends rewritten requests after
    60 seconds.
  - Any cookie v2 relies on is named `__session`, the only cookie Hosting forwards.
  - API and HTML responses send `Cache-Control: no-store`; versioned static files send long cache
    lifetimes, so Hosting's CDN can't serve stale API answers.
- **Shared on purpose:** the Firebase project and its users (ADR-0004), and the jobs data in
  BigQuery (read-only for both).

## Consequences
- The MVP has a long `run.app` URL until phase 2.
- When sign-in is added, the Cloud Run domain must be added to Firebase Auth's authorized
  domains (a console setting, not a new Firebase project or deploy).
- Cloud Run streams responses and allows long requests, so the MVP has no Hosting limits to work
  around. Whether Hosting passes streamed responses through is checked when moving in phase 2;
  if it doesn't, chat keeps calling the Cloud Run URL directly, with CORS allowing only the site.
- A v1 comment says Cloud Run intercepts `/healthz`. v2 serves `/v2/healthz`, and the definition
  of done means that path.
- In phase 2 the v1 Hosting deploy must keep the `/v2` rewrite; this goes into
  `docs/runbook.md` then.

## Alternatives considered
- **Replace `bq-model` behind the v1 frontend:** ties v2's design to v1's formats; that was the
  earlier plan and is what this ADR undoes.
- **Firebase Hosting rewrite from the start:** the URL v2 should end up with, but it needs a
  change in the v1 Hosting config outside this repo and adds the 60-second cap before anything
  works.
- **v2 frontend as static files in the same Hosting release as v1:** every v2 frontend deploy
  would have to redeploy v1's files too.
- **A second Hosting site (e.g. `skillup-v2.web.app`):** clean and free, but not the `/v2` path
  the owner wants; remains a fallback.
