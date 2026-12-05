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

## Phase 2: Extraction agent

- **One provider-agnostic LLM interface** (`LLMClient.complete(request, "provider:model")`): agents never import a vendor SDK, so swapping Claude, Groq or a fake is a config change. Providers are only registered when their key is set; a missing key becomes an escalation, not a crash.
- **Two routes by page quality**: a clean PDF text layer, or a scan whose OCR is confident (mean ≥ 0.85, ≥ 40 words), goes as masked text to the cheap model (Groq Llama 3.3 70B); anything else goes as a redacted image to the reasoning/vision model (Claude Opus 5.5). If the text route still fails validation after its retries, the page is tried once on the vision route.
- **Claude uses native structured outputs** (`output_config.format = json_schema`, effort `low`); Groq uses JSON mode with the schema in the system prompt. Either way the reply is only trusted after Pydantic validation.
- **Two-layer schemas**: the LLM fills loose, flat models (strings for dates and money, every field required but nullable); `to_domain` then builds the strict frozen domain models, whose validators check `amount = qty x rate`, `gross = sum of lines`, `net = gross - discount` and date order. An arithmetic error goes back to the model as a correction request, up to 2 retries, then escalates.
- **Retry feedback shows the exact errors and the model's own previous answer**, and tells it not to invent numbers to make totals add up. Error text is re-masked before it is sent, so a validation message can never leak a name.
- **PII masking works on positioned words, not raw text**: one detection pass yields both the masked text and a redacted image (white box + token). Detectors: regex (mobile/landline, policy number, member ID), label anchors ("Name of patient", "Patient Name", "Date of birth"), "Dr. <name>", names already known from the policy record, and every learned name wherever else it appears.
- **One `PIIVault` per claim**: the same person gets the same token (`[PERSON_1]`) on all three documents, so cross-document checks still work, and tokens are swapped back only after validation. The vault never leaves the backend.
- **Masking fails closed, twice**: the regexes run again on the masked text (`PIILeakError` if anything matches), and each document type must yield the PII it always carries (a claim form must show a name, policy number, member ID, date of birth and phone). If OCR is too poor to find them, the page is escalated without being sent to any model. Audit on all 900 generated pages: 33 badly degraded scans are escalated this way, and on the other 867 no patient name, doctor, phone, member ID, policy number or date of birth reached a prompt.
- **Hospital names, bill numbers, diagnoses and amounts are not masked**: they are not personal data on their own, and the model needs them. Patient age stays; date of birth is masked.
- **Field locations come from matching, not from the LLM**: LLM-reported coordinates are unreliable, so each extracted value is searched for on the page's words in the forms it is likely printed in (three date styles, Indian digit grouping, Yes/No). Repeated values are settled by the nearest label; line-item numbers are only searched on their own row. Mean IoU against the generator's boxes is 0.75 and 99.4% of correct fields have IoU ≥ 0.5 (oracle run).
- **Confidence is computed, not asked for**: route base (0.98 clean PDF text … 0.88 vision on a scan) × OCR confidence of the matched words × match quality, minus 0.03 per retry; a value that cannot be found on the page drops to 0.6× (red). Bands: green ≥ 0.90, amber ≥ 0.70, red below.
- **Skew-aware OCR line grouping**: RapidOCR returns rotated line quads; the page's text slope is the median quad slope, and words are grouped into rows on their de-skewed position. Without this, a 1° tilt shifted bill rows by one line and paired item names with the wrong amounts.
- **Rotated PDF text (stamps, watermarks) is dropped** from the text layer, using the text direction PyMuPDF reports per line.
- **RapidOCR (ONNX) over Tesseract**: pip-installable with bundled models (no system package on Windows), about 2 s a page on CPU, and 0.96-0.99 mean confidence on readable scans.
- **Rules-first document classification** (title keywords) with a cheap-LLM fallback on masked text: all 900 generated documents classify by rule, and a real-world oddity still has a path.
- **Cross-document consistency checks are evidence, not failures**: name, admission/discharge date, hospital, gender, age-vs-DOB and claimed-vs-billed mismatches are reported for the fraud and decision agents and the reviewer.
- **Prompts are versioned files** (`backend/prompts/extract/<doc>.v1.md` plus a shared `_common.v1.md`); every call records the prompt id (`extract/hospital_bill@v1`) so eval results and audit entries name the exact prompt.
- **Per-claim hard caps are enforced from this phase** (12 calls, 60k tokens): a call that would exceed them is not made, and the document escalates. Every call is recorded with tokens, latency and cost in rupees (USD 1 = Rs 88).
- **The eval has an oracle mode**: a fake LLM that returns the true answer isolates everything around the model (OCR, masking gate, routing, parsing, boxes, confidence) and runs in CI with no keys. The live run (`make eval-extract`) uses the same harness and report format, so the gap between the two is the model's own error.
- **Line items are scored by position, strictly**: a skipped or merged bill row counts every later row as wrong, which is what a reviewer would experience.
- **Field paths are shared with the generator labels** (`hospital_bill.line_items[3].amount`), and `canonical()` / `format_inr()` moved into the domain package so the generator and the agent format values identically.
