# Cost register

Every resource the project uses, its free limit and how we stay inside it (ADR-0007).
Free limits change; re-check them when adding a row. Last checked: 2026-12-20.

| Resource | Free limit | How we stay inside it | Alert |
|---|---|---|---|
| Cloud Run (staging + prod) | 2M requests, 180,000 vCPU-s, 360,000 GiB-s per month; 1 GB egress from North America | `--min-instances=0`, request-based billing, `--max-instances` ≤ 3 | Billing budget |
| Cloud Build (manual `--source` deploys, ADR-0012) | Free monthly build-minutes; check the pricing page | A few deploys a month, each a few minutes | Billing budget |
| Cloud Storage (`--source` upload bucket) | 5 GB-months in US regions only; the asia-southeast1 bucket bills a few cents at most | Source uploads are small; delete old ones if it grows | Billing budget |
| BigQuery (jobs queries, v1 + v2) | 1 TB queries and 10 GB storage per month | Per-query 1 GB and per-run 3 GB caps (REQ-002); 30 GB/day project quota shared with v1 | Billing budget |
| BigQuery built-in embedding model (`embeddinggemma-300m`, REQ-004) | No separate price published; not free. No Vertex AI charge (nothing is sent to Vertex AI). Background embedding jobs (job IDs start `gc_`) are billed to the project as DML under on-demand pricing; query-side embedding runs in each search | Manual refresh only, and the `MERGE` updates only changed rows, so listings are embedded again only when they change. Each search reads about rows × 768 × 8 bytes (≈553 MB at 90,000 rows), capped at 1 GB per query and 2 GB per run, inside the shared 30 GB/day quota. Cost of the first full embedding to be measured and recorded here; monthly cap still open | Billing budget |
| Artifact Registry | 0.5 GB storage | Cleanup policy keeps the 5 newest images and deletes untagged ones after 7 days | Billing budget |
| Secret Manager | 6 active secret versions, 10,000 accesses per month | About 3 secrets; destroy old versions after rotating | Billing budget |
| Cloud Storage (Terraform state) | 5 GB-months in `us-east1`, `us-west1`, `us-central1` | State bucket in `us-central1`, a few KB | Billing budget |
| Cloud Logging | 50 GiB per project per month | Structured logs, INFO level in prod | Billing budget |
| Cloud Trace | Free monthly span allowance (check the Trace pricing page) | Sample about 10% of requests in prod | Billing budget |
| Firebase Auth | Free for email and social sign-in at our scale | No SMS sign-in | Billing budget |
| Neon Postgres | 1 GB storage, 100 CU-hours per month, scale to zero | One project, `main` and `staging` branches | Neon usage emails |
| OpenAI API | Not free | Hard monthly spend limit of **$5** on the project. Users pick Fast (GPT-6 Luna, default), Reasoning (GPT-5.6 Luna) or Deep reasoning (GPT-6.2 Sol, about 20x Fast's output price); no model over $10 per 1M output tokens is allowed (ADR-0013); every run is capped at $0.06. CI uses 0 tokens per build (key check lists models only); AI review (`ai-review` label, at most ~12k tokens) and evals (`run-evals` label) run only on request | OpenAI alert at $3 |
| GitHub Actions | Free and unlimited minutes on a public repo | Repo stays public | n/a |
| Claude PR review | Uses the owner's Claude subscription (OAuth token) | Runs once per PR (when ready for review), or by label | n/a |
| Billing budget | Free | Email alerts at $1 and $5 | — |

A budget only sends alerts; it doesn't stop spending. If an alert fires, check
Billing → Reports and follow the runbook's "Unexpected cost" section.
