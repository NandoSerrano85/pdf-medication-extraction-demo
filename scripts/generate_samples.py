#!/usr/bin/env python3
"""Write the synthetic case PDFs committed under data/samples.

Every page is stamped SYNTHETIC. Names, dates, and clinics are fictional.
Scanned pages are rendered to an image, skewed, lightly noised, and embedded
with no text layer so the pipeline has to OCR them.

Run from the repo root after installing the package:

    python scripts/generate_samples.py
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

import pymupdf
from reportlab.lib.colors import Color, white
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from medextract.scan import replace_pages_with_scans  # noqa: E402

SAMPLES = ROOT / "data" / "samples"
PAGE_W, PAGE_H = 612, 792
LEFT = 48
RIGHT = 564
MAX_W = RIGHT - LEFT
BODY = 10.5
LEADING = 14

DISCLAIMER = "SYNTHETIC FICTIONAL DOCUMENT — NOT A REAL PATIENT — NOT FOR CLINICAL USE"


def main() -> None:
    SAMPLES.mkdir(parents=True, exist_ok=True)
    manifest = []
    for case in CASES:
        dest = SAMPLES / case["file"]
        _write_case(case, dest)
        _assert_text_layers(dest, case)
        manifest.append(
            {
                "case_id": case["case_id"],
                "file": case["file"],
                "title": case["title"],
                "summary": case["summary"],
                "synthetic": True,
            }
        )
    (SAMPLES / "manifest.json").write_text(
        json.dumps({"synthetic": True, "cases": manifest}, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"wrote {len(manifest)} synthetic PDFs in {SAMPLES}")


def _write_case(case: dict, dest: Path) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        text_pdf = Path(tmp) / "text.pdf"
        _write_text_pdf(text_pdf, case["pages"])
        scan = case.get("scan")
        if not scan:
            dest.write_bytes(text_pdf.read_bytes())
            return
        if scan == "all":
            indexes = set(range(len(case["pages"])))
        elif scan == "last":
            indexes = {len(case["pages"]) - 1}
        else:
            raise ValueError(scan)
        replace_pages_with_scans(
            text_pdf,
            dest,
            indexes,
            seed=case["seed"],
            skews=[1.15, -0.8, 1.35, -1.05],
        )


def _write_text_pdf(path: Path, pages: list[dict]) -> None:
    pdf = canvas.Canvas(str(path), pagesize=(PAGE_W, PAGE_H))
    pdf.setTitle("SYNTHETIC fictional case")
    pdf.setAuthor("synthetic-demo")
    pdf.setSubject(DISCLAIMER)
    total = len(pages)
    for number, page in enumerate(pages, start=1):
        _draw_page(pdf, page, number, total)
        pdf.showPage()
    pdf.save()


def _draw_page(pdf: canvas.Canvas, page: dict, number: int, total: int) -> None:
    pdf.saveState()
    pdf.setFillColor(Color(0.86, 0.86, 0.84))
    pdf.translate(306, 396)
    pdf.rotate(32)
    pdf.setFont("Times-Bold", 54)
    pdf.drawCentredString(0, 0, "SYNTHETIC")
    pdf.restoreState()

    pdf.setFillColor(Color(0.11, 0.29, 0.27))
    pdf.rect(0, 752, PAGE_W, 40, fill=1, stroke=0)
    pdf.setFillColor(white)
    pdf.setFont("Times-Bold", 8)
    pdf.drawString(LEFT, 768, DISCLAIMER)

    pdf.setFillColor(Color(0.15, 0.15, 0.15))
    pdf.setFont("Times-Italic", 8)
    pdf.drawString(LEFT, 34, DISCLAIMER)
    pdf.drawRightString(RIGHT, 34, f"Page {number} of {total}")

    y = 730
    for kind, text in page["blocks"]:
        if kind == "gap":
            y -= 8
            continue
        if kind == "h1":
            y -= 4
            pdf.setFillColor(Color(0.11, 0.29, 0.27))
            pdf.setFont("Times-Bold", 16)
            pdf.drawString(LEFT, y, text)
            y -= 22
            continue
        if kind == "h2":
            pdf.setFillColor(Color(0.2, 0.2, 0.2))
            pdf.setFont("Times-Bold", 12)
            pdf.drawString(LEFT, y, text)
            y -= 16
            continue
        if kind == "rec":
            font, size = "Times-Roman", BODY
            width = stringWidth(text, font, size)
            if width > MAX_W:
                raise SystemExit(f"Record line is wider than the page ({width:.0f}pt): {text}")
            pdf.setFillColor(Color(0.1, 0.1, 0.1))
            pdf.setFont(font, size)
            pdf.drawString(LEFT, y, text)
            y -= LEADING
        elif kind == "p":
            y = _wrap(pdf, text, y)
        else:
            raise SystemExit(f"Unknown block {kind}")
        if y < 56:
            raise SystemExit(f"Page overflow on page {number}: {text[:60]}")


def _wrap(pdf: canvas.Canvas, text: str, y: float) -> float:
    pdf.setFillColor(Color(0.12, 0.12, 0.12))
    pdf.setFont("Times-Roman", BODY)
    line = ""
    for word in text.split():
        trial = word if not line else f"{line} {word}"
        if stringWidth(trial, "Times-Roman", BODY) <= MAX_W:
            line = trial
            continue
        pdf.drawString(LEFT, y, line)
        y -= LEADING
        line = word
    if line:
        pdf.drawString(LEFT, y, line)
        y -= LEADING
    return y


def _assert_text_layers(path: Path, case: dict) -> None:
    document = pymupdf.open(path)
    try:
        scan = case.get("scan")
        for index, page in enumerate(document):
            letters = sum(1 for char in page.get_text("text") if char.isalnum())
            scanned = scan == "all" or (scan == "last" and index == len(case["pages"]) - 1)
            if scanned and letters >= 20:
                raise SystemExit(f"{path.name} page {index + 1} still has a text layer ({letters} letters)")
            if not scanned and letters < 40:
                raise SystemExit(f"{path.name} page {index + 1} lost its text ({letters} letters)")
    finally:
        document.close()


def _page(*blocks: tuple[str, str]) -> dict:
    return {"blocks": list(blocks)}


CASES = [
    {
        "case_id": "case-hale-htn",
        "file": "case-hale-htn.pdf",
        "title": "Hypertension treatment request",
        "summary": "Typed request, progress note, medication list, and a messy fax page.",
        "seed": 10041,
        "scan": None,
        "pages": [
            _page(
                ("h1", "Outpatient treatment request"),
                ("rec", "Patient: Morgan Hale"),
                ("rec", "MRN: SYN-10041"),
                ("rec", "DOB: 1979-04-12 (fictional)"),
                ("rec", "Ordering provider: Dr. Elena Cho"),
                ("rec", "Request date: November 2, 2025"),
                ("gap", ""),
                ("h2", "Reason for request"),
                (
                    "p",
                    "Hypertension remains above the clinic goal on the current regimen. "
                    "This request asks the demo pharmacy to continue listed therapy and to "
                    "fill a new calcium-channel blocker, which is ordered in the progress note.",
                ),
                (
                    "p",
                    "The patient remains on chlorthalidone (twenty five mg each morning) since last spring.",
                ),
                (
                    "p",
                    "No other new chronic medications are ordered on this page. "
                    "The reconciled list is the medication list in this packet.",
                ),
                ("gap", ""),
                ("p", "Signature: Dr. Elena Cho, fictional clinician. This packet is synthetic."),
            ),
            _page(
                ("h1", "Progress note"),
                ("rec", "Patient: Morgan Hale"),
                ("rec", "MRN: SYN-10041"),
                ("rec", "Date of service: November 2, 2025"),
                ("rec", "Ordering provider: Dr. Elena Cho"),
                ("gap", ""),
                ("h2", "Interval history"),
                (
                    "p",
                    "Home readings have been high. The patient reports taking the morning tablet. "
                    "Adherence to the bedtime lipid tablet was also discussed.",
                ),
                ("gap", ""),
                ("h2", "Assessment and plan"),
                (
                    "rec",
                    "Started amlodipine 5 mg by mouth once daily on November 2, 2025. Prescriber: Dr. Elena Cho.",
                ),
                (
                    "p",
                    "The rest of the home regimen is unchanged. Use the medication list for those orders. "
                    "Do not invent doses from this paragraph.",
                ),
                ("gap", ""),
                ("p", "Return visit in four weeks. Synthetic note for extraction practice."),
            ),
            _page(
                ("h1", "Medication list"),
                ("rec", "Patient: Morgan Hale"),
                ("rec", "MRN: SYN-10041"),
                ("rec", "Ordering provider: Dr. Elena Cho"),
                ("rec", "List reconciled: November 2, 2025"),
                ("gap", ""),
                (
                    "rec",
                    "1. Lisinopril 10 mg by mouth once daily. Start date: January 15, 2024. Prescriber: Dr. Elena Cho.",
                ),
                (
                    "rec",
                    "2. Hydrochlorothiazide 25 mg by mouth QD. Start date: 01/15/2024. Prescriber: Dr. Elena Cho.",
                ),
                (
                    "rec",
                    "3. Atorvastatin 20 mg by mouth QHS. Start date: 1 Jun 2022. Prescriber: Dr. Elena Cho.",
                ),
                (
                    "rec",
                    "4. Aspirin 81 mg by mouth daily. Start date: 2022-06-01. Prescriber: Dr. Elena Cho.",
                ),
                ("gap", ""),
                ("p", "Allergies: no known drug allergies (synthetic)."),
                ("p", "Discontinued medications are not kept on this list."),
            ),
            _page(
                ("h1", "Fax cover and markup"),
                ("rec", "SYNTHETIC FAX — NOT A REAL TRANSMISSION"),
                ("rec", "From: Demo Outpatient Clinic"),
                ("rec", "To: Demo pharmacy queue"),
                ("rec", "Re: Morgan Hale    SYN-10041"),
                ("gap", ""),
                (
                    "rec",
                    "STOP Metoprolol tartrate 50 mg twice daily. Discontinued 2024-08-01. Do not restart.",
                ),
                ("rec", "ASA 81 mg daily — duplicate stamp, see medication list."),
                ("rec", "Lisinopril 10 — unit missing on this copy; do not use this line."),
                ("gap", ""),
                (
                    "p",
                    "Nurse scribble: water pill in the morning. Smudge. Illegible signature follows.",
                ),
                (
                    "p",
                    "The fax machine printed a nonsense page count. Ignore the counter.",
                ),
                (
                    "rec",
                    "Ibuprofen 200 mg by mouth as needed. Not prescribed by this clinic.",
                ),
                ("gap", ""),
                ("p", "End of messy page. Synthetic markup for the extractor to skip."),
            ),
        ],
    },
    {
        "case_id": "case-okonkwo-dm",
        "file": "case-okonkwo-dm.pdf",
        "title": "Diabetes follow-up",
        "summary": "Typed request, insulin change in a progress note, medication list, and a phone-note page.",
        "seed": 10042,
        "scan": None,
        "pages": [
            _page(
                ("h1", "Treatment request"),
                ("rec", "Patient: Samira Okonkwo"),
                ("rec", "MRN: SYN-10042"),
                ("rec", "DOB: 1968-09-09 (fictional)"),
                ("rec", "Ordering provider: Dr. Luis Ortega"),
                ("rec", "Request date: January 9, 2026"),
                ("gap", ""),
                (
                    "p",
                    "Type 2 diabetes follow-up. The last A1c in this fictional chart was 8.4 percent. "
                    "She has taken metformin for two years; the dose is on the medication list, not in this sentence.",
                ),
                (
                    "p",
                    "Request: continue current glucose-lowering therapy and the bedtime insulin order written in the progress note.",
                ),
                (
                    "p",
                    "This page intentionally names metformin without a dose so an extractor must not invent one.",
                ),
            ),
            _page(
                ("h1", "Progress note"),
                ("rec", "Patient: Samira Okonkwo"),
                ("rec", "MRN: SYN-10042"),
                ("rec", "Date of service: February 11, 2025"),
                ("rec", "Ordering provider: Dr. Luis Ortega"),
                ("gap", ""),
                (
                    "rec",
                    "Continue insulin glargine 18 units subcutaneously at bedtime. Start date: 2025-02-11. Prescriber: Dr. Luis Ortega.",
                ),
                (
                    "rec",
                    "Continue metformin 1000 mg by mouth BID. Start date: 03/02/2023. Prescriber: Dr. Luis Ortega.",
                ),
                ("p", "Diet counseling was repeated. No new statin dose is written here."),
                ("gap", ""),
                ("p", "Synthetic progress note."),
            ),
            _page(
                ("h1", "Medication list"),
                ("rec", "Patient: Samira Okonkwo"),
                ("rec", "MRN: SYN-10042"),
                ("rec", "Ordering provider: Dr. Luis Ortega"),
                ("rec", "List reconciled: January 9, 2026"),
                ("gap", ""),
                (
                    "rec",
                    "1. Metformin 1000 mg by mouth twice daily. Start date: March 2, 2023. Prescriber: Dr. Luis Ortega.",
                ),
                (
                    "rec",
                    "2. Empagliflozin 10 mg by mouth once daily. Start date: 2024-09-18. Prescriber: Dr. Luis Ortega.",
                ),
                (
                    "rec",
                    "3. Atorvastatin 40 mg by mouth at bedtime. Start date: November 3, 2021. Prescriber: Dr. Luis Ortega.",
                ),
                (
                    "rec",
                    "4. Lisinopril 20 mg by mouth once daily. Start date: 2021-11-03. Prescriber: Dr. Luis Ortega.",
                ),
                ("gap", ""),
                (
                    "p",
                    "Insulin glargine is ordered in the progress note and is easy to miss if a reader only looks at this list. It is still an active order.",
                ),
            ),
            _page(
                ("h1", "Phone note and markup"),
                ("rec", "Patient: Samira Okonkwo"),
                ("rec", "MRN: SYN-10042"),
                ("rec", "Sheet date: January 9, 2026"),
                ("gap", ""),
                (
                    "p",
                    "HOLD metformin this week if vomiting. This is a temporary hold, not a new order, and it does not replace the list.",
                ),
                (
                    "rec",
                    "Acetaminophen 500 mg by mouth q6h PRN for headache. Start date: 2026-01-09. Prescriber: Dr. Luis Ortega.",
                ),
                (
                    "rec",
                    "Ibuprofen 200 mg by mouth as needed. Not prescribed by this clinic.",
                ),
                ("gap", ""),
                ("p", "Smudged footer. Synthetic phone note."),
            ),
        ],
    },
    {
        "case_id": "case-vega-copd",
        "file": "case-vega-copd.pdf",
        "title": "COPD exacerbation",
        "summary": "Typed request, steroid order, inhaler list, and a scanned outside note.",
        "seed": 10043,
        "scan": "last",
        "pages": [
            _page(
                ("h1", "Treatment request"),
                ("rec", "Patient: Riley Vega"),
                ("rec", "MRN: SYN-10043"),
                ("rec", "DOB: 1954-12-03 (fictional)"),
                ("rec", "Ordering provider: Dr. Hannah Brooks"),
                ("rec", "Request date: February 1, 2026"),
                ("gap", ""),
                (
                    "p",
                    "COPD exacerbation. The patient is more short of breath for two days. "
                    "Inhalers are listed on the medication list. A short steroid course is written in the progress note.",
                ),
                (
                    "p",
                    "This request does not restate inhaler doses. Do not copy a dose from memory.",
                ),
            ),
            _page(
                ("h1", "Progress note"),
                ("rec", "Patient: Riley Vega"),
                ("rec", "MRN: SYN-10043"),
                ("rec", "Date of service: February 1, 2026"),
                ("rec", "Ordering provider: Dr. Hannah Brooks"),
                ("gap", ""),
                (
                    "rec",
                    "Started prednisone 40 mg by mouth once daily on February 1, 2026. Prescriber: Dr. Hannah Brooks.",
                ),
                (
                    "p",
                    "Five-day course for an exacerbation. The course is an active order on this page.",
                ),
                ("p", "Inhalers unchanged. See the medication list."),
                ("gap", ""),
                ("p", "Synthetic note."),
            ),
            _page(
                ("h1", "Medication list"),
                ("rec", "Patient: Riley Vega"),
                ("rec", "MRN: SYN-10043"),
                ("rec", "Ordering provider: Dr. Hannah Brooks"),
                ("rec", "List reconciled: February 1, 2026"),
                ("gap", ""),
                (
                    "rec",
                    "1. Tiotropium 18 mcg inhaled once daily. Start date: 2023-05-20. Prescriber: Dr. Hannah Brooks.",
                ),
                (
                    "rec",
                    "2. Albuterol 90 mcg inhaled every 6 hours as needed. Start date: May 20, 2023. Prescriber: Dr. Hannah Brooks.",
                ),
                (
                    "rec",
                    "3. Fluticasone-salmeterol 250/50 mcg inhaled BID. Start date: 01/08/2024. Prescriber: Dr. Hannah Brooks.",
                ),
                ("gap", ""),
                ("p", "Spacer technique reviewed. Synthetic list."),
            ),
            _page(
                ("h1", "Outside note"),
                ("rec", "SCANNED COPY — SYNTHETIC"),
                ("rec", "Patient: Riley Vega"),
                ("rec", "MRN: SYN-10043"),
                ("gap", ""),
                (
                    "rec",
                    "Montelukast 10 mg by mouth once daily. Discontinued 2025-06-01. Do not restart.",
                ),
                (
                    "rec",
                    "Budesonide 0.5 mg inhaled twice daily. Start date: 2024-07-14. Prescriber: Dr. Hannah Brooks.",
                ),
                (
                    "p",
                    "Albuterol inhaler confirmed with the patient. No separate dose is written on this scan.",
                ),
                ("gap", ""),
                ("p", "Photocopy edge. The stamp sits in the margin, not across the orders."),
                ("p", "End of scanned attachment."),
            ),
        ],
    },
    {
        "case_id": "case-adler-thyroid",
        "file": "case-adler-thyroid.pdf",
        "title": "Thyroid and mood follow-up",
        "summary": "Typed request, progress note, medication list, and an incomplete scrap page.",
        "seed": 10044,
        "scan": None,
        "pages": [
            _page(
                ("h1", "Treatment request"),
                ("rec", "Patient: Quinn Adler"),
                ("rec", "MRN: SYN-10044"),
                ("rec", "DOB: 1986-06-21 (fictional)"),
                ("rec", "Ordering provider: Dr. Mei Laurent"),
                ("rec", "Request date: April 22, 2024"),
                ("gap", ""),
                (
                    "p",
                    "Hypothyroidism and a new antidepressant. Levothyroxine dose is stable; "
                    "the microgram strength is on the medication list only.",
                ),
                ("p", "Please fill the orders on the list. This page has no doses."),
            ),
            _page(
                ("h1", "Progress note"),
                ("rec", "Patient: Quinn Adler"),
                ("rec", "MRN: SYN-10044"),
                ("rec", "Date of service: April 22, 2024"),
                ("rec", "Ordering provider: Dr. Mei Laurent"),
                ("gap", ""),
                (
                    "rec",
                    "Continue levothyroxine 75 mcg by mouth once daily. Start date: August 14, 2019. Prescriber: Dr. Mei Laurent.",
                ),
                (
                    "rec",
                    "Started sertraline 50 mg by mouth once daily on 2024-04-22. Prescriber: Dr. Mei Laurent.",
                ),
                ("p", "Mood follow-up in six weeks. Synthetic note."),
            ),
            _page(
                ("h1", "Medication list"),
                ("rec", "Patient: Quinn Adler"),
                ("rec", "MRN: SYN-10044"),
                ("rec", "Ordering provider: Dr. Mei Laurent"),
                ("rec", "List reconciled: April 22, 2024"),
                ("gap", ""),
                (
                    "rec",
                    "1. Levothyroxine 75 mcg by mouth once daily. Start date: 2019-08-14. Prescriber: Dr. Mei Laurent.",
                ),
                (
                    "rec",
                    "2. Sertraline 50 mg by mouth daily. Start date: April 22, 2024. Prescriber: Dr. Mei Laurent.",
                ),
                (
                    "rec",
                    "3. Omeprazole 20 mg by mouth every morning. Start date: 12/01/2023. Prescriber: Dr. Mei Laurent.",
                ),
                ("gap", ""),
                ("p", "No aspirin on this list. Synthetic list."),
            ),
            _page(
                ("h1", "After-visit scrap"),
                ("rec", "Patient: Quinn Adler"),
                ("rec", "MRN: SYN-10044"),
                ("rec", "No ordering provider is printed on this sheet."),
                ("gap", ""),
                (
                    "rec",
                    "Citalopram 20 mg by mouth once daily. Discontinued 2024-04-22. Do not restart.",
                ),
                ("rec", "Melatonin 3 mg by mouth at bedtime."),
                ("gap", ""),
                (
                    "p",
                    "The melatonin line is a patient-reported product with a dose and a time of day, "
                    "and without a start date or a prescriber. It is left incomplete on purpose.",
                ),
                ("p", "Coffee stain. Synthetic scrap."),
            ),
        ],
    },
    {
        "case_id": "case-singh-scan",
        "file": "case-singh-scan.pdf",
        "title": "Heart-failure referral, scanned",
        "summary": "Image-only referral, medication list, and addendum. No text layer.",
        "seed": 10045,
        "scan": "all",
        "pages": [
            _page(
                ("h1", "Referral letter"),
                ("rec", "Patient: Noel Singh"),
                ("rec", "MRN: SYN-10045"),
                ("rec", "DOB: 1947-01-28 (fictional)"),
                ("rec", "Ordering provider: Dr. Andre Wallace"),
                ("rec", "Letter date: July 30, 2023"),
                ("gap", ""),
                (
                    "p",
                    "Please take over anticoagulation follow-up for this fictional patient. "
                    "The patient takes warfarin. The strength is written only on the medication list.",
                ),
                (
                    "p",
                    "Heart-failure symptoms are stable in this made-up chart. See the scanned list and the addendum.",
                ),
                ("p", "Do not infer a dose from this letter."),
            ),
            _page(
                ("h1", "Medication list"),
                ("rec", "Patient: Noel Singh"),
                ("rec", "MRN: SYN-10045"),
                ("rec", "Ordering provider: Dr. Andre Wallace"),
                ("rec", "List reconciled: July 30, 2023"),
                ("gap", ""),
                (
                    "rec",
                    "1. Warfarin 5 mg by mouth once daily. Start date: October 19, 2022. Prescriber: Dr. Andre Wallace.",
                ),
                (
                    "rec",
                    "2. Metoprolol succinate 50 mg by mouth once daily. Start date: 2022-10-19. Prescriber: Dr. Andre Wallace.",
                ),
                (
                    "rec",
                    "3. Furosemide 40 mg by mouth once daily. Start date: July 30, 2023. Prescriber: Dr. Andre Wallace.",
                ),
                (
                    "rec",
                    "4. Atorvastatin 40 mg by mouth QHS. Start date: 2022-10-19. Prescriber: Dr. Andre Wallace.",
                ),
                ("gap", ""),
                ("p", "Target INR in this fictional chart is 2 to 3. That range is not a medication."),
                ("p", "Synthetic scanned list."),
            ),
            _page(
                ("h1", "Addendum"),
                ("rec", "Patient: Noel Singh"),
                ("rec", "MRN: SYN-10045"),
                ("rec", "Ordering provider: Dr. Andre Wallace"),
                ("rec", "Addendum date: March 12, 2024"),
                ("gap", ""),
                (
                    "rec",
                    "Potassium chloride 20 mEq by mouth once daily. Start date: 2023-07-30. Prescriber: Dr. Andre Wallace.",
                ),
                (
                    "rec",
                    "Spironolactone 25 mg by mouth once daily. Start date: 2024-03-12. Prescriber: Dr. Andre Wallace.",
                ),
                (
                    "rec",
                    "STOP Digoxin 125 mcg once daily. Discontinued 2024-01-04. Do not restart.",
                ),
                ("gap", ""),
                ("p", "Synthetic addendum, scanned."),
            ),
        ],
    },
]


if __name__ == "__main__":
    main()
