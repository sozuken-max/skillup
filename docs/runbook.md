# Runbook

## Deploy v2 (manual, MVP)
v2 is deployed by hand from Cloud Shell until the automated pipeline is switched on (ADR-0012).
Project `skillup-506706`; jobs table `skillup-506706:databricks_mcf_jobs.mcf_jobs` (the same
table v1's `bq-model` reads).

**Once: set up**
```bash
export PROJECT=skillup-506706 REGION=asia-southeast1
export SA=skillup-v2@$PROJECT.iam.gserviceaccount.com
export JOBS_TABLE=skillup-506706:databricks_mcf_jobs.mcf_jobs
gcloud config set project $PROJECT

# The only identity v2 runs as: may run queries, may read the jobs table, nothing else.
gcloud iam service-accounts create skillup-v2 --display-name "SkillUp v2 (read-only)"
gcloud projects add-iam-policy-binding $PROJECT --member serviceAccount:$SA \
  --role roles/bigquery.jobUser --condition None
bq add-iam-policy-binding --member serviceAccount:$SA --role roles/bigquery.dataViewer \
  $JOBS_TABLE
```
Also once, in the console:
- **Billing → Budgets & alerts:** a monthly budget with email alerts (for example $1 and $5).
- **IAM & Admin → Quotas:** BigQuery API, "Query usage per day", set to 30 GB (shared with v1).
- **Artifact Registry → `cloud-run-source-deploy`** (exists after the first deploy): add a
  cleanup policy that keeps the 5 newest images, so storage stays inside the free 0.5 GB.

The OpenAI key already exists in Secret Manager as `openai-api-key` (v1 uses it). Chat (REQ-001)
needs it: let v2 read it and attach it to the service once. Later deploys keep it.
```bash
gcloud secrets add-iam-policy-binding openai-api-key --member serviceAccount:$SA \
  --role roles/secretmanager.secretAccessor
gcloud run services update skillup-v2 --region $REGION \
  --set-secrets OPENAI_API_KEY=openai-api-key:latest
```
Without it the page loads but every chat ends with "Sorry, something went wrong".

**Automatic deploys.** A Cloud Build trigger deploys every push to `main` that changes v2 files,
using `cloudbuild.yaml` (build, deploy, `/v2/healthz` check). See it under Cloud Build →
History. Trigger settings (Cloud Build → Triggers): branch `^main$`; included files `app/**`,
`Dockerfile`, `.dockerignore`, `pyproject.toml`, `uv.lock`, `cloudbuild.yaml`; configuration
"Cloud Build configuration file" at `/cloudbuild.yaml`. v1's trigger must include only
`bq-model/**`.

**Manual deploy** (first deploy, or if the trigger is broken; from an up-to-date `main`)
```bash
export PROJECT=skillup-506706 REGION=asia-southeast1
export SA=skillup-v2@$PROJECT.iam.gserviceaccount.com
git pull
gcloud run deploy skillup-v2 --source . --region $REGION --service-account $SA \
  --min-instances 0 --max-instances 3 --cpu 1 --memory 512Mi --allow-unauthenticated \
  --set-env-vars ENVIRONMENT=prod,APP_VERSION=$(git rev-parse --short HEAD)
curl --fail "$(gcloud run services describe skillup-v2 --region $REGION \
  --format 'value(status.url)')/v2/healthz"
```
The health check prints `{"status":"ok","version":"<commit>"}` with the commit you deployed.

## Roll back a bad deploy
Cloud Run keeps earlier revisions. Send all traffic back to the previous one:
```
gcloud run revisions list --service skillup-v2 --region $REGION
gcloud run services update-traffic skillup-v2 --region $REGION --to-revisions <REVISION>=100
```
Then revert the change on `main` so the next deploy doesn't bring it back.

## Restore the database
Neon's free plan keeps 6 hours of history.
- **Within 6 hours:** Neon console → branch → Restore, to a timestamp before the incident.
  Restore to a new branch first, check it, then switch the `DATABASE_URL` secret to it.
- **Older:** restore from the latest export:
  `pg_restore --no-owner -d "$DATABASE_URL" skillup-YYYYMMDD.dump`.
  Until real user data exists, exports are manual:
  `pg_dump -Fc "$DATABASE_URL" -f skillup-$(date +%Y%m%d).dump`. Never commit dumps.

A migration that fails mid-way: run `alembic downgrade -1` against the same database, fix
the migration, and redeploy.

## Rotate a secret
```
printf '%s' "$NEW_VALUE" | gcloud secrets versions add <SECRET> --data-file=-
gcloud run services update skillup-v2-prod --region $REGION --update-secrets <ENV>=<SECRET>:latest
gcloud secrets versions destroy <OLD_VERSION> --secret <SECRET>
```
Destroy old versions: only 6 active versions are free. For the OpenAI key, also revoke the old
key on the OpenAI dashboard.

## Unexpected cost
1. Billing → Reports, group by SKU, to see what's billing.
2. Most likely causes: something with min instances > 0, Artifact Registry over 0.5 GB, or an
   LLM loop. Fix the cause; `scripts/check_cost_guardrails.py` should get a rule so it can't
   happen again.
3. Emergency stop: make the service stop accepting public traffic while you investigate:
   `gcloud run services update <svc> --region $REGION --ingress internal`.
   For LLM spend, the OpenAI hard limit already stops calls at $5.

## bq-model
`bq-model/` is a separate live Cloud Run service with its own deploy. Nothing in this repo's
CI/CD deploys it. Don't move or change it without the owner.
