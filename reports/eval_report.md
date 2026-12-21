# Extraction evaluation

Synthetic fictional charts only. Scores are for this demo's extractor, not a clinical validation.

Generated 2026-12-21T04:12:27+00:00. Cases: 5.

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
| history-moreno-back | 3 | 6 | 0.667 | 0.667 | 1.000 | 1.000 |
| holdout-okafor-mixed | 5 | 2 | 0.571 | 0.452 | 0.000 | 1.000 |
| messy-ruiz-table | 5 | 5 | 1.000 | 1.000 | 1.000 | 1.000 |
| messy-park-sig | 4 | 4 | 1.000 | 1.000 | 1.000 | 1.000 |
| messy-ito-discharge | 4 | 4 | 1.000 | 1.000 | 1.000 | 1.000 |
| dupes-chen-knee | 3 | 5 | 0.750 | 0.750 | 1.000 | 1.000 |

## Set: history (1 cases)

Scored apart from the numbers above. The Overall, Typed and Scanned sections cover the core set only.

| Field | TP | FP | FN | Precision | Recall | F1 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| medication_name | 3 | 3 | 0 | 0.500 | 1.000 | 0.667 |
| dose | 3 | 3 | 0 | 0.500 | 1.000 | 0.667 |
| frequency | 3 | 3 | 0 | 0.500 | 1.000 | 0.667 |
| start_date | 3 | 3 | 0 | 0.500 | 1.000 | 0.667 |
| prescriber | 3 | 3 | 0 | 0.500 | 1.000 | 0.667 |
| fields micro | 15 | 15 | 0 | 0.500 | 1.000 | 0.667 |
| medication (name) | 3 | 3 | 0 | 0.500 | 1.000 | 0.667 |

Exact match (all fields and page): 1.000 (3/3).

Page citation accuracy (aligned medications): 1.000.

Field page accuracy (true-positive values): 1.000.

## Set: holdout (1 cases)

Scored apart from the numbers above. The Overall, Typed and Scanned sections cover the core set only.

| Field | TP | FP | FN | Precision | Recall | F1 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| medication_name | 2 | 0 | 3 | 1.000 | 0.400 | 0.571 |
| dose | 2 | 0 | 3 | 1.000 | 0.400 | 0.571 |
| frequency | 2 | 0 | 3 | 1.000 | 0.400 | 0.571 |
| start_date | 0 | 0 | 4 | n/a | 0.000 | n/a |
| prescriber | 1 | 1 | 3 | 0.500 | 0.250 | 0.333 |
| fields micro | 7 | 1 | 16 | 0.875 | 0.304 | 0.452 |
| medication (name) | 2 | 0 | 3 | 1.000 | 0.400 | 0.571 |

Exact match (all fields and page): 0.000 (0/5).

Page citation accuracy (aligned medications): 1.000.

Field page accuracy (true-positive values): 1.000.

## Set: messy (3 cases)

Scored apart from the numbers above. The Overall, Typed and Scanned sections cover the core set only.

| Field | TP | FP | FN | Precision | Recall | F1 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| medication_name | 13 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| dose | 13 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| frequency | 13 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| start_date | 12 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| prescriber | 12 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| fields micro | 63 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| medication (name) | 13 | 0 | 0 | 1.000 | 1.000 | 1.000 |

Exact match (all fields and page): 1.000 (13/13).

Page citation accuracy (aligned medications): 1.000.

Field page accuracy (true-positive values): 1.000.

## Set: packet (1 cases)

Scored apart from the numbers above. The Overall, Typed and Scanned sections cover the core set only.

| Field | TP | FP | FN | Precision | Recall | F1 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| medication_name | 3 | 2 | 0 | 0.600 | 1.000 | 0.750 |
| dose | 3 | 2 | 0 | 0.600 | 1.000 | 0.750 |
| frequency | 3 | 2 | 0 | 0.600 | 1.000 | 0.750 |
| start_date | 3 | 2 | 0 | 0.600 | 1.000 | 0.750 |
| prescriber | 3 | 2 | 0 | 0.600 | 1.000 | 0.750 |
| fields micro | 15 | 10 | 0 | 0.600 | 1.000 | 0.750 |
| medication (name) | 3 | 2 | 0 | 0.600 | 1.000 | 0.750 |

Exact match (all fields and page): 1.000 (3/3).

Page citation accuracy (aligned medications): 1.000.

Field page accuracy (true-positive values): 1.000.

## Misses and extras

### case-hale-htn

- missing_medication `chlorthalidone` medication_name (typed): expected `chlorthalidone` actual ``

### history-moreno-back

- extra_medication `cyclobenzaprine` medication_name (typed): expected `` actual `cyclobenzaprine`
- extra_medication `ibuprofen` medication_name (typed): expected `` actual `ibuprofen`
- extra_medication `gabapentin` medication_name (typed): expected `` actual `gabapentin`

### holdout-okafor-mixed

- missing_field `amlodipine` start_date (typed): expected `2025-03-04` actual ``
- value_mismatch `amlodipine` prescriber (typed): expected `Dr. Omar Reyes` actual `Dr. Priya Shah`
- missing_field `insulin lispro` start_date (typed): expected `2025-08-09` actual ``
- missing_medication `carvedilol` medication_name (typed): expected `carvedilol` actual ``
- missing_medication `metformin er` medication_name (typed): expected `metformin er` actual ``
- missing_medication `vitamin d3` medication_name (typed): expected `vitamin d3` actual ``

### dupes-chen-knee

- extra_medication `tramadol` medication_name (typed): expected `` actual `tramadol`
- extra_medication `warfarin` medication_name (typed): expected `` actual `warfarin`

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
