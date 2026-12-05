# ClaimPilot

**Agentic health insurance claims processing for India, with a human always in control.**

> ⚠️ **All data in this project is synthetic.** Every claim, patient, policy, hospital and
> insurer is generated. No real personal or medical data is used anywhere.

Indian health insurers process millions of reimbursement claims a year. Each one means
reading a claim form, a hospital bill and a discharge summary, checking them against
dense policy wording (room-rent caps, co-pays, waiting periods, sub-limits), and watching
for fraud such as inflated or duplicated bills. ClaimPilot automates the routine cases
and hands the hard ones to a reviewer with the evidence laid out: every finding cites
the exact policy clause and points at the exact spot on the document.

**Status:** all 9 phases are built: the agents, the claim graph, the API, the web app, the
eval gate that every pull request must pass, and Terraform plus a deploy workflow for AWS.
See [results](#results) and [deploying to AWS](#deploying-to-aws).

![Reviewer workbench: the hospital bill with every extracted field boxed, the AI recommendation with cited clauses, and the fraud screen](docs/screenshots/workbench.png)

## Architecture

The claim graph:

```mermaid
flowchart LR
    U[Claimant uploads documents] --> X[Extraction agent]
    X --> P[Policy agent<br/>RAG over policy wording]
    X --> F[Fraud agent<br/>rules + XGBoost]
    P --> D[Decision agent]
    F --> D
    D --> R{Confidence router}
    R -->|high confidence| A[Auto approve / reject<br/>with cited reasons]
    R -->|otherwise| H[Reviewer workbench]
    X & P & F & D & R & H -.-> L[(Immutable audit log)]
```

How it runs on AWS (`infra/terraform`):

```mermaid
flowchart LR
    B[Browser] -->|HTTPS| CF[CloudFront + WAF]
    CF -->|/*| W[(S3: web app)]
    CF -->|/api/*| ALB[Load balancer]
    ALB --> API[ECS Fargate: API]
    API -->|enqueue claim| PG[(RDS Postgres 17<br/>pgvector, job queue,<br/>checkpoints, audit log)]
    WK[ECS Fargate Spot: workers] -->|take job, lease| PG
    API & WK --> S3[(S3: claim documents)]
    WK --> LLM[Claude / Groq<br/>PII-masked prompts]
    SM[Secrets Manager] -.-> API & WK
```

Uploading a claim only stores the documents and queues a job in Postgres. Workers take
jobs with `SELECT ... FOR UPDATE SKIP LOCKED` and a lease, so any number of workers can run
and a worker that dies mid-claim loses nothing: the lease runs out and another worker
retries the claim from a clean start (30 s, then 2 min; after 3 attempts the claim is
marked failed in the audit log). Locally, the API runs the workers itself
(`WORKER_MODE=embedded`).

## What is in the repository today

| Area | What it does |
|---|---|
| `backend/claimpilot/domain` | Typed Pydantic v2 schema for policies, claim forms, hospital bills, discharge summaries, decisions and ground-truth labels. Money is `Decimal`; bills must add up. |
| `backend/claimpilot/db` + `backend/alembic` | Postgres + pgvector schema: users, policies, claims, documents, extracted fields, agent steps, review actions, policy clauses, audit log. |
| `backend/claimpilot/audit` | Append-only, hash-chained audit log. Updates and deletes are blocked by triggers; tampering is detectable. |
| `backend/claimpilot/llm` | Provider-agnostic LLM client (Claude, Groq, a fake for tests), cost per call in rupees. |
| `backend/claimpilot/documents` | PDF text layer or OCR (RapidOCR, skew-aware rows), document-type classifier. |
| `backend/claimpilot/guardrails` | PII masking for text and images (fails closed), per-claim call/token caps, schema-validated LLM calls with 2 retries then escalation. |
| `backend/claimpilot/agents/extract` | Extraction agent: routes each page to a text or vision model, validates bills add up, locates every value on the page (bounding box) and scores confidence. |
| `backend/claimpilot/rag` + `data/policy` | Policy wording split into 66 cited clauses; hybrid retrieval (pgvector + Postgres full-text, rank fusion) with offline embeddings. |
| `backend/claimpilot/agents/policy` | Policy agent: retrieves the clauses a claim touches, asks the LLM the reading questions, applies limits, deductions and co-pay as rules, and cites a clause for every finding. |
| `backend/claimpilot/fraud` + `models/fraud` | Fraud model: 15 investigator-style features, XGBoost with per-claim SHAP explanations, rule flags, duplicate-bill search over earlier claims. A high score routes to a human; it never rejects. |
| `backend/claimpilot/agents/decision` | Decision agent: combines policy and fraud results into one cited recommendation; an LLM writes the reviewer summary and claimant message, which are checked against the facts. |
| `backend/claimpilot/graph` | LangGraph claim graph: extraction, then policy and fraud in parallel, decision, confidence router, pause for a human reviewer and resume (checkpointed in memory or Postgres), per-claim budgets, every step recorded. |
| `backend/claimpilot/app` | FastAPI: JWT login with claimant / reviewer / admin roles, claim upload, live progress over server-sent events, review queue and review answers, claim detail, audit trail, ops summary. |
| `frontend/src/api` | TypeScript client generated from the API's OpenAPI document (`make client`). |
| `frontend/src` | React 19 web app: claimant portal (upload, live progress, my claims), reviewer workbench (document viewer with field boxes, cited reasons, fraud factors, review form), ops dashboard, eval center, audit explorer. |
| `backend/prompts` | Versioned prompt files (`extract/*.v1.md`, `policy/judge.v1.md`, `decision/explain.v1.md`). |
| `backend/claimpilot/evaluation` | Extraction, policy, fraud and end-to-end pipeline evals (field accuracy, box IoU, decision and payable accuracy, citation checks, retrieval recall, PR-AUC, cost, latency), live or offline (`--oracle`). |
| `data/claimgen` | Synthetic data generator: 300 claims across 12 scenarios (15% fraud), rendered as PDFs in three hospital layouts plus degraded "scans", with a bounding box for every printed field. |
| `eval/gate.toml` + `evaluation/gate.py` | Eval gate: runs every eval, checks each metric against a floor or ceiling and against the committed baseline (`eval/baseline`), fails CI on a miss. |
| `backend/claimpilot/observability` | Langfuse tracing: one trace per claim run, a span per graph node, a generation per LLM call with tokens and cost. Off by default. |
| `backend/claimpilot/app/jobs.py` + `worker.py` | Postgres job queue (leases, retries with backoff, final failure in the audit log) and the worker process. |
| `Dockerfile` + `infra/docker` | One production image with four roles: `api`, `worker`, `migrate`, `seed-demo`. Runs as a non-root user. |
| `infra/terraform` | AWS: VPC, ECS Fargate (API, Spot workers), RDS Postgres 17 + pgvector, S3, CloudFront + WAF, ALB, Secrets Manager, ECR, GitHub OIDC deploy role, budget alert. |
| `.github/workflows` | CI (lint, types, tests, web, Terraform, image build, eval gate), manual live eval, manual deploy. |
| `compose.yaml` | Postgres 17 + pgvector, and self-hosted Langfuse for LLM tracing. |

### The synthetic dataset

`make generate` writes `data/synthetic/` (about a minute, deterministic for a given seed):

| | |
|---|---|
| Claims | 300: 120 approve, 93 partial, 87 reject |
| Fraud | 45 (15%): inflated bills, early-policy claims, duplicate bills, unusual length of stay |
| Documents | 900 (claim form, hospital bill, discharge summary); 253 "scanned" JPEGs, 43 deliberately low quality |
| Labelled fields | 27,479, each with its value and bounding box |

Ground-truth decisions come from a rules engine that applies the Arogya Sanjeevani terms
(room-rent and ICU caps with proportionate deduction, 5% co-pay, cataract sub-limit,
non-payable items, 30-day / 24-month / 36-month waiting periods) and cites a clause for
every deduction or rejection.

## Run it

Prerequisites: Docker, [uv](https://docs.astral.sh/uv/), make.

```bash
make setup        # install deps + git hooks, create .env
make up           # Postgres + Langfuse (http://localhost:3000, login in .env)
make migrate      # create tables
make check        # lint + mypy --strict + tests
make generate     # 300 synthetic claims into data/synthetic/
```

`make db-up` starts only Postgres if you don't need Langfuse. `make help` lists everything.

### Extraction eval

```bash
make eval-extract-offline          # no API keys: perfect fake LLM, tests OCR, masking, boxes
make eval-extract EVAL_N=20        # live: needs ANTHROPIC_API_KEY / GROQ_API_KEY in your local .env
```

### Policy agent

```bash
make ingest-policy                 # load the wording into Postgres (after make migrate)
make eval-policy-offline           # no keys: answer-key LLM + retrieval benchmark
make eval-policy EVAL_N=50         # live: needs GROQ_API_KEY in your local .env
```

### Fraud model

```bash
make train-fraud                   # ~15 s: train, pick thresholds, write models/fraud and the report
make eval-fraud                    # re-score data/synthetic with the saved model
make mlflow-ui                     # compare training runs at http://localhost:5000
```

On the 300-claim test set the model reaches PR-AUC 0.99, catches 93% of fraud at the review
threshold with 0.8% false alarms, against 98% caught with 5.5% false alarms for the rule flags
alone ([full report](eval/reports/fraud.md)). The fraud here is synthetic and cleaner than real
fraud, so treat these numbers as a pipeline check, not a real-world estimate.

### Whole claim pipeline

```bash
make eval-pipeline-offline EVAL_N=300   # no keys: every claim through the graph, ~10 min
make eval-pipeline EVAL_N=30            # live LLMs: needs keys in your local .env
```

Each claim runs through the real graph; claims sent to a person are answered by a simulated
reviewer who knows the answer key, so pause and resume are exercised too. The report leads with
safety numbers: how accurate the automatic decisions are and whether any fraud was paid out
automatically ([offline report](eval/reports/pipeline-oracle-n300.md)).

### Eval gate

```bash
make eval-gate          # every offline eval + the gate, as CI runs it (~8 min, no keys)
make eval-gate-check    # re-check existing reports without re-running
make eval-gate-live     # real models on a small sample (needs keys in your local .env)
make eval-baseline      # accept the current reports as the new baseline
```

Every pull request runs the offline gate in CI. It fails when a metric crosses its limit
in [`eval/gate.toml`](eval/gate.toml) (for example: any fraud paid without a person, any
citation to a clause that does not exist, field accuracy under 99% on readable documents) or
gets worse than the committed baseline by more than its tolerance. The result is posted as
the job summary and shown in the eval center ([latest result](eval/reports/gate-offline.md)).
The live gate runs from the Actions tab ("Live eval"), with keys stored as repository secrets.

### Tracing

`make up` starts a self-hosted Langfuse at http://localhost:3000 (sign in with
`LANGFUSE_ADMIN_EMAIL` / `LANGFUSE_ADMIN_PASSWORD` from `.env`). Set `TRACING_ENABLED=true` and
every claim run becomes a trace: the graph nodes as spans and each LLM call with its prompt id,
tokens and cost. A claim's runs (before and after review) share a session. Prompts and outputs
are sent only with `TRACING_CAPTURE_CONTENT=true`.

### API

```bash
make migrate && make seed   # tables, demo users, the 300 synthetic policies
make api                    # http://localhost:8000/docs
make client                 # regenerate frontend/openapi.json and the TypeScript types
```

Demo users (local only, password `claimpilot-dev` from `SEED_PASSWORD`):
`claimant@claimpilot.local`, `reviewer@claimpilot.local`, `admin@claimpilot.local`.

| Endpoint | Who | What |
|---|---|---|
| `POST /api/auth/login` | anyone | email + password, returns a token |
| `POST /api/claims` | claimant | upload the claim's documents; processing starts in the background |
| `GET /api/claims/{n}/events` | owner, staff | live progress (server-sent events), one event per graph step |
| `GET /api/my/claims`, `/api/my/claims/{n}` | claimant | status, amount and a plain message; no fraud scores |
| `GET /api/review-queue` | staff | claims waiting for a person, earliest deadline first, with the reasons |
| `GET /api/claims/{n}` | staff | everything: fields with boxes, findings, fraud factors, steps, reviews |
| `POST /api/claims/{n}/review` | staff | accept, override (with reason and note) or request information |
| `GET /api/claims/{n}/audit` | staff | the claim's audit events and whether the hash chain is intact |
| `GET /api/ops/summary` | staff | volumes, straight-through rate, overrides, cost, SLA breaches |

### Web app

```bash
make web-install            # once: npm packages
make demo                   # API with a scripted LLM: no API keys needed (or `make api` with keys)
make web                    # http://localhost:5173, signs in with the demo users above
make web-test               # type-check and component tests
```

`make demo` lets you try everything without keys: upload the three files of any claim in
`data/synthetic/documents/<claim id>/` with that claim's policy number and member id (from
`data/synthetic/claims.jsonl`). The documents are matched to the synthetic claim and the "LLM"
answers from its answer key; the rest is the real pipeline. It refuses to run unless
`APP_ENV=local`.

