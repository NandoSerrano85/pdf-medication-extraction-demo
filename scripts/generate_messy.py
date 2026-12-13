#!/usr/bin/env python3
"""Write the "messy layout" packets: layouts the offline parser was not built on.

The five core packets all write an order as one sentence with labeled fields.
Real packets do not. These three use a table, pharmacy shorthand with brand
names, and a discharge summary with action prefixes. They are scored as their
own set, so the core numbers stay comparable and the gap is visible.

Every page is stamped SYNTHETIC. Run from the repo root:

    python scripts/generate_messy.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from reportlab.lib.colors import Color
from reportlab.pdfgen import canvas

sys.path.insert(0, str(Path(__file__).resolve().parent))

import generate_samples as base  # noqa: E402

COLUMNS = (48, 178, 240, 352, 430)


def main() -> None:
    for case in CASES:
        dest = base.SAMPLES / case["file"]
        _write(case, dest)
        base._assert_text_layers(dest, case)
    manifest_path = base.SAMPLES / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    ours = {case["case_id"] for case in CASES}
    kept = [case for case in manifest["cases"] if case["case_id"] not in ours]
    kept.extend(
        {
            "case_id": case["case_id"],
            "file": case["file"],
            "title": case["title"],
            "summary": case["summary"],
            "synthetic": True,
            "set": case.get("set", "messy"),
        }
        for case in CASES
    )
    manifest["cases"] = kept
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {len(CASES)} messy-layout and held-out PDFs in {base.SAMPLES}")


def _write(case: dict, dest: Path) -> None:
    pdf = canvas.Canvas(str(dest), pagesize=(base.PAGE_W, base.PAGE_H))
    pdf.setTitle("SYNTHETIC fictional case")
    pdf.setAuthor("synthetic-demo")
    pdf.setSubject(base.DISCLAIMER)
    total = len(case["pages"])
    for number, page in enumerate(case["pages"], start=1):
        plain = [block for block in page["blocks"] if block[0] != "row"]
        rows = [block for block in page["blocks"] if block[0] == "row"]
        # Draw the shared frame and the ordinary blocks, then the table rows
        # under them at fixed columns.
        base._draw_page(pdf, {"blocks": plain}, number, total)
        y = page.get("table_y", 560)
        for index, (_kind, cells) in enumerate(rows):
            pdf.setFillColor(Color(0.1, 0.1, 0.1))
            pdf.setFont("Times-Bold" if index == 0 else "Times-Roman", 10)
            for x, cell in zip(COLUMNS, cells, strict=True):
                pdf.drawString(x, y, cell)
            if index == 0:
                pdf.line(48, y - 4, 564, y - 4)
            y -= 18
        pdf.showPage()
    pdf.save()


_page = base._page


def _table(*blocks, table_y: int) -> dict:
    return {"blocks": list(blocks), "table_y": table_y}


CASES = [
    {
        "case_id": "messy-ruiz-table",
        "file": "messy-ruiz-table.pdf",
        "title": "Neuropathy request, table layout",
        "summary": "Messy layout: the medication list is a five-column table, and a new order uses the verb 'added'.",
        "scan": None,
        "pages": [
            _page(
                ("h1", "Prior authorization request"),
                ("rec", "Member: Dana Ruiz"),
                ("rec", "Claim number: SYN-20071"),
                ("rec", "Date of birth: 1971-08-30 (fictional)"),
                ("rec", "Requesting provider: Dr. Priya Shah"),
                ("rec", "Date of request: March 18, 2026"),
                ("rec", "Diagnosis: Painful diabetic neuropathy (synthetic)"),
                ("gap", ""),
                (
                    "p",
                    "Request for continued nerve-pain therapy. Current medications are in the table on the next page. "
                    "This page gives no doses.",
                ),
            ),
            _table(
                ("h1", "Current medications"),
                ("rec", "Member: Dana Ruiz"),
                ("rec", "Claim number: SYN-20071"),
                ("row", ("Medication", "Strength", "Directions", "Started", "Prescriber")),
                ("row", ("Losartan", "50 mg", "once daily", "02/10/2023", "Dr. Priya Shah")),
                ("row", ("Metoprolol succinate", "25 mg", "once daily", "06/01/2024", "Dr. Priya Shah")),
                ("row", ("Rosuvastatin", "10 mg", "at bedtime", "02/10/2023", "Dr. Priya Shah")),
                ("row", ("Gabapentin", "300 mg", "three times daily", "11/20/2025", "Dr. Omar Reyes")),
                table_y=640,
            ),
            _page(
                ("h1", "Visit note"),
                ("rec", "Member: Dana Ruiz"),
                ("rec", "Date of service: March 18, 2026"),
                ("gap", ""),
                (
                    "p",
                    "A trial of duloxetine 30 mg daily was discontinued 2025-10-01 for nausea.",
                ),
                (
                    "p",
                    "Blood pressure remains above goal. Added valsartan 80 mg by mouth once daily on March 18, 2026. "
                    "Prescriber: Dr. Priya Shah.",
                ),
                ("p", "Synthetic note. The table is the reconciled list."),
            ),
        ],
    },
    {
        "case_id": "messy-park-sig",
        "file": "messy-park-sig.pdf",
        "title": "Pharmacy printout, shorthand",
        "summary": "Messy layout: brand names with the generic in brackets, pharmacy shorthand, and dashes between fields.",
        "scan": None,
        "pages": [
            _page(
                ("h1", "Treatment request"),
                ("rec", "Patient name: Min Park"),
                ("rec", "Member ID: SYN-20072"),
                ("rec", "Referring provider: Dr. Jae Kim"),
                ("rec", "Referral date: January 5, 2026"),
                ("gap", ""),
                ("p", "Knee osteoarthritis with poor pain control. See the pharmacy printout for the fill history."),
            ),
            _page(
                ("h1", "Pharmacy fill history"),
                ("rec", "SYNTHETIC PRINTOUT — NOT A REAL PHARMACY RECORD"),
                ("gap", ""),
                ("rec", "Lipitor (atorvastatin) 40mg tab — 1 tab PO QHS — start 01/08/2024 — Dr. Luis Ortega"),
                ("rec", "Zoloft (sertraline) 100mg tab — 1 tab PO qAM — start 02/03/2025 — Dr. Jae Kim"),
                ("rec", "ibuprofen 800mg tab — 1 tab PO every 4 hours PRN pain — start 01/05/2026 — Dr. Jae Kim"),
                ("rec", "Coumadin (warfarin) 2.5mg tab — 1 tab PO daily — start 09/14/2022 — Dr. Luis Ortega"),
                ("gap", ""),
                ("rec", "Celebrex (celecoxib) 200mg — NOT FILLED, prior authorization pending"),
                ("p", "End of printout. Synthetic."),
            ),
        ],
    },
    {
        "case_id": "messy-ito-discharge",
        "file": "messy-ito-discharge.pdf",
        "title": "Discharge summary, action prefixes",
        "summary": "Messy layout: each order starts with CONTINUE, NEW, CHANGED or STOPPED, with dates in running text.",
        "scan": None,
        "pages": [
            _page(
                ("h1", "Post-discharge treatment request"),
                ("rec", "Patient: Kenji Ito"),
                ("rec", "MRN: SYN-20073"),
                ("rec", "Requesting provider: Dr. Mira Ito-Santos"),
                ("rec", "Request date: April 11, 2026"),
                ("gap", ""),
                ("p", "Home health request after an admission for atrial fibrillation and fluid overload."),
            ),
            _page(
                ("h1", "Discharge summary"),
                ("rec", "Patient: Kenji Ito"),
                ("rec", "Discharged: April 11, 2026"),
                ("gap", ""),
                ("h2", "Discharge medications"),
                ("rec", "CONTINUE: lisinopril 20 mg PO daily, home medication since 05/02/2023, Dr. Anil Shah"),
                ("rec", "NEW: apixaban 5 mg PO BID, first dose 04/11/2026, Dr. Mira Santos"),
                ("rec", "CHANGED: furosemide 80 mg PO daily (was 40 mg), effective 04/11/2026, Dr. Mira Santos"),
                ("rec", "STOPPED: aspirin 81 mg daily, replaced by apixaban"),
                ("gap", ""),
                ("p", "Pt may take Tylenol 650 mg q6h prn pain."),
                ("p", "Synthetic discharge summary."),
            ),
        ],
    },
    # Written after the parser changes that fixed the three packets above, and
    # never used to tune the parser. Its score is the honest one.
    {
        "case_id": "holdout-okafor-mixed",
        "file": "holdout-okafor-mixed.pdf",
        "title": "Held-out packet, mixed phrasing",
        "summary": "Held out: written after the parser was changed and never used to tune it.",
        "set": "holdout",
        "scan": None,
        "pages": [
            _page(
                ("h1", "Treatment request"),
                ("rec", "Patient: Ada Okafor"),
                ("rec", "MRN: SYN-20074"),
                ("rec", "Requesting provider: Dr. Priya Shah"),
                ("rec", "Request date: August 9, 2025"),
                ("gap", ""),
                ("p", "Diabetes and blood pressure follow-up. Orders are on the next page."),
            ),
            _page(
                ("h1", "Active medication orders"),
                ("rec", "Patient: Ada Okafor"),
                ("gap", ""),
                ("rec", "amLODIPine 10 MG oral tablet, QD, rx 3/4/25 by Omar Reyes MD"),
                ("rec", "Take 1 tablet (25 mg) of carvedilol twice daily. Ordered 2025-06-17 by Dr. Omar Reyes."),
                ("rec", "Metformin ER, 1000 mg, once a day with dinner, since 01/15/2024, Dr. Priya Shah"),
                ("rec", "Insulin lispro 6 units subcutaneous three times daily before meals. Start date:"),
                ("rec", "August 9, 2025. Prescriber: Dr. Priya Shah."),
                ("rec", "Vitamin D3 2000 IU daily (OTC, patient-reported)"),
                ("rec", "D/C'd: glipizide 5 mg daily on 2025-06-17"),
                ("gap", ""),
                ("p", "Synthetic order list."),
            ),
        ],
    },
]


if __name__ == "__main__":
    main()
