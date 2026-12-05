.DEFAULT_GOAL := help
SHELL := /bin/bash

N ?= 300
SEED ?= 42

.PHONY: help setup up down db-up db-reset migrate migration db-check lint fmt typecheck \
        test test-unit cov check generate generate-sample eval-extract eval-extract-offline ingest-policy eval-policy eval-policy-offline train-fraud eval-fraud mlflow-ui eval-pipeline eval-pipeline-offline eval-gate eval-gate-live eval-gate-check eval-baseline api demo seed client web web-install web-test web-build worker docker-build docker-smoke tf-fmt tf-validate clean

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

# ---------------------------------------------------------------- setup
setup: ## Install deps, git hooks and create .env from the example
	uv sync
	uv run pre-commit install
	@test -f .env || (cp .env.example .env && echo "Created .env from .env.example")

# ---------------------------------------------------------------- stack
up: ## Start Postgres+pgvector and self-hosted Langfuse (http://localhost:3000)
	docker compose up -d

down: ## Stop all services (data volumes are kept)
	docker compose down

db-up: ## Start only Postgres (enough for tests)
	docker compose up -d --wait postgres

db-reset: ## Drop all volumes and start fresh (destroys local data!)
	docker compose down -v
	docker compose up -d --wait postgres

migrate: ## Apply database migrations
	uv run alembic upgrade head

migration: ## Autogenerate a migration: make migration m="add foo"
	uv run alembic revision --autogenerate -m "$(m)"

db-check: ## Fail if the ORM models and migrations have drifted
	uv run alembic check

# ---------------------------------------------------------------- quality
lint: ## Ruff lint + format check
	uv run ruff check .
	uv run ruff format --check .

fmt: ## Auto-fix lint and format
	uv run ruff check --fix .
	uv run ruff format .

typecheck: ## mypy --strict
	uv run mypy

test: ## All tests (DB tests need `make db-up`; they skip if Postgres is down)
	uv run pytest

test-unit: ## Tests that need no database
	uv run pytest -m "not db"

cov: ## Tests with coverage report
	uv run pytest --cov --cov-report=term-missing

check: lint typecheck test web-test ## Everything CI runs

# ---------------------------------------------------------------- data
generate: ## Generate the synthetic dataset: make generate N=300 SEED=42
	uv run claimgen generate --n $(N) --seed $(SEED) --out data/synthetic

generate-sample: ## Quick 24-claim dataset for poking around
	uv run claimgen generate --n 24 --seed $(SEED) --out data/synthetic-sample

# ---------------------------------------------------------------- evaluation
eval-extract: ## Live extraction eval (needs keys in your local .env): make eval-extract EVAL_N=20
	uv run python -m claimpilot.evaluation.extraction --n $(or $(EVAL_N),20)

eval-extract-offline: ## Same eval with a perfect fake LLM: tests OCR, masking, boxes. No keys.
	uv run python -m claimpilot.evaluation.extraction --n $(or $(EVAL_N),20) --oracle

ingest-policy: ## Load the policy wording into Postgres (clauses, embeddings, full-text)
	uv run python -m claimpilot.rag.ingest

eval-policy: ## Live policy-agent eval (needs GROQ_API_KEY in your local .env): make eval-policy EVAL_N=50
	uv run python -m claimpilot.evaluation.policy --n $(or $(EVAL_N),50)

eval-policy-offline: ## Policy eval with the answer key as the LLM, plus the retrieval benchmark. No keys.
	uv run python -m claimpilot.evaluation.policy --n $(or $(EVAL_N),300) --oracle

train-fraud: ## Train the fraud model (XGBoost) on 4,000 generated claims; logs the run to MLflow
	uv run python -m claimpilot.fraud.train

eval-fraud: ## Score data/synthetic with the saved fraud model (PR-AUC, precision/recall, per pattern)
	uv run python -m claimpilot.evaluation.fraud

mlflow-ui: ## Browse fraud training runs at http://localhost:5000
	uv run mlflow ui --backend-store-uri sqlite:///mlflow.db --port 5000

eval-pipeline-offline: ## Whole claim graph, answer-key LLM, simulated reviewer. No keys: make eval-pipeline-offline EVAL_N=100
	uv run python -m claimpilot.evaluation.pipeline --oracle --n $(or $(EVAL_N),100)

eval-pipeline: ## Whole claim graph with live LLMs (needs keys in your local .env): make eval-pipeline EVAL_N=30
	uv run python -m claimpilot.evaluation.pipeline --n $(or $(EVAL_N),30)

eval-gate: ## The CI eval gate: every offline eval, checked against eval/gate.toml and the baseline (~8 min, no keys)
	uv run python -m claimpilot.evaluation.gate run --profile offline

eval-gate-check: ## Re-check the existing reports against the gate without re-running the evals
	uv run python -m claimpilot.evaluation.gate check --profile offline

eval-gate-live: ## Live-model gate on a small sample (costs a few rupees; needs keys in your local .env)
	uv run python -m claimpilot.evaluation.gate run --profile live

eval-baseline: ## Accept the current offline reports as the new baseline (commit it in its own PR)
	uv run python -m claimpilot.evaluation.gate baseline --profile offline

api: ## Run the API with auto-reload at http://localhost:8000 (docs at /docs)
	uv run uvicorn claimpilot.app.main:app --reload --port 8000

demo: ## Run the API with a scripted LLM (no API keys needed; synthetic claims only, local only)
	uv run python -m claimpilot.app.demo

seed: ## Create demo users and load the synthetic policies (after make migrate and make generate)
	uv run python -m claimpilot.app.seed

client: ## Regenerate frontend/openapi.json and the TypeScript API types from the backend
	uv run python -m claimpilot.app.openapi
	cd frontend && npm install --no-audit --no-fund && npm run generate:api && npm run typecheck

# ---------------------------------------------------------------- web app (Phase 7)
web-install: ## Install the web app's npm packages
	cd frontend && npm install --no-audit --no-fund

web: ## Run the web app at http://localhost:5173 (proxies /api to make api or make demo on :8000)
	cd frontend && npm run dev

web-test: ## Web app: type-check and component tests
	cd frontend && npm run typecheck && npm test

web-build: ## Production build of the web app into frontend/dist
	cd frontend && npm run build

# ---------------------------------------------------------------- deployment (Phase 9)
worker: ## Run claim workers (for WORKER_MODE=external; `make api` then only queues claims)
	uv run python -m claimpilot.worker

docker-build: ## Build the production image (api / worker / migrate / seed-demo roles)
	docker build -t claimpilot:local .

docker-smoke: docker-build ## Check the image imports its runtime pieces
	docker run --rm --entrypoint python claimpilot:local -c \
		"import claimpilot.app.main, claimpilot.worker, pymupdf, rapidocr, onnxruntime; print('image ok')"

TF := docker run --rm -u $$(id -u) -v $(CURDIR)/infra/terraform:/tf -w /tf hashicorp/terraform:latest

tf-fmt: ## Format the Terraform (uses the terraform Docker image)
	$(TF) fmt -recursive

tf-validate: ## Validate the Terraform without AWS credentials
	$(TF) init -backend=false -input=false && $(TF) validate

clean: ## Remove caches and generated data
	rm -rf .pytest_cache .mypy_cache .ruff_cache .coverage htmlcov data/synthetic data/synthetic-sample
