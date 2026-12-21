#!/usr/bin/env python3
"""Write the "medication history" packet: one injury followed across six months.

The other packets describe one day. This one has four visit notes and a
reconciled list, with doses that go up and down, a drug stopped without a
dose beside it, two providers who disagree, and two pages that give different
start dates. The pain clinic took over the opioid, so the last list names
that provider. It is what the medication history is checked against.

Every page is stamped SYNTHETIC. Run from the repo root:

    python scripts/generate_history.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import generate_samples as base  # noqa: E402

_page = base._page

CASES = [
    {
        "case_id": "history-moreno-back",
        "file": "history-moreno-back.pdf",
        "title": "Back injury, six months of visits",
        "summary": "Medication history: four visit notes and a list, with doses raised, lowered and stopped by two providers.",
        "set": "history",
        "scan": None,
        "pages": [
            _page(
                ("h1", "Treatment request"),
                ("rec", "Patient: Dana Moreno"),
                ("rec", "Claim number: SYN-30011"),
                ("rec", "Insurer: Cascade Workers Fund (fictional)"),
                ("rec", "Date of birth: 1982-02-17 (fictional)"),
                ("rec", "Requesting provider: Dr. Priya Nair"),
                ("rec", "Request date: September 15, 2025"),
                ("rec", "Diagnosis: Lumbar strain after a lifting injury at work (synthetic)"),
                ("gap", ""),
                (
                    "p",
                    "Request to continue pain medication for a low-back injury on March 3, 2025. "
                    "The doses have changed several times since the first visit. The visit notes that follow are in date order. "
                    "This page gives no doses.",
                ),
            ),
            _page(
                ("h1", "Visit note"),
                ("rec", "Patient: Dana Moreno"),
                ("rec", "Date of service: March 10, 2025"),
                ("rec", "Ordering provider: Dr. Priya Nair"),
                ("gap", ""),
                ("p", "First visit after the injury. Pain 7 of 10 with muscle spasm."),
                ("rec", "Started oxycodone 5 mg by mouth every 6 hours as needed on March 10, 2025. Prescriber: Dr. Priya Nair."),
                ("rec", "Started cyclobenzaprine 10 mg by mouth at bedtime on March 10, 2025. Prescriber: Dr. Priya Nair."),
                ("rec", "Started ibuprofen 600 mg by mouth three times daily on March 10, 2025. Prescriber: Dr. Priya Nair."),
                ("gap", ""),
                ("p", "Return in six weeks. Synthetic note."),
            ),
            _page(
                ("h1", "Follow-up visit"),
                ("rec", "Patient: Dana Moreno"),
                ("rec", "Date of service: April 21, 2025"),
                ("rec", "Ordering provider: Dr. Priya Nair"),
                ("gap", ""),
                ("p", "Pain is not controlled and now runs down the left leg."),
                ("rec", "Increased oxycodone to 10 mg by mouth every 6 hours as needed."),
                ("rec", "Started gabapentin 300 mg by mouth three times daily on April 21, 2025. Prescriber: Dr. Priya Nair."),
                ("rec", "Stopped ibuprofen because of stomach upset."),
                ("rec", "Continue cyclobenzaprine 10 mg by mouth at bedtime."),
                ("gap", ""),
                ("p", "Referred to the pain clinic. Synthetic note."),
            ),
            _page(
                ("h1", "Pain clinic consult"),
                ("rec", "Patient: Dana Moreno"),
                ("rec", "Date of service: June 9, 2025"),
                ("rec", "Provider: Dr. Marcus Webb"),
                ("gap", ""),
                ("p", "Leg pain is better on the nerve medication. The plan is to bring the opioid down."),
                ("rec", "Gabapentin increased to 600 mg three times daily."),
                ("rec", "Decreased oxycodone to 5 mg by mouth every 8 hours as needed."),
                ("rec", "Cyclobenzaprine was discontinued today."),
                ("rec", "Started lorazepam 0.5 mg by mouth at bedtime on June 9, 2025 for spasm and sleep."),
                ("gap", ""),
                ("p", "Synthetic consult note."),
            ),
            _page(
                ("h1", "Follow-up visit"),
                ("rec", "Patient: Dana Moreno"),
                ("rec", "Date of service: June 23, 2025"),
                ("rec", "Ordering provider: Dr. Priya Nair"),
                ("gap", ""),
                ("h2", "Medications at this visit"),
                ("rec", "Gabapentin 300 mg by mouth three times daily."),
                ("rec", "Oxycodone 5 mg by mouth every 8 hours as needed."),
                ("rec", "Lorazepam 0.5 mg by mouth at bedtime."),
                ("gap", ""),
                ("p", "No medication changes were made at this visit. Synthetic note."),
            ),
            _page(
                ("h1", "Medication list"),
                ("rec", "Patient: Dana Moreno"),
                ("rec", "Claim number: SYN-30011"),
                ("rec", "Ordering provider: Dr. Priya Nair"),
                ("rec", "List reconciled: September 15, 2025"),
                ("gap", ""),
                ("rec", "1. Oxycodone 5 mg by mouth every 12 hours as needed. Start date: March 10, 2025. Prescriber: Dr. Marcus Webb."),
                ("rec", "2. Gabapentin 600 mg by mouth three times daily. Start date: April 21, 2025. Prescriber: Dr. Marcus Webb."),
                ("rec", "3. Lorazepam 0.5 mg by mouth at bedtime. Start date: June 19, 2025. Prescriber: Dr. Marcus Webb."),
                ("gap", ""),
                ("p", "The muscle relaxant and the anti-inflammatory are no longer taken. Synthetic list."),
            ),
        ],
    },
]


def main() -> None:
    for case in CASES:
        dest = base.SAMPLES / case["file"]
        base._write_text_pdf(dest, case["pages"])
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
            "set": case["set"],
        }
        for case in CASES
    )
    manifest["cases"] = kept
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {len(CASES)} medication-history PDF in {base.SAMPLES}")


if __name__ == "__main__":
    main()
