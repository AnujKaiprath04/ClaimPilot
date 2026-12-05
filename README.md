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

**Status:** Phases 1 to 8 of 9 are done: the agents, the claim graph, the API, the web app and
the eval gate that every pull request must pass. The AWS deployment comes next. See the [roadmap](#roadmap).

![Reviewer workbench: the hospital bill with every extracted field boxed, the AI recommendation with cited clauses, and the fraud screen](docs/screenshots/workbench.png)

## Planned architecture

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

## Roadmap

1. ✅ Foundations: scaffold, tooling, compose, schema, synthetic data, DB + audit log
2. ✅ Extraction agent (PDF/image parsing, PII masking, schema-validated LLM extraction, field boxes)
3. ✅ Policy RAG agent (clause-level chunking, hybrid pgvector + full-text retrieval, cited findings)
4. ✅ Fraud model (XGBoost + SHAP, tracked in MLflow)
5. ✅ LangGraph orchestration, decision agent, confidence router, budgets
6. ✅ FastAPI (REST + SSE), generated TypeScript client
7. ✅ Frontend: claimant portal, reviewer workbench, ops dashboard, eval center, audit explorer
8. ✅ Evaluation harness, CI eval gate, Langfuse tracing
9. AWS deployment and polish

Design decisions and their reasons are logged in [DECISIONS.md](DECISIONS.md).

## Limitations (so far)

- Synthetic data only, one policy product (Arogya Sanjeevani), English documents.
- Generator prices are plausible, not actuarial.
- Pages too degraded to OCR are escalated to a human rather than sent to a model, because
  masking cannot be verified on them.
- Fraud patterns are generated, so the fraud model's metrics are optimistic; early-policy
  claims between 60 and 75 days overlap with legitimate ones and are the weakest pattern.
- Claims are processed by a thread pool inside the API process; a claim whose processing
  fails is recorded in the audit log and needs an operator (a queue with retries comes with
  the AWS deployment). Claimants are not yet linked to the policies they hold.
- Single-page documents only; multi-page bills are a later extension.
