# ADR-0012: Deploy the v2 MVP by hand from Cloud Shell

- **Status:** Proposed
- **Date:** 2026-12-01
- **Deciders:** @sozuken-max

## Context
`infra/` (Terraform) and `.github/workflows/deploy.yml` set up an automated pipeline: two service
accounts, keyless GitHub-to-Google login (Workload Identity Federation), an image repository,
secrets, a budget alert, and staging plus prod services deployed on every merge to `main`. It
needs a one-time Terraform bootstrap, six GitHub variables and a protected `prod` environment,
and its access model is hard to verify for a one-person MVP. None of it has been applied yet.

## Decision
- **Until the MVP is done, the owner deploys v2 by hand** with one command from Cloud Shell,
  `gcloud run deploy skillup-v2 --source .`, using their own Google account. Cloud Build builds
  the image from the `Dockerfile`. The exact commands are in `docs/runbook.md`.
- **One Cloud Run service, `skillup-v2`**, in `asia-southeast1` next to `bq-model`, with
  `--min-instances 0 --max-instances 3`. No separate staging service for now.
- **One service account, `skillup-v2`**, created by hand, is the only identity v2 runs as. It
  has exactly two roles: `roles/bigquery.jobUser` on the project (run queries) and
  `roles/bigquery.dataViewer` on the jobs table only (read that table). Secrets it needs later
  (the OpenAI key) are granted one by one. It never runs as the default compute account, which
  usually has broad edit rights.
- **Set by hand in the console:** a billing budget with email alerts, and BigQuery's
  "query usage per day" quota of 30 GB (shared with v1, REQ-002).
- **Update: merges to `main` deploy automatically through Cloud Build**, still without Terraform.
  A Cloud Build trigger on this repo, created from the Cloud Run console ("Connect to repo"),
  runs `cloudbuild.yaml` on pushes to `main` that change v2 files only (included files:
  `app/**`, `Dockerfile`, `.dockerignore`, `pyproject.toml`, `uv.lock`, `cloudbuild.yaml`). It
  builds the image, replaces only the image and `APP_VERSION`, and checks `/v2/healthz`. v1's own
  trigger includes only `bq-model/**`, so neither deploys on the other's changes. The manual
  command stays for the first deploy and as a fallback.
- **`deploy.yml` runs only when started by hand** (`workflow_dispatch`), so merges don't show
  failing deploys. `infra/` stays in the repo, unused, for when the pipeline is switched on.
- **Checks before each deploy stay the same:** every CI check is green on `main`, and the
  `Image` workflow has built and started the image.

## Consequences
- Nothing new to understand about access: the owner's own account deploys, and v2 runs as one
  read-only account.
- No automatic staging step or prod approval gate. Bad deploys are undone by moving traffic back
  to the previous revision (runbook).
- `--source` deploys create a Cloud Storage bucket for uploaded source and an Artifact Registry
  repository (`cloud-run-source-deploy`). Images there count against the free 0.5 GB, so the
  runbook sets a cleanup policy on it once.
- The definition of done's "deployed to staging" means "deployed with the runbook command and
  `/v2/healthz` passes" until the pipeline is switched on.
- Revisit when a second person deploys, when deploys become frequent, or before real user data
  is stored: then apply `infra/` and switch `deploy.yml` back to deploying on merge.

## Alternatives considered
- **Apply `infra/` now:** the right end state, but more set-up and access to understand than the
  MVP needs.
- **GitHub deploy with a downloaded service-account key:** simple to wire up, but a long-lived key
  stored in GitHub is the riskiest kind of credential.
