# Stress tests

Stress tests of the offline reader on large public sets. They show where it breaks, not how accurate it is on a case file. The FDA and Medicare files were not made to test a reader, so a disagreement is a lead to look at, not always our mistake.

## FDA adverse event reports (FAERS), July to September 2026

[Source](https://fis.fda.gov/extensions/FPD-QDE-FAERS/FPD-QDE-FAERS.html). US government public data. Run on 2026-12-18.

| Measure | Part open for study | Part held back |
| --- | --- | --- |
| Drug rows | 316,902 | 1,266,084 |
| Rows whose drug the product knows | 88.3% | 88.3% |
| Dose wordings with a number and FDA's amount | 89,232 | 354,221 |
| Dose read the same as FDA's | 89.8% | 89.5% |
| FDA recorded the daily total, we read the single dose | 3.0% | 3.1% |
| Dose read differently | 1.7% | 1.7% |
| Dose not read | 5.4% | 5.7% |
| Wordings with an FDA frequency code we use | 47,236 | 185,631 |
| Frequency read the same as FDA's | 65.5% | 66.0% |
| FDA coded once a day, the wording says otherwise | 18.8% | 18.7% |
| Frequency read differently | 0.5% | 0.5% |
| Frequency not read | 15.2% | 14.8% |

Commonest in the part open for study:

- Dose read differently: `0.0375 milligram, qd (per day, once weekly) (FDA 0.037 mg, read 0.0375 mg)` (10); `132.5 microgram, qid (79.5+53 mcg) (Inhales 2 breath per capsule) (FDA 53 mcg, read 132.5 ` (7); `132.5 microgram, qid (79.5+53 mcg) (Inhales 2 breath per capsule) (FDA 79.5 mcg, read 132.` (7); `THEREAFTER 600MG EVERY 6 MONTHS (FDA 300 mg, read 600 mg)` (6); `40 Milligram Daily; (FDA 20 mg, read 40 mg)` (5); `Daily Dose: 6 milligram|?Dose Description: 3 milligram, bid (FDA 3 mg, read 6 mg)` (5); `800 mg, qd (800 milligram, Once a Day (400 milligram, bid) (FDA 400 mg, read 800 mg)` (4); `1500 mg, qd (750 milligram, bid) (FDA 750 mg, read 1500 mg)` (4); `132.5 microgram, qid (79.5 mcg + 53 mcg capsules) (inhale two breaths per capsule) (FDA 79` (4); `132.5 microgram, qid (79.5 mcg + 53 mcg capsules) (inhale two breaths per capsule) (FDA 53` (4); `0.0375 milligram, qd (per day, twice weekly) (FDA 0.037 mg, read 0.0375 mg)` (4); `10 mg/kg (FDA 400 mg, read 10 mg)` (3).
- Dose not read: `1 every 1 Days` (131); `every 2 weeks` (82); `1-0-0` (41); `1 dose` (31); `1 every 1 Weeks` (23); `1 every 4 Weeks` (19); `0-0-1` (19); `every 14 days` (19); `Frequency : 1` (19); `Day 1` (17); `Every 2 weeks` (16); `1-0-0-0` (16).
- Frequency read differently: `40 Milligram Daily; (FDA Q12H, read once daily)` (5); `Daily Dose: 0.243 mg (FDA /WK, read once daily)` (3); `40 milligram daily (FDA Q12H, read once daily)` (2); `nightly (FDA /WK, read at bedtime)` (2); `4 Dosage forms Daily; (FDA Q6H, read once daily)` (2); `dose unknown, in the morning and evening (FDA Q12H, read once daily)` (2); `as needed doses authorized (FDA /WK, read as needed)` (2); `Daily Dose: 0.072 mg|?Dose Description: 0.5 mg, qw|? First Dose: NOV-2024 (FDA /WK, read o` (2); `150 mg every 3 weeks (FDA /WK, read every 3 weeks)` (2); `Instill 1 drop into both eyes in the morning and at bedtime (FDA BID, read at bedtime)` (2).
- Frequency not read: `20?g/day (FDA QD)` (160); `360 mg, single (FDA QD)` (93); `Dose form: NOT SPECIFIED (FDA QD)` (69); `UNK (FDA QD)` (50); `17.5?g/day (FDA QD)` (32); `ROA: Unknown (FDA QD)` (31); `route Unknown (FDA QD)` (28); `10 milligram (FDA QD)` (23); `100 Milligram (FDA QD)` (19); `400 Milligram (FDA QD)` (17); `1 dosage form, 1 dose per 1 D (FDA QD)` (17); `100 milligram (FDA Q12H)` (16).
- Drugs not known: `SODIUM CHLORIDE` (971); `VITAMINS` (883); `VITAMIN D (VITAMIN D NOS)` (626); `MAGNESIUM` (558); `CALCIUM` (554); `OXYGEN` (529); `UNSPECIFIED INGREDIENT` (468); `FOSCARBIDOPA\FOSLEVODOPA` (447); `HIZENTRA (HUMAN IMMUNOGLOBULIN G)` (345); `DEXTROSE (DEXTROSE MONOHYDRATE)` (323); `CORTISONE ACETATE` (304); `IRON` (299); `VYALEV (FOSCARBIDOPA\FOSLEVODOPA)` (278); `FISH OIL` (277); `MINERALS\VITAMINS` (236); `HUMAN IMMUNOGLOBULIN G` (216); `COENZYME Q10 (DIETARY SUPPLEMENT\UBIDECARENONE)` (203); `PROBIOTICS NOS` (192); `PLUVICTO (LUTETIUM LU-177 VIPIVOTIDE TETRAXETAN)` (190); `POTASSIUM` (178); `CORTISONE` (177); `ZINC` (169); `POLYETHYLENE GLYCOLS` (158); `CABENUVA (CABOTEGRAVIR\RILPIVIRINE)` (146); `BERINERT (HUMAN C1-ESTERASE INHIBITOR)` (146).

## Medicare Part D spending by drug, 2024

[Source](https://data.cms.gov/summary-statistics-on-use-and-payments/medicare-medicaid-spending-by-drug/medicare-part-d-spending-by-drug). US government public data. Run on 2026-12-18.

| Measure | Result |
| --- | --- |
| Drugs Medicare paid for | 3,625 |
| Claims | 1,711,657,015 |
| Drugs the product knows | 71.3% |
| Claims for a drug the product knows | 98.7% |

Most claimed and not known: `Nano 2nd Gen Pen Needle (Pen Needle, Diabetic)` (1,764,963); `Ultra-Fine Mini Pen Needle (Pen Needle, Diabetic)` (894,433); `Sod Sulf-Potass Sulf-Mag Sulf (Sodium, Potassium,Mag Sulfates)` (887,011); `Ultra-Fine Short Pen Needle (Pen Needle, Diabetic)` (819,486); `Gavilyte-G (PEG3350/Sod Sulf,Bicarb,Cl/KCl)` (728,607); `Alcohol Prep Pads (Alcohol Antiseptic Pads)` (629,664); `Ultra-Fine Nano Pen Needle (Pen Needle, Diabetic)` (549,646); `Potassium Citrate ER (Potassium Citrate)` (530,320); `Droplet Pen Needle (Pen Needle, Diabetic)` (398,617); `Calcium Acetate (Calcium Acetate)` (384,757); `Gavilyte-C (PEG3350/Sod Sulf,Bicarb,Cl/KCl)` (380,623); `PEG 3350-Electrolyte (Sodium Chloride/NaHCO3/KCl/PEG)` (356,570); `Autoshield Duo Pen Needle (Pen Needle,Dual Safety,Diabetc)` (356,003); `PEG-3350 And Electrolytes (PEG3350/Sod Sulf,Bicarb,Cl/KCl)` (345,493); `Sodium Chloride* (0.9 % Sodium Chloride)` (345,412); `Lokelma (Sodium Zirconium Cyclosilicate)` (334,671); `Dropsafe Prep Pads (Alcohol Antiseptic Pads)` (309,897); `Armour Thyroid (Thyroid,Pork)` (308,847); `Twinrix (Hepatitis A And B Vaccine/PF)` (298,054); `Santyl (Collagenase Clostridium Hist.)` (260,947); `Single Use Swab (Alcohol Antiseptic Pads)` (231,189); `Comfort Ez Pen Needle (Pen Needle, Diabetic)` (224,226); `Ultra-Fine Micro Pen Needle (Pen Needle, Diabetic)` (212,615); `Fluocinolone Acetonide Oil (Fluocinolone Acetonide Oil)` (193,617); `Easy Touch Alcohol Prep Pads (Alcohol Antiseptic Pads)` (179,144); `Alcohol Pads (Alcohol Antiseptic Pads)` (167,844); `Fenofibric Acid (Fenofibric Acid (Choline))` (163,944); `Veltassa (Patiromer Calcium Sorbitex)` (163,389); `Sutab (Sod Sulf/Pot Chloride/Mag Sulf)` (156,816); `Clenpiq (Sod Picosulf/Mag Ox/Citric Ac)` (154,263).

## FDA drug directory (openFDA NDC)

[Source](https://open.fda.gov/apis/drug/ndc/download/). US government public data (CC0 where it applies). Run on 2026-12-18.

| Measure | Part open for study | Part held back |
| --- | --- | --- |
| Distinct single-drug prescription products | 2,900 | 7,793 |
| Product name the product knows | 54.9% | 62.7% |
| Strength in a unit the reader does not use | 101 | 178 |
| Lines in a unit it does use | 2,799 | 7,615 |
| Reported as a medication row | 93.6% | 94.8% |
| Whole name right | 93.0% | 94.1% |
| Dose right | 93.6% | 94.8% |

Names with no row, by shape, in the part open for study: `has a digit` (81); `has a word under three letters` (42); `plain name` (25); `more than four words` (18); `has punctuation` (13).

Doses read wrong there: none.

## MTSamples typed sample reports

[Source](https://huggingface.co/datasets/harishnair04/mtsamples). Apache 2.0 as posted; the samples come from mtsamples.com. Run on 2026-12-18.

| Measure | Result |
| --- | --- |
| Reports read | 4,966 |
| Reports that crashed the reader | 0 |
| Characters read | 15,157,793 |
| Time | 9.5 seconds (521.4 reports a second) |
| Slowest report | 0.03 seconds |
| Reports with at least one medication row | 19.7% |
| Medication rows | 3,170 |
| Rows whose name the product does not know | 6.4% |
| Known drug with a dose written straight after it | 3,070 |
| Of those, reported as a row with that dose | 94.5% |

Commonest names it does not know, in a fifth of the reports: `versed` (6); `klor-con` (3); `monitored anesthesia care with` (2); `iron` (2); `reopro` (2); `cord was infiltrated with` (1); `enablex` (1); `kerlone` (1); `recommend starting campral` (1); `rhinocort` (1); `hgb` (1); `rocaltrol` (1); `nitro-dur patch` (1); `thorazine` (1); `and dolobid` (1); `crystalloid` (1); `demerol` (1); `visipaque` (1); `renagel` (1); `sensipar` (1).


## Opioid prescription instructions (Goud and others, JAMIA Open 2019)

[Source](https://zenodo.org/records/5004798). CC0, de-identified real prescriptions. Run on 2026-12-19.

| Measure | Part open for study | Part held back |
| --- | --- | --- |
| Prescriptions | 20,614 | 81,168 |
| With the authors' doses a day | 20,439 | 80,563 |
| Doses a day the same as theirs | 98.2% | 98.1% |
| Frequency read, but a range with no single count | 0.7% | 0.7% |
| Doses a day different from theirs | 1.0% | 1.0% |
| Frequency not read | 0.1% | 0.2% |
| With the authors' tablets (or capsules, patches) per dose | 13,742 | 54,391 |
| Tablets per dose the same as theirs | 99.3% | 99.3% |
| Tablets per dose unclear (two different counts in the words) | 0.5% | 0.4% |
| Tablets per dose different from theirs | 0.1% | 0.0% |
| Tablets per dose not read | 0.2% | 0.2% |
| Product lines first seen in this part | 33 | 135 |
| Product lines whose drug we know | 84.8% | 90.4% |
| Product lines reported as a row | 100.0% | 94.1% |

Commonest in the part open for study:

- Frequency not read: `Take 1 tablet by mouth once for 1 dose. Maximum dose of acetaminophen is 3000 mg (theirs 1` (5); `Take 1 tablet by mouth once for 1 dose. (theirs 1, read None)` (3); `Take 2 tablets by mouth once for 1 dose. Maximum dose of acetaminophen is 3000 m (theirs 1` (2).
- A range with no single count: `Take 1 tablet by mouth as needed. (theirs 6, read as needed)` (14); `Take 1 tablet by mouth as needed. Take 1 tablet by mouth for severe pain. 1 per  (theirs 6` (13); `1 as needed at headache onset. 2 per day maximum. (theirs 1, read as needed)` (11); `Place 10 mcg to skin every 7 days. (theirs 0.142857, read every 7 days)` (9); `Place 20 mcg to skin every 7 days. (theirs 0.142857, read every 7 days)` (7); `APPLY ONE PATCH ONCE WEEKLY (theirs 0.142857, read weekly)` (6); `Take 1 tablet by mouth as needed for Pain. (theirs 6, read as needed)` (5); `Take 1 tablet by mouth as needed for Pain. Maximum dose of acetaminophen is 3000 (theirs 6` (5); `Apply 7.5 mcg topically once a week. (theirs 0.142857, read weekly)` (5); `Place 7.5 mcg to skin every 7 days. (theirs 0.142857, read every 7 days)` (5); `Place 1 patch to skin once a week. (theirs 0.142857, read weekly)` (4); `Place 15 mcg to skin every 7 days. (theirs 0.142857, read every 7 days)` (4).
- Doses a day different: `Place 1 patch to skin every 48 hours. (theirs 0.333333, read every 48 hours)` (70); `Take 1-2 tablets by mouth every 6 hours as needed for Pain. Every 4-6 hrs prn pa (theirs 4` (20); `Place 1 patch to skin every 36 hours. (theirs 0.333333, read every 36 hours)` (11); `To be changed every 60 hours. (theirs 0.333333, read every 60 hours)` (10); `Take 1 tablet by mouth every 6 hours as needed. Every 4-6 hrs prn pain (theirs 4, read eve` (7); `Place 1 patch to skin every 48 hours for 30 days. (theirs 0.333333, read every 48 hours)` (6); `Take 1 tablet by mouth 2 times daily as needed. Every 4-6 hrs PRN pain post-oper (theirs 2` (5); `Take 1-2 tablets by mouth every 6 hours as needed for Pain. Every 4-6 hours as n (theirs 4` (5); `Take 1 tablet by mouth 5 times daily for 28 days. One tablet by mouth every four (theirs 5` (3); `Take 1 tablet by mouth 3 times daily as needed. Take 1 tab by mouth 3 times dail (theirs 3` (3); `TAKE ONE TABLET BY MOUTH EVERY 4 - 6 HOURS AS NEEDED PAIN , (theirs 4, read every 4 to 6 h` (3); `Place 1 patch to skin every 48 hours for 30 days. Do not fill until 8/5/2017 (theirs 0.333` (2).
- Product lines with no row: none.


## Fresh made-up patients from the Synthea generator

[Source](https://github.com/synthetichealth/synthea). Apache 2.0 generator, made-up patients. Run on 2026-12-18.

| Measure | Result |
| --- | --- |
| Patients generated | 2,271 |
| Patients with a medication list | 2,223 |
| Pages read | 14,617 |
| Medications listed | 15,612 |
| Drug name found | 98.5% |
| Reported as a row | 91.2% |
| Dose right | 91.2% of 15,607 (9 wrong) |
| Start date right | 78.7% (367 wrong) |
| Page right | 99.1% |
| Rows for a drug not in the patient's list | 0 |
| Time | 571.6 seconds |

Most missed: `Vitamin B12 5 MG/ML Injectable Solution` (131); `25 ML protamine sulfate (USP) 10 MG/ML Injection` (89); `proparacaine hydrochloride 5 MG/ML Ophthalmic Solution` (11); `Mestranol / Norethynodrel` (5); `Milnacipran hydrochloride 100 MG Oral Tablet` (4); `reteplase 10 UNT Injection` (1).

## ClinOCR-Bench scanned clinical documents

[Source](https://github.com/ClinOCR-Bench/ClinOCR-Bench). MIT. Run on 2026-12-18.

| Kind of scan | Documents held back | True words found | Nothing read | Crashed | Seconds a document | True words found, study part |
| --- | --- | --- | --- | --- | --- | --- |
| normal | 56 | 98.9% | 0 | 0 | 1.7 | 98.4% |
| tables | 56 | 96.3% | 0 | 0 | 4.7 | 94.4% |
| rotated | 56 | 99.1% | 0 | 0 | 7.2 | 94.5% |
| poor | 56 | 80.9% | 1 | 0 | 4.1 | 98.0% |
| mixed | 48 | 32.8% | 5 | 0 | 3.3 | 29.1% |
