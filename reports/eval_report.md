# Extraction evaluation

Synthetic fictional charts only. Scores are for this demo's extractor, not a clinical validation.

Generated 2026-12-13T19:43:42+00:00. Cases: 5.

Matching is exact on normalized values. US month/day order is assumed for numeric dates.
A field with no value on either side is ignored. A mismatch counts as both a false positive and a false negative.
Page-citation correctness is the share of aligned medications whose cited page equals the labeled page,
and, separately, the share of true-positive field values whose own page citation matches.

## Overall

| Field | TP | FP | FN | Precision | Recall | F1 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| medication_name | 26 | 0 | 1 | 1.000 | 0.963 | 0.981 |
| dose | 26 | 0 | 1 | 1.000 | 0.963 | 0.981 |
| frequency | 26 | 0 | 1 | 1.000 | 0.963 | 0.981 |
| start_date | 25 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| prescriber | 25 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| fields micro | 128 | 0 | 3 | 1.000 | 0.977 | 0.988 |
| medication (name) | 26 | 0 | 1 | 1.000 | 0.963 | 0.981 |

Exact match (all fields and page): 0.963 (26/27).

Page citation accuracy (aligned medications): 1.000.

Field page accuracy (true-positive values): 1.000.

## Typed pages

| Field | TP | FP | FN | Precision | Recall | F1 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| medication_name | 19 | 0 | 1 | 1.000 | 0.950 | 0.974 |
| dose | 19 | 0 | 1 | 1.000 | 0.950 | 0.974 |
| frequency | 19 | 0 | 1 | 1.000 | 0.950 | 0.974 |
| start_date | 18 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| prescriber | 18 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| fields micro | 93 | 0 | 3 | 1.000 | 0.969 | 0.984 |
| medication (name) | 19 | 0 | 1 | 1.000 | 0.950 | 0.974 |

Exact match (all fields and page): 0.950 (19/20).

Page citation accuracy (aligned medications): 1.000.

Field page accuracy (true-positive values): 1.000.

## Scanned pages

| Field | TP | FP | FN | Precision | Recall | F1 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| medication_name | 7 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| dose | 7 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| frequency | 7 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| start_date | 7 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| prescriber | 7 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| fields micro | 35 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| medication (name) | 7 | 0 | 0 | 1.000 | 1.000 | 1.000 |

Exact match (all fields and page): 1.000 (7/7).

Page citation accuracy (aligned medications): 1.000.

Field page accuracy (true-positive values): 1.000.

## Per case

| Case | Gold meds | Predicted | Name F1 | Field F1 | Exact match | Page citation |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| case-hale-htn | 6 | 5 | 0.909 | 0.943 | 0.833 | 1.000 |
| case-okonkwo-dm | 6 | 6 | 1.000 | 1.000 | 1.000 | 1.000 |
| case-vega-copd | 5 | 5 | 1.000 | 1.000 | 1.000 | 1.000 |
| case-adler-thyroid | 4 | 4 | 1.000 | 1.000 | 1.000 | 1.000 |
| case-singh-scan | 6 | 6 | 1.000 | 1.000 | 1.000 | 1.000 |

## Misses and extras

### case-hale-htn

- missing_medication `chlorthalidone` medication_name (typed): expected `chlorthalidone` actual ``

## Cost per case

Estimates from config/pricing.yaml. Offline runs are hypothetical: no API call was made and nothing was billed.

| Case | Provider | Model priced | Input tokens | Output tokens | Token source | Est. USD | Hypothetical |
| --- | --- | --- | ---: | ---: | --- | ---: | --- |
| case-hale-htn | offline | claude-sonnet-5-5 | 1112 | 1174 | char_estimate | 0.013964 | yes |
| case-okonkwo-dm | offline | claude-sonnet-5-5 | 1005 | 1517 | char_estimate | 0.017180 | yes |
| case-vega-copd | offline | claude-sonnet-5-5 | 896 | 1257 | char_estimate | 0.014362 | yes |
| case-adler-thyroid | offline | claude-sonnet-5-5 | 886 | 862 | char_estimate | 0.010392 | yes |
| case-singh-scan | offline | claude-sonnet-5-5 | 759 | 1491 | char_estimate | 0.016428 | yes |

Sum of estimated costs: $0.072326.

Prices are the on-demand list prices in `config/pricing.yaml`. They are estimates, not invoices.
