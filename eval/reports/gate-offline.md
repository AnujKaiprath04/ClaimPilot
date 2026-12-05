## ✅ Eval gate passed (offline)

Answer-key LLM: measures everything around the model (OCR, masking, boxes, rules, retrieval, fraud model, routing, budgets). No keys.

### ✅ extraction (`extraction-oracle-n20`)

| | Check | Value | Limit | Baseline | Note |
|---|---|---|---|---|---|
| ✅ | Field accuracy on documents read | 1 | ≥ 0.99 | — |  |
| ✅ | Field accuracy, all documents | 0.976 | ≥ 0.95 | — |  |
| ✅ | Document type correct | 1 | ≥ 0.98 | — |  |
| ✅ | Boxes overlapping the truth (IoU >= 0.5) | 0.9941 | ≥ 0.97 | — |  |
| ✅ | Claims escalated (unreadable scans) | 3 | ≤ 5 | — |  |
| ✅ | LLM calls per claim | 2.85 | ≤ 4 | — |  |

### ✅ policy (`policy-oracle-n300`)

| | Check | Value | Limit | Baseline | Note |
|---|---|---|---|---|---|
| ✅ | Decision accuracy | 1 | ≥ 0.99 | — |  |
| ✅ | Payable amount exact | 1 | ≥ 0.98 | — |  |
| ✅ | Every citation is a real clause | 1 | ≥ 1 | — |  |
| ✅ | Cited clauses correct | 1 | ≥ 0.98 | — |  |
| ✅ | Retrieval finds the clauses a claim needs | 1 | ≥ 0.98 | — |  |
| ✅ | Hybrid retrieval recall@5 | 0.975 | ≥ 0.95 | — |  |
| ✅ | Hybrid retrieval MRR | 0.8531 | ≥ 0.8 | — |  |
| ✅ | Claims escalated | 0 | ≤ 3 | — |  |

### ✅ fraud (`fraud`)

| | Check | Value | Limit | Baseline | Note |
|---|---|---|---|---|---|
| ✅ | PR-AUC | 0.9888 | ≥ 0.95 | — |  |
| ✅ | Fraud caught at the review threshold | 0.9333 | ≥ 0.9 | — |  |
| ✅ | Honest claims flagged by the model | 0.0078 | ≤ 0.03 | — |  |
| ✅ | Fraud caught by rule flags | 0.9778 | ≥ 0.95 | — |  |

### ✅ pipeline (`pipeline-oracle-n100`)

| | Check | Value | Limit | Baseline | Note |
|---|---|---|---|---|---|
| ✅ | Fraud paid without a person | 0 | ≤ 0 | — |  |
| ✅ | Fraud sent to a person | 1 | ≥ 1 | — |  |
| ✅ | Automatic decisions correct | 1 | ≥ 0.99 | — |  |
| ✅ | Final decisions correct (after review) | 1 | ≥ 0.99 | — |  |
| ✅ | Decided without a person | 0.46 | ≥ 0.35 | — |  |
| ✅ | Honest claims sent for a fraud look | 0.0241 | ≤ 0.06 | — |  |
| ✅ | Budget breaches | 0 | ≤ 0 | — |  |
| ✅ | Failed graph steps | 0 | ≤ 0 | — |  |
| ✅ | Most LLM calls on one claim | 5 | ≤ 12 | — |  |
| ✅ | Most expensive claim (Rs) | 0.05 | ≤ 25 | — |  |

