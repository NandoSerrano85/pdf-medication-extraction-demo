# Accuracy scorecard

Scores for the offline reader only. The clinic notes are eye-clinic notes from one hospital and the patient summaries are made-up patients, so none of them stands for a real case file. The synthetic packets were written by the same people as the parser. None of this is a clinical validation.

## Open data we did not write

**Glaucoma medication dataset** (BSD 3-Clause): 480 de-identified glaucoma clinic notes from one eye institute, 5,520 sentences, labeled by outside annotators for drug name, frequency, route and more. [Source](https://github.com/jche253/Glaucoma_Med_Dataset), [paper](https://pmc.ncbi.nlm.nih.gov/articles/PMC9710490/).

Scored on 2026-12-18 and carried forward, because the set is not on this machine. The notes are real, de-identified patient text. They are downloaded when scoring and never committed.

| Measure | Part open for study | Part held back |
| --- | --- | --- |
| Sentences | 1,104 | 4,416 |
| Drug names found (recall) | 80.4% | 79.7% |
| Drug names reported that were right (precision) | 95.6% | 94.5% |
| Drug names found, when the drug is on our list | 100.0% of 301 | 99.9% of 1162 |
| Sentences with no drug where one was reported | 0.5% | 0.7% |
| Frequency wordings read right | 99.3% of 304 checked | 99.7% of 1,165 checked |
| Frequency wordings read wrong | 0 | 0 |
| Frequency wordings not in our answer key | 0 | 89 |

Most missed in the part open for study: ats (7), pfats (6), pfat (5), refresh (4), ocuvite (4), pred (3), artificial tears (3), at (3), preservative free artificial tears (3), ointment (2).

Frequency wordings left for a person there: `bids` (1), `q/day` (1).

**Synthea patient summaries** (made-up patients from Synthea (Apache 2.0)): 555 made-up patients, each a C-CDA summary of the kind an electronic record exports, with a structured medication list. [Source](https://github.com/synthetichealth/synthea-sample-data), [paper](https://doi.org/10.1093/jamia/ocx079).

Scored on 2026-12-18 and carried forward, because the set is not on this machine. The medication list is the patient's own structured list, printed as a table the way a record viewer would. The page layout is ours, the content is not.

| Measure | Part open for study | Part held back |
| --- | --- | --- |
| Patients with medications | 106 | 429 |
| Pages read | 684 | 2,674 |
| Medications listed | 563 | 2,158 |
| Drug names found | 99.3% | 98.6% |
| Reported as a medication row | 84.5% | 84.6% |
| Dose right | 95.0% of 500 | 93.8% of 1,921 |
| Dose wrong | 1 | 23 |
| Start date right | 77.8% | 77.5% |
| Page right, for rows reported | 100.0% | 99.3% |
| Rows reported that are not in the list | 0 | 0 |

Most missed in the part open for study: Vitamin B 12 5 MG/ML Injectable Solution (2), Mestranol / Norethynodrel [Enovid] (1), Norinyl 1+50 28 Day Pack (1).

## Our own synthetic packets

We wrote these packets and the parser. The scores show nothing has broken. They do not show how the product does on a stranger's records.

| Set | Packets | Medications | Field F1 | Found | Reported and right | Whole row right | Page right |
| --- | --- | --- | --- | --- | --- | --- | --- |
| core | 5 | 27 | 98.8% | 96.3% | 100.0% | 96.3% | 100.0% |
| history | 1 | 3 | 66.7% | 100.0% | 50.0% | 100.0% | 100.0% |
| holdout | 1 | 5 | 45.2% | 40.0% | 100.0% | 0.0% | 100.0% |
| messy | 3 | 13 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| packet | 1 | 3 | 75.0% | 100.0% | 60.0% | 100.0% | 100.0% |

### Medication history

- `history-moreno-back`: 12 of 12 labeled changes found with the right drug, date, dose and page. 0 reported that were not labeled.

### Packet check

- `dupes-chen-knee`: copies 3 of 3, almost the same 1 of 1, another patient 1 of 1, missing records 1 of 1.

## What is not measured

- Prescriber and frequency on open data. No open set labels them in a way that can be scored. Dose and start date are scored on the patient summaries.
- Handwritten pages and recordings. This demo reads typed and scanned pages only.
- The benchmarks most papers use (MIMIC, n2c2). They need a signed data agreement.
- Any hosted model. Only the offline reader is scored.
