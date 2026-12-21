"""Print made-up Synthea patients as PDFs that also name the patient and the payer.

Synthea's summaries (C-CDA) carry no insurance details. Its CSV export does:
which payer covered each patient and when, a member id, and every claim. Run
the generator with both exports on, then::

    python scripts/print_insured_patients.py <synthea output folder> <folder for PDFs>

Each PDF opens with labeled lines the review app reads: the patient, date of
birth, insurer, member ID and claim number. The insurer is the patient's
latest payer and the claim number comes from their latest claim. A patient
Synthea left uninsured gets no insurance lines. Everything is made up by
Synthea. The insurer names are its own list and say nothing about any real
plan.
"""

from __future__ import annotations

import csv
import sys
from pathlib import Path

from medextract.openbench import print_summary


def _short(prefix: str, uuid: str) -> str:
    return f"{prefix}-{uuid.replace('-', '')[-10:].upper()}"


def headers(folder: Path) -> dict[str, list[str]]:
    """The labeled lines for each patient id."""

    table = folder / "csv"
    with (table / "payers.csv").open(newline="", encoding="utf-8") as handle:
        payers = {row["Id"]: row["NAME"] for row in csv.DictReader(handle)}
    latest: dict[str, dict[str, str]] = {}
    with (table / "payer_transitions.csv").open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            kept = latest.get(row["PATIENT"])
            if kept is None or row["START_DATE"] > kept["START_DATE"]:
                latest[row["PATIENT"]] = row
    claims: dict[str, tuple[str, str]] = {}
    with (table / "claims.csv").open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            kept = claims.get(row["PATIENTID"])
            if kept is None or row["SERVICEDATE"] > kept[0]:
                claims[row["PATIENTID"]] = (row["SERVICEDATE"], row["Id"])
    lines: dict[str, list[str]] = {}
    with (table / "patients.csv").open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            found = [
                f"Patient: {row['FIRST']} {row['LAST']}",
                f"Date of birth: {row['BIRTHDATE']}",
            ]
            cover = latest.get(row["Id"])
            insurer = payers.get(cover["PAYER"]) if cover else None
            if insurer and insurer != "NO_INSURANCE":
                found.append(f"Insurer: {insurer}")
                found.append(f"Member ID: {_short('SYN', cover['MEMBERID'])}")
                if row["Id"] in claims:
                    found.append(f"Claim number: {_short('CLM', claims[row['Id']][1])}")
            lines[row["Id"]] = found
    return lines


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    source, target = Path(argv[0]), Path(argv[1])
    target.mkdir(parents=True, exist_ok=True)
    lines = headers(source)
    printed = insured = 0
    for summary in sorted((source / "ccda").glob("*.xml")):
        patient = summary.stem.split("_")[-1]
        header = lines.get(patient)
        if header is None:
            continue
        print_summary(summary, target / f"{summary.stem}.pdf", header)
        printed += 1
        insured += any(line.startswith("Insurer:") for line in header)
    print(f"{printed} printed, {insured} with an insurer")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
