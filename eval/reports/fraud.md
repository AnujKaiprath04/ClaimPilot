# Fraud model fraud-xgb-v1: test set data/synthetic

300 claims, 45 fraud.

| Metric | Model | Rule flags only |
|---|---|---|
| PR-AUC | 0.989 | - |
| ROC-AUC | 0.998 | - |
| Precision (sent for review) | 95.5% | 75.9% |
| Recall (fraud caught) | 93.3% | 97.8% |
| False alarms on legitimate claims | 0.8% | 5.5% |
| Precision / recall at high-risk threshold | 97.4% / 84.4% | - |

Review threshold 0.715, high-risk threshold 0.750.

## Recall by fraud pattern

| Pattern | Claims | Model | Rules |
|---|---|---|---|
| duplicate_bill | 11 | 100.0% | 100.0% |
| early_policy_claim | 12 | 75.0% | 100.0% |
| inflated_bill | 12 | 100.0% | 91.7% |
| unusual_length_of_stay | 10 | 100.0% | 100.0% |

## Mean score by scenario

- cataract_sublimit: 0.176
- clean: 0.188
- fraud_duplicate_bill: 0.808
- fraud_early_policy: 0.731
- fraud_inflated_bill: 0.848
- fraud_unusual_los: 0.828
- icu_excess: 0.176
- initial_waiting: 0.202
- non_payables: 0.182
- ped_waiting: 0.182
- room_rent_excess: 0.200
- specific_waiting: 0.181