| Claimant: live progress | Review queue |
|---|---|
| ![](docs/screenshots/claim-progress.png) | ![](docs/screenshots/review-queue.png) |
| **Ops dashboard** | **Eval center** |
| ![](docs/screenshots/ops-dashboard.png) | ![](docs/screenshots/eval-center.png) |

Reports go to `eval/reports/`. API keys belong only in
your local `.env`, which git ignores; never in `.env.example`, an issue, or a commit.

## Results

All numbers are on synthetic data (see [limitations](#limitations)) and come from the
committed reports in `eval/baseline`, which the CI eval gate checks on every pull request.

| What | Result |
|---|---|
| Claims sent straight through (no reviewer) | 46% of 100 claims, all 46 decided correctly |
| Fraud claims paid without a person | 0 of 17; every fraud claim went to a reviewer |
| Legitimate claims wrongly flagged for fraud | 2.4% |
| Fraud model (held-out set) | PR-AUC 0.99; precision 95% and recall 93% at the review threshold |
| Policy decisions and payable amounts (answer-key LLM) | 100% of 255 claims, every finding citing a real clause |
| Clause retrieval, hybrid (vector + full-text) | recall@5 97.5%, MRR 0.85 (vector alone 0.84, keyword alone 0.86) |
| Extraction around the model (OCR, masking, boxes) | 97.6% of fields; the misses are all on deliberately unreadable scans, which go to a person |
| LLM calls per claim | 4.7 on average, 5 at most; no budget breaches |
| Latency per claim (answer-key LLM) | p50 2.2 s, p95 6.4 s |

The offline numbers use the answer key in place of the LLM, so they measure everything
*around* the model. Live-model quality is measured separately (`make eval-gate-live`) because
it costs money and varies between runs.

## Deploying to AWS

Everything is in `infra/terraform` (region `ap-south-1`, Mumbai). Nothing is deployed by CI
on its own: you create the stack once, then deploy by hand from the Actions tab.

1. **Create the stack** (needs the AWS CLI signed in to your own account, and Terraform):
   ```bash
   cd infra/terraform
   cp terraform.tfvars.example terraform.tfvars   # set budget_email
   terraform init
   terraform apply
   ```
   The services cannot start until the first image is pushed (step 3), which is expected.
2. **Connect GitHub to AWS** (no AWS keys go into GitHub). In the repository settings:
   - Environments: create `production`, limited to the `main` branch.
   - Actions variables: `AWS_DEPLOY_ROLE_ARN` = `terraform output -raw deploy_role_arn`,
     `DEPLOY_CONFIG` = `terraform output -json deploy_config`.
3. **Deploy**: Actions → "Deploy to AWS" → Run workflow (tick "Load demo data" the first
   time). It builds and pushes the image, runs migrations as a one-off task, rolls out the
   API and workers, publishes the web app, and checks `/api/ready`.
4. **Add the LLM keys** from your own terminal (they never go in a file, chat or GitHub):
   ```bash
   aws secretsmanager put-secret-value --secret-id claimpilot/anthropic-api-key --secret-string "<key>"
   aws secretsmanager put-secret-value --secret-id claimpilot/groq-api-key --secret-string "<key>"
   ```
   Then redeploy (or force a new deployment) so the tasks pick them up. Until then, claims
   go to a reviewer because no model can be called.
5. Open `terraform output app_url` and sign in as `claimant@claimpilot.local`,
   `reviewer@claimpilot.local` or `admin@claimpilot.local`. Terraform generated their
   password and keeps it in Secrets Manager:
   `aws secretsmanager get-secret-value --secret-id claimpilot/demo-password --query SecretString --output text`

**Cost** (on-demand prices for Mumbai, December 2026, estimated):

| Item | Per month |
|---|---|
| API task (0.5 vCPU, 1 GB) | ~$19 |
| Worker task (1 vCPU, 2 GB, Fargate Spot) | ~$12 |
| Load balancer | ~$20 |
| RDS `db.t4g.micro` + 20 GB | ~$18 |
| Public IPv4 addresses (ALB + 2 tasks) | ~$15 |
| WAF (`enable_waf = false` saves this) | ~$7 |
| Secrets, logs, S3, ECR, CloudFront | ~$5 |
| **Total, running all month** | **~$95 (about ₹8,000)** |

LLM calls are extra, about ₹1 to ₹3 per claim with the default models. To save money between
demos, set `api_count = 0` and `worker_count = 0` (about $50 a month), or remove everything:

```bash
cd infra/terraform && terraform destroy
```

`destroy` deletes the database and the document buckets too (synthetic data only), so
nothing keeps billing.

## Roadmap

1. ✅ Foundations: scaffold, tooling, compose, schema, synthetic data, DB + audit log
2. ✅ Extraction agent (PDF/image parsing, PII masking, schema-validated LLM extraction, field boxes)
3. ✅ Policy RAG agent (clause-level chunking, hybrid pgvector + full-text retrieval, cited findings)
4. ✅ Fraud model (XGBoost + SHAP, tracked in MLflow)
5. ✅ LangGraph orchestration, decision agent, confidence router, budgets
6. ✅ FastAPI (REST + SSE), generated TypeScript client
7. ✅ Frontend: claimant portal, reviewer workbench, ops dashboard, eval center, audit explorer
8. ✅ Evaluation harness, CI eval gate, Langfuse tracing
9. ✅ AWS deployment: job queue with retries, S3 documents, policy ownership, rate limits, container image, Terraform, OIDC deploy workflow

Design decisions and their reasons are logged in [DECISIONS.md](DECISIONS.md).

## Limitations

- Synthetic data only, one policy product (Arogya Sanjeevani), English documents.
- Generator prices are plausible, not actuarial.
- Pages too degraded to OCR are escalated to a human rather than sent to a model, because
  masking cannot be verified on them.
- Fraud patterns are generated, so the fraud model's metrics are optimistic; early-policy
  claims between 60 and 75 days overlap with legitimate ones and are the weakest pattern.
- Login tokens last 8 hours with no refresh token; signing out does not revoke a token.
- The API's own rate limits are per process. Behind CloudFront the WAF rate rule is the
  limit that sees the real client address.
- No custom domain: the app runs on its CloudFront address.
- Single-page documents only; multi-page bills are a later extension.
