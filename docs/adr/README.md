# Architecture decision records

One file per decision that is hard to reverse. Copy [`0000-template.md`](0000-template.md),
take the next number, open a PR. Small, reversible choices don't need an ADR.

| ADR | Decision | Status |
|---|---|---|
| [0001](0001-stack-and-tooling.md) | Python 3.13, FastAPI, uv, ruff, pyright, pytest, Terraform | Proposed |
| [0002](0002-modular-monolith.md) | One modular app instead of microservices | Proposed |
| [0003](0003-database-neon-postgres.md) | Postgres + pgvector on Neon (free plan) | Proposed |
| [0004](0004-auth-identity-platform.md) | Firebase Auth / Identity Platform | Proposed |
| [0005](0005-personal-data-and-cvs.md) | Personal data and CV handling | Proposed |
| [0006](0006-llm-usage.md) | LLM usage: OpenAI, $5 hard cap, pinned models, untrusted CV input | Proposed |
| [0007](0007-free-at-idle.md) | Free at idle: scale-to-zero only, cost guardrails in CI | Proposed |
| [0008](0008-agent-over-mcp-tools.md) | Chat agent reaches data only through MCP tool servers, in-process first | Proposed |
| [0009](0009-agent-config-and-run-records.md) | Prompts and limits as files with versioned production overrides; stored agent runs; admin console | Proposed |
| [0010](0010-bigquery-only-until-user-data.md) | BigQuery is the only data store until user data; Neon deferred; CVs in memory only | Proposed |
| [0011](0011-v2-separate-from-v1.md) | v2 is separate from v1, served from Cloud Run under /v2; Firebase Hosting in phase 2 | Proposed |
| [0012](0012-manual-deploy-for-mvp.md) | Deploy the v2 MVP by hand from Cloud Shell; Terraform pipeline switched off until needed | Proposed |
| [0013](0013-user-selectable-models.md) | Users choose from allowlisted model options (max $10 per 1M output tokens); default GPT-6 Luna | Proposed |

**Open decisions** (take an ADR when the first requirement needs them):
- Where job and course data come from: job board APIs, partner feeds or scraping (check each
  site's terms first).
