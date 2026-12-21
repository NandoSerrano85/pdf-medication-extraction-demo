#!/usr/bin/env python3
"""Write the "packet check" packet: one clinic note that arrives four times.

A claim file is rarely one clean copy of each page. This packet has the same
clinic note as the original, as two faxes with different headers and stamps,
and as a scan. It also has an amended copy of that note with one dose
changed, a page that belongs to a different patient, and a request that
points to a record that was never sent.

Every page is stamped SYNTHETIC. Run from the repo root:

    python scripts/generate_duplicates.py
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import generate_samples as base  # noqa: E402
from medextract.scan import replace_pages_with_scans  # noqa: E402

_page = base._page

NOTE = (
    ("h1", "Clinic note"),
    ("rec", "Patient: Lena Chen"),
    ("rec", "Claim number: SYN-40021"),
    ("rec", "Date of service: March 9, 2026"),
    ("rec", "Ordering provider: Dr. Omar Haddad"),
    ("gap", ""),
    ("p", "Right knee pain after a fall at work. Swelling is down. Sleep is poor because of spasm."),
    ("rec", "Tramadol 50 mg by mouth every 6 hours as needed. Start date: March 9, 2026. Prescriber: Dr. Omar Haddad."),
    ("rec", "Meloxicam 15 mg by mouth once daily. Start date: February 2, 2026. Prescriber: Dr. Omar Haddad."),
    ("rec", "Cyclobenzaprine 5 mg by mouth at bedtime. Start date: March 9, 2026. Prescriber: Dr. Omar Haddad."),
    ("gap", ""),
    ("p", "Physical therapy twice a week. Return in three weeks."),
)

AMENDED = tuple(
    ("rec", block[1].replace("Tramadol 50 mg", "Tramadol 100 mg")) if "Tramadol" in block[1] else block
    for block in NOTE
)

CASES = [
    {
        "case_id": "dupes-chen-knee",
        "file": "dupes-chen-knee.pdf",
        "title": "Knee injury, the same note four times",
        "summary": "Packet check: one note sent four times, an amended copy, a page for another patient, and a record that was never sent.",
        "set": "packet",
        "seed": 40021,
        # 0-based pages rendered as scans with no text layer.
        "scan_pages": {4},
        "pages": [
            _page(
                ("h1", "Treatment request"),
                ("rec", "Patient: Lena Chen"),
                ("rec", "Claim number: SYN-40021"),
                ("rec", "Insurer: Cascade Workers Fund (fictional)"),
                ("rec", "Date of birth: 1975-11-08 (fictional)"),
                ("rec", "Requesting provider: Dr. Omar Haddad"),
                ("rec", "Request date: March 16, 2026"),
                ("rec", "Diagnosis: Right knee sprain after a fall at work (synthetic)"),
                ("gap", ""),
                (
                    "p",
                    "Request to continue pain medication and physical therapy. The clinic note follows. "
                    "The medication administration record from the rehabilitation stay is attached.",
                ),
            ),
            _page(*NOTE),
            _page(("rec", "FAX 03/12/2026 09:14 FROM 555-0100 DEMO CLINIC PAGE 02/04"), *NOTE),
            _page(
                ("rec", "FAX 03/13/2026 16:02 FROM 555-0100 DEMO CLINIC PAGE 01/01"),
                ("rec", "RECEIVED MAR 13 2026 CLAIMS INTAKE"),
                *NOTE,
            ),
            _page(*NOTE),
            _page(*AMENDED, ("rec", "Amended March 16, 2026: tramadol dose corrected.")),
            _page(
                ("h1", "Clinic note"),
                ("rec", "Patient: Leon Chenoweth"),
                ("rec", "Claim number: SYN-49999"),
                ("rec", "Date of service: March 10, 2026"),
                ("rec", "Ordering provider: Dr. Ana Ruiz"),
                ("gap", ""),
                ("p", "Follow-up for a clotting problem. This page was filed in the wrong packet on purpose."),
                ("rec", "Warfarin 5 mg by mouth once daily. Start date: January 12, 2026. Prescriber: Dr. Ana Ruiz."),
            ),
        ],
    },
]


def main() -> None:
    for case in CASES:
        dest = base.SAMPLES / case["file"]
        with tempfile.TemporaryDirectory() as tmp:
            text_pdf = Path(tmp) / "text.pdf"
            base._write_text_pdf(text_pdf, case["pages"])
            replace_pages_with_scans(
                text_pdf, dest, case["scan_pages"], seed=case["seed"], skews=[0.9, -0.7]
            )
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
            "set": case["set"],
        }
        for case in CASES
    )
    manifest["cases"] = kept
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {len(CASES)} packet-check PDF in {base.SAMPLES}")


if __name__ == "__main__":
    main()
