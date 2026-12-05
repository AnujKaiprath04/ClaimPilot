# Extraction eval (oracle, 20 claims)

| Metric | Value |
|---|---|
| Field accuracy (all labelled fields) | 97.6% (1708/1750) |
| Field accuracy (extracted documents only) | 100.0% (1708/1708) |
| Bounding box IoU >= 0.5 (correct fields) | 99.4% (1698/1708) |
| Mean bounding box IoU | 0.7481 |
| Document classification | 100.0% (60/60) |
| Documents escalated | 3/60 |
| Claims escalated | 3/20 |
| Cost per claim (Rs, mean) | 0.0285 |
| LLM calls per claim (mean) | 2.85 |
| Latency p50 / p95 (ms, incl. OCR) | 5416 / 12041 |

## By document

| Document | Accuracy |
|---|---|
| claim_form | 85.0% (238/280) |
| discharge_summary | 100.0% (206/206) |
| hospital_bill | 100.0% (1264/1264) |

## By page quality

| Quality | Accuracy |
|---|---|
| digital_pdf | 100.0% (1096/1096) |
| scan | 100.0% (612/612) |
| scan_low_quality | 0.0% (0/42) |

## Accuracy by confidence band

| Band | Accuracy |
|---|---|
| amber | 100.0% (2/2) |
| green | 100.0% (1697/1697) |
| red | 100.0% (9/9) |

Routes: {'text': 57, 'none': 3}

Escalation reasons: {'page unreadable': 3}

Consistency issues raised: {}
