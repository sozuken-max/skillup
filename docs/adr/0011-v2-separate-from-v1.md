# ADR-0011: v2 is a separate product path at /v2 on the existing site

- **Status:** Proposed
- **Date:** 2026-12-01
- **Deciders:** @sozuken-max

## Context
SkillUp v1 is live: the frontend at `https://skillup-3fc42.web.app` (Firebase Hosting, deployed
from outside this repo) calls `bq-model`, a separate Cloud Run service. The new backend in
`app/` (ADR-0001, ADR-0002, ADR-0008) was being designed to replace `bq-model` behind the v1
frontend, which forced it to copy v1's request and event formats. We want v2 to be designed
cleanly and to run next to v1 without either one constraining the other. ADR-0002 left open how
the frontend is hosted and talks to the API.

## Decision
- **Two independent paths on one site:**
  - **v1:** everything under `https://skillup-3fc42.web.app/` except `/v2`, plus `bq-model`.
    Frozen: no new requirements, no changes from this repo. It keeps running until the owner
    decides to retire it; that decision is not tied to any v2 requirement.
  - **v2:** everything under `https://skillup-3fc42.web.app/v2/`, built from this repo: the v2
    web frontend, the API at `/v2/api/...`, the admin console at `/v2/admin/...`.
- **v2 owes v1 nothing.** No v2 requirement may require v1's request fields, event formats,
  endpoints or behaviour. v1 code may be read for knowledge (for example the jobs table column
  notes), never imported.
- **Routing:** the v1 Hosting config gets one rewrite, added once by the owner: every path under
  `/v2` goes to the v2 Cloud Run service (`"run": {"serviceId": "skillup-v2", "region": ...}`).
  That service serves the v2 frontend, API and admin pages itself, with all routes under the
  `/v2` prefix, because Hosting forwards the full path. After that, v2 deploys never touch the
  Hosting release, so they can't break v1, and v1 deploys can't break v2 as long as they keep
  that rewrite.
- **Same origin:** the v2 frontend and API share `skillup-3fc42.web.app`, so no CORS is needed.
- **Shared on purpose:** the Firebase project and its users (ADR-0004), and the jobs data in
  BigQuery (read-only for both).

## Consequences
- **60-second cap:** Firebase Hosting ends any rewritten request after 60 seconds. The agent's
  run time limit (REQ-001) has a ceiling of 55 seconds and a default of 45.
- **Streaming through Hosting is unverified.** The first v2 requirement includes a test on
  staging that a streamed chat response arrives in pieces through `/v2`. If Hosting buffers it,
  the v2 frontend sends chat requests to the Cloud Run URL directly, with CORS allowing only the
  site's origin, and everything else stays under `/v2`.
- **Cookies:** Hosting forwards only the cookie named `__session` to Cloud Run. Any cookie the
  v2 app relies on (for example the admin console's sign-in) must use that name.
- **Caching:** Hosting's CDN can cache responses. v2 sets `Cache-Control: no-store` on API and
  admin responses and long cache lifetimes on versioned static files, so page loads rarely wake
  the service.
- **Health check path:** a v1 comment says Cloud Run intercepts `/healthz`. v2 serves its checks
  at `/v2/healthz` and `/v2/readyz`, and the definition of done means `/v2/healthz`.
- The v1 Hosting config lives outside this repo. Its deploy must keep the `/v2` rewrite; this is
  noted in `docs/runbook.md` with the first v2 deploy.

## Alternatives considered
- **Replace `bq-model` behind the v1 frontend:** ties v2's design to v1's formats; that was the
  earlier plan and is what this ADR undoes.
- **Deploy the v2 frontend as static files in the same Hosting release:** each v2 frontend
  deploy would have to redeploy v1's files too, coupling the two.
- **A second Hosting site (e.g. `skillup-v2.web.app`):** cleanest isolation and free, but not
  the `/v2` path the owner asked for. It remains the fallback if the rewrite causes problems.
