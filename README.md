# SkillUp

A career portal backend: match users to jobs based on their CV and goals, identify skill gaps,
and recommend courses to close them. This repo is being rebuilt from scratch; it currently holds
the **foundation** (rules, automation, infrastructure) and no product code yet.

**v1 and v2.** v1 is the live site at `https://skillup-3fc42.web.app` backed by `bq-model/`, a
separate Cloud Run service whose deploy depends on its path: leave it alone. Everything new is
v2, built in this repo as its own Cloud Run service with every route under `/v2`; it moves
behind `https://skillup-3fc42.web.app/v2/` in phase 2
([ADR-0011](docs/adr/0011-v2-separate-from-v1.md)). v2 never depends on v1's API or formats.

## How we work (10-minute onboarding)

**1. Set up (once)**
```bash
# needs: git, uv (https://docs.astral.sh/uv/), Docker, gh (GitHub CLI), Claude Code
git clone https://github.com/sozuken-max/skillup && cd skillup
uv sync
docker compose up -d db
cp .env.example .env
uv run pytest
```

**2. Understand the rules.** Read [`CLAUDE.md`](CLAUDE.md) (Claude reads it too) and skim the
[ADRs](docs/adr/README.md). That's the whole rulebook.

**3. The flow for any change**
```
idea ──► /new-requirement ──► REQ-NNN.md (draft) ──► owner approves ──► issue assigned to you
     ──► /implement-req REQ-NNN ──► tagged tests first ──► code ──► PR ──► CI + AI review
     ──► human approval ──► merge ──► Cloud Build deploys v2 (v2 files only; docs/runbook.md, ADR-0012)
```
- **Requirements** are Markdown files with numbered, testable acceptance criteria
  ([how](docs/requirements/README.md)). Tests and evals point back to them with
  `@pytest.mark.req("REQ-007.AC-3")`, and CI fails if an approved criterion isn't covered by a
  passing test.
- **The issue assignee holds the lock.** Don't work on an issue assigned to someone else.
- **Handoffs are issue comments** (Done / Next / Open questions / Blockers), posted at the end of
  every session, so the next person or Claude session can pick up.

**4. What CI checks on every PR:** formatting, lint, types, tests, 80% coverage on changed lines,
requirement traceability, cost guardrails, dependency vulnerabilities, and that `bq-model/` is
untouched. Builds spend **no** OpenAI tokens: CI only checks the key works (0 tokens). An OpenAI review runs
only when you add the `ai-review` label (advisory; the comment shows the tokens used). Evals (real LLM calls) run only
with the `run-evals` label.

**5. Cost.** Everything runs free at idle ([ADR-0007](docs/adr/0007-free-at-idle.md),
[cost register](docs/cost.md)). LLM spend is hard-capped at $5/month.

## Layout
```
CLAUDE.md            rules for every session
.claude/             shared Claude Code settings, hooks, skills, reviewer agent
.github/             CI/CD workflows, PR and issue templates, CODEOWNERS
docs/                requirements, ADRs, cost register, runbook
app/                 the v2 FastAPI app (served under /v2)
  prompts/chat/      Mya's prompts (plain Markdown; edit and merge to change her)
  config/agent.yaml  Mya's model, limits and tools
tests/               pytest
evals/               LLM eval harness
infra/               Terraform for Google Cloud (not used during the MVP, ADR-0012)
scripts/             CI checks
bq-model/            live BigQuery query service (separate deploy, do not touch)
```

## One-time setup still needed (owner)
- Google Cloud: follow **"Deploy v2 (manual, MVP)"** in [`docs/runbook.md`](docs/runbook.md):
  one read-only service account, a budget alert and the BigQuery daily quota, then one deploy
  command. No Terraform for the MVP ([ADR-0012](docs/adr/0012-manual-deploy-for-mvp.md)); Neon is
  deferred until user data is stored ([ADR-0010](docs/adr/0010-bigquery-only-until-user-data.md)).
- GitHub → Settings:
  - Branch ruleset on `main`: require PRs, 1 approval, code owner review, and the `checks` and
    `infra` status checks; block force pushes.
  - Secrets: `OPENAI_API_KEY`, a CI-only key in the same OpenAI project (AI review and evals).
  - Labels: `run-evals`, `ai-review`, `bq-model-change`, `work-item`.
  - Install the Claude GitHub App (`/install-github-app` in Claude Code).
- OpenAI: set a $5 hard monthly limit and a $3 alert on the project.

**Later, when deploys should be automatic:** apply `infra/` ([`infra/README.md`](infra/README.md)),
set the GitHub Actions variables and a `prod` environment with you as required reviewer, and
switch `.github/workflows/deploy.yml` back to deploying on merge.
