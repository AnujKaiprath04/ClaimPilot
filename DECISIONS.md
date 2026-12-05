# Design decisions

One line per decision: what we chose and why. Newest phase at the bottom.

## Phase 1: Foundations

- **uv over poetry**: faster resolves, a standard lockfile, and one tool for Python versions, venvs and scripts.
- **One Python project for backend + generator** (`backend/claimpilot`, `data/claimgen`, one `uv.lock`): the generator reuses the domain schema directly, so the labels can never drift from what the agents must output.
- **All tests live in `backend/tests`** (generator tests under `backend/tests/claimgen`): one pytest and mypy tree avoids duplicate `tests` packages.
- **Money is `Decimal` with paise precision, never float**: claim amounts must add up exactly; validators enforce `amount = qty x rate` and bill totals.
- **Domain models are frozen and `extra="forbid"`**: an LLM output with an invented field fails validation instead of slipping through (feeds the retry/escalate rule in Phase 2).
- **Bounding boxes are normalised to [0, 1], top-left origin**: the same box works for the PDF, a 150-dpi scan and the browser viewer at any zoom.
- **Arogya Sanjeevani terms are encoded as `PolicyTerms`** (2% room rent up to Rs 5,000, 5% ICU up to Rs 10,000, 5% co-pay, 30-day / 24-36-month / 36-month waiting periods, cataract 25% SI or Rs 40,000), checked against a current insurer wording.
- **PARTIAL means a deduction beyond the standard 5% co-pay**: every paid claim has a co-pay, so treating co-pay alone as partial would make "approve" meaningless.
- **Room-rent overage uses proportionate deduction** on nursing, visits, surgery and OT only, not on pharmacy, consumables, implants or diagnostics, which matches IRDAI rules and makes partial amounts realistic.
- **Scenario-driven generation + an independent rules adjudicator**: claims are built *for* a scenario (12 of them, 15% fraud), but the ground-truth decision is computed from the data, and a test asserts the two agree.
- **The fraud label is ground truth only**: the adjudicator rejects fraud claims, but no fraud signal is written into the documents; the fraud model must find it from the evidence.
- **Duplicate-bill fraud reuses a real earlier bill under a new patient** (sometimes with a nudged bill number): this is what the similar-claim finder in the reviewer workbench must catch.
- **Field bounding boxes come from the renderer, not OCR**: every value is drawn through one function that records its exact box, so Phase 2 has pixel-accurate ground truth for highlight overlays; scans transform the boxes with the same rotation.
- **Byte-deterministic output**: seeded RNG + Faker, ReportLab `invariant=1`, fixed reference date; the same seed always gives the same dataset, which makes eval runs comparable.
- **Generated data is gitignored**; `make generate` reproduces it in about a minute.
- **Postgres 17 + pgvector 0.8 in one database** for app data, audit log and (Phase 3) embeddings; the embedding column is added in Phase 3 once the embedding model, and so the vector size, is chosen.
- **Audit log is append-only by triggers** (UPDATE, DELETE and TRUNCATE raise) **and hash-chained**: each row stores SHA-256 of its content plus the previous hash, computed inside Postgres under an advisory lock so concurrent writers cannot fork the chain. `audit_verify_chain()` finds any edited or removed row, even one changed by an admin who disabled the trigger.
- **Claims with audit history cannot be deleted** (`ON DELETE RESTRICT`): compliance records outlive app data.
- **Override reason is a DB constraint**: `review_actions` rejects an override without a reason code, so the rule holds even if the API has a bug.
- **Self-hosted Langfuse v4 in compose with headless init**: `docker compose up` creates the org, project and API keys from `.env`, so tracing works with zero clicks. It costs about 2.7 GB RAM; `make db-up` starts only Postgres for day-to-day work.
- **Images from Docker Hub** (`langfuse/*`, `chainguard/minio`) rather than vendor registries, so the stack pulls in more networks, including CI.
- **ruff and mypy in pre-commit run through `uv run`**: hooks use exactly the versions in `uv.lock`, the same ones CI uses.
- **DB tests skip, not fail, when Postgres is down**; CI always runs them against a pgvector service container, and also fails if the models and migrations drift (`alembic check`).
