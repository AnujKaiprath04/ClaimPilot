# Claim pipeline eval (oracle): 300 claims

| Metric | Value |
|---|---|
| Straight-through (decided without a person) | 45.0% |
| Accuracy of automatic decisions | 100.0% (135 claims) |
| AI recommendation accuracy (all claims with one) | 97.4% |
| Claims with no recommendation (sent to a person) | 32 |
| Fraud claims sent to a person | 100.0% of 45 |
| Fraud claims paid automatically | 0 |
| Legitimate claims flagged for fraud review | 4.3% |
| Reviewer had to override the AI | 23.6% of 165 reviewed |
| Final outcome correct (after review) | 100.0% |
| LLM calls per claim (mean / max) | 4.7 / 5 |
| Cost per claim (mean / max) | Rs 0.0470 / Rs 0.0500 |
| Latency per claim (p50 / p95) | 1733 ms / 4368 ms |
| Budget breaches | 0 |
| Failed graph steps | none |

Routes: {'auto_approve': 135, 'human_review': 165}

## Why claims went to a person

- Rejections: 73
- Fraud risk: 41
- Confidence: 37
- Payout: 33
- No recommendation: 32
- Rule flag: early_policy_claim: 22
- Rule flag: inflated_bill: 11
- Rule flag: duplicate_bill: 10

## Routes by scenario

| Scenario | auto_approve | auto_reject | human_review |
|---|---|---|---|
| cataract_sublimit | 8 | 0 | 4 |
| clean | 81 | 0 | 39 |
| fraud_duplicate_bill | 0 | 0 | 11 |
| fraud_early_policy | 0 | 0 | 12 |
| fraud_inflated_bill | 0 | 0 | 12 |
| fraud_unusual_los | 0 | 0 | 10 |
| icu_excess | 0 | 0 | 9 |
| initial_waiting | 0 | 0 | 12 |
| non_payables | 14 | 0 | 22 |
| ped_waiting | 0 | 0 | 18 |
| room_rent_excess | 32 | 0 | 4 |
| specific_waiting | 0 | 0 | 12 |
