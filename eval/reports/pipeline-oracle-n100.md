# Claim pipeline eval (oracle): 100 claims

| Metric | Value |
|---|---|
| Straight-through (decided without a person) | 46.0% |
| Accuracy of automatic decisions | 100.0% (46 claims) |
| AI recommendation accuracy (all claims with one) | 96.6% |
| Claims with no recommendation (sent to a person) | 11 |
| Fraud claims sent to a person | 100.0% of 17 |
| Fraud claims paid automatically | 0 |
| Legitimate claims flagged for fraud review | 2.4% |
| Reviewer had to override the AI | 25.9% of 54 reviewed |
| Final outcome correct (after review) | 100.0% |
| LLM calls per claim (mean / max) | 4.71 / 5 |
| Cost per claim (mean / max) | Rs 0.0471 / Rs 0.0500 |
| Latency per claim (p50 / p95) | 2240 ms / 6377 ms |
| Budget breaches | 0 |
| Failed graph steps | none |

Routes: {'auto_approve': 46, 'human_review': 54}

## Why claims went to a person

- Rejections: 23
- Fraud risk: 15
- Confidence: 12
- No recommendation: 11
- Payout: 11
- Rule flag: early_policy_claim: 7
- Rule flag: unusual_length_of_stay: 5
- Rule flag: inflated_bill: 4

## Routes by scenario

| Scenario | auto_approve | auto_reject | human_review |
|---|---|---|---|
| cataract_sublimit | 3 | 0 | 1 |
| clean | 28 | 0 | 10 |
| fraud_duplicate_bill | 0 | 0 | 3 |
| fraud_early_policy | 0 | 0 | 5 |
| fraud_inflated_bill | 0 | 0 | 4 |
| fraud_unusual_los | 0 | 0 | 5 |
| icu_excess | 0 | 0 | 5 |
| initial_waiting | 0 | 0 | 3 |
| non_payables | 2 | 0 | 8 |
| ped_waiting | 0 | 0 | 5 |
| room_rent_excess | 13 | 0 | 2 |
| specific_waiting | 0 | 0 | 3 |