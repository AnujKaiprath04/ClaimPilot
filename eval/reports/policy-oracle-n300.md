# Policy agent eval (oracle)

255 non-fraud claims assessed (45 fraud claims skipped: Phase 4).

| Metric | Value |
|---|---|
| Decision accuracy (approve / partial / reject) | 100.0% |
| Payable amount exact (within Rs 1) | 100.0% |
| Reason codes exact | 100.0% |
| Citation accuracy (right clause for each expected reason) | 100.0% |
| Citation validity (cited clause exists in the wording) | 100.0% |
| Retrieval put the needed clause in context | 100.0% |
| Escalated | 0 |
| LLM calls per claim | 0.88 |
| Cost per claim (Rs) | 0.0088 |

## Retrieval benchmark (40 assessor questions)

| Mode | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR |
|---|---|---|---|---|---|
| hybrid | 77.5% | 92.5% | 97.5% | 100.0% | 0.853 |
| vector | 75.0% | 90.0% | 95.0% | 97.5% | 0.836 |
| keyword | 80.0% | 92.5% | 92.5% | 95.0% | 0.862 |

## Expected vs assessed decision

- approve: {'approve': 120}
- partial: {'partial': 93}
- reject: {'reject': 42}
