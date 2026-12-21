"""One more open set for the scorecard, one we did not write.

* **Patient summaries.** 555 made-up patients from Synthea, each a C-CDA
  summary of the kind an electronic record exports. The medication list is
  structured, so drug, strength and start date have a known right answer.
  Nobody in the set is real, so it can also be shown in the hosted demo.

It is fetched into ``data/benchmarks/``, which git ignores. Only the scores
are kept.
"""

from __future__ import annotations

import io
import re
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from medextract.normalize import normalize_date, normalize_dose
from medextract.pdftext import read_pdf
from medextract.rules import extract_rules

SUMMARIES = {
    "name": "Synthea patient summaries",
    "source": "https://github.com/synthetichealth/synthea-sample-data",
    "paper": "https://doi.org/10.1093/jamia/ocx079",
    "license": "made-up patients from Synthea (Apache 2.0)",
    "what": (
        "555 made-up patients, each a C-CDA summary of the kind an electronic record "
        "exports, with a structured medication list."
    ),
    "commit": "88f0535658d12b64c49ae52c9831b1104c0f48bd",
    "file": "downloads/synthea_sample_data_ccda_nov2021.zip",
}
DEV_SHARE = 0.2
_NS = {"h": "urn:hl7-org:v3"}
_TAG = "{urn:hl7-org:v3}"
# The sections a reviewer would print. Results and vital signs run to dozens
# of pages for one patient and hold no medication.
_PRINTED = ("Allergies", "Medications", "Problems", "Immunizations", "Plan of Care")


def _folder(folder: Path | None) -> Path:
    from medextract.scorecard import benchmarks_dir

    return folder or benchmarks_dir()


# ---------------------------------------------------------------- fetching


def fetch_more(folder: Path | None = None) -> None:
    """Download the patient summaries at a pinned version. Needs github.com."""

    root = _folder(folder)
    target = root / "summaries"
    if not any(target.glob("*.xml")):
        target.mkdir(parents=True, exist_ok=True)
        url = (
            "https://raw.githubusercontent.com/synthetichealth/synthea-sample-data/"
            f"{SUMMARIES['commit']}/{SUMMARIES['file']}"
        )
        with urllib.request.urlopen(url, timeout=120) as response:  # noqa: S310
            archive = zipfile.ZipFile(io.BytesIO(response.read()))
        for member in archive.namelist():
            # Written under the file's own name only, wherever the archive says it goes.
            name = Path(member).name
            if name.endswith(".xml"):
                (target / name).write_bytes(archive.read(member))



def _plain(name: Any) -> str:
    if isinstance(name, dict):
        name = name.get("raw")
    return re.sub(r"^(your|the|his|her|my)\s+", "", str(name or "").strip().lower())


def _within(name: str, text: str) -> bool:
    return bool(name) and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text) is not None


# -------------------------------------------------------- patient summaries

_STRENGTH = re.compile(r"(\d+(?:\.\d+)?)\s*(MG|MCG|UNT|ML|MEQ)\b", re.IGNORECASE)


def summary_medications(path: Path) -> dict[str, set[str]]:
    """Each medication in a summary's structured list, with every start date."""

    listed: dict[str, set[str]] = {}
    for section in ET.parse(path).getroot().iter(f"{_TAG}section"):  # noqa: S314
        if section.findtext("h:title", "", _NS) != "Medications":
            continue
        for entry in section.iter(f"{_TAG}substanceAdministration"):
            name = entry.findtext(".//h:manufacturedMaterial/h:name", "", _NS).strip()
            low = entry.find("h:effectiveTime/h:low", _NS)
            stamp = (low.get("value") if low is not None else "") or ""
            if name:
                day = f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]}" if len(stamp) >= 8 else ""
                listed.setdefault(name, set()).add(day)
    return listed


def print_summary(path: Path, pdf: Path, header: list[str] | None = None) -> None:
    """Print a summary as a PDF: its own section titles and tables, unchanged.

    ``header`` adds labeled lines under the title ("Patient: ...", "Insurer:
    ..."), for a set that should also carry who the patient and the payer are.
    """

    from xml.sax.saxutils import escape

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    styles = getSampleStyleSheet()
    root = ET.parse(path).getroot()  # noqa: S314
    title = root.findtext("h:title", "", _NS)
    flow: list[Any] = [Paragraph(escape(title), styles["Title"])]
    for line in header or []:
        flow.append(Paragraph(escape(line), styles["BodyText"]))
    if header:
        flow.append(Spacer(1, 10))
    for section in root.iter(f"{_TAG}section"):
        heading = section.findtext("h:title", "", _NS)
        text = section.find("h:text", _NS)
        if heading not in _PRINTED or text is None:
            continue
        flow.append(Paragraph(escape(heading), styles["Heading2"]))
        table = [
            [Paragraph(escape("".join(cell.itertext()).strip()), styles["BodyText"])
             for cell in row]
            for row in text.iter(f"{_TAG}tr")
        ]
        if table:
            width = 540 / max(len(row) for row in table)
            grid = Table(table, colWidths=[width] * max(len(row) for row in table), repeatRows=1)
            grid.setStyle(
                TableStyle(
                    [("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                     ("VALIGN", (0, 0), (-1, -1), "TOP")]
                )
            )
            flow.append(grid)
        else:
            flow.append(
                Paragraph(escape(" ".join("".join(text.itertext()).split())), styles["BodyText"])
            )
        flow.append(Spacer(1, 10))
    SimpleDocTemplate(str(pdf), pagesize=letter, title=title).build(flow)


def load_summaries(folder: Path | None = None) -> list[Path] | None:
    files = sorted((_folder(folder) / "summaries").glob("*.xml"))
    return files or None


def score_summaries(files: list[Path], printed: Path) -> dict[str, Any]:
    """Each summary printed as a PDF and read like any other document.

    A medication counts once per patient however often it was refilled. Its
    dose counts when the product's row carries a strength the list gives for
    it, its start date when the row's date is one the list gives.
    """

    from medextract.scorecard import names_found

    printed.mkdir(parents=True, exist_ok=True)
    count = Counter()
    missed: Counter[str] = Counter()
    for path in files:
        listed = summary_medications(path)
        if not listed:
            count["patients_without_medications"] += 1
            continue
        pdf = printed / f"{path.stem}.pdf"
        if not pdf.is_file():
            print_summary(path, pdf)
        pages = read_pdf(pdf)
        flat = {page.number: " ".join(page.text.lower().split()) for page in pages}
        names = {_plain(name) for page in pages for name in names_found(page.text)}
        rows = extract_rules(pages)
        count["patients"] += 1
        count["pages"] += len(pages)
        for medication, starts in listed.items():
            wording = medication.lower()
            mine = [row for row in rows if _within(_plain(row["medication_name"]), wording)]
            hit = any(_within(name, wording) for name in names)
            count["medications"] += 1
            count["name_found"] += hit
            count["row_reported"] += bool(mine)
            if not hit:
                missed[medication] += 1
            strengths = {
                normalize_dose(f"{amount} {unit}")
                for amount, unit in _STRENGTH.findall(medication)
            }
            if strengths:
                right = any(normalize_dose(row.get("dose")) in strengths for row in mine)
                count["dose_labeled"] += 1
                count["dose_right"] += right
                count["dose_wrong"] += bool(mine) and not right
            dates = {normalize_date(row.get("start_date")) for row in mine} - {None}
            count["start_right"] += bool(dates & starts)
            count["start_wrong"] += bool(dates) and not dates & starts
            count["page_right"] += any(
                wording in flat.get(row["source_page"], "") for row in mine
            )
        count["rows_not_in_the_list"] += sum(
            1
            for row in rows
            if not any(_within(_plain(row["medication_name"]), name.lower()) for name in listed)
        )
    return {
        "patients": count["patients"],
        "pages": count["pages"],
        "medications": count["medications"],
        "name_found": count["name_found"],
        "name_found_rate": _rate(count["name_found"], count["medications"]),
        "row_reported": count["row_reported"],
        "row_reported_rate": _rate(count["row_reported"], count["medications"]),
        "dose": {
            "labeled": count["dose_labeled"],
            "right": count["dose_right"],
            "wrong": count["dose_wrong"],
            "rate": _rate(count["dose_right"], count["dose_labeled"]),
        },
        "start_date": {
            "right": count["start_right"],
            "wrong": count["start_wrong"],
            "rate": _rate(count["start_right"], count["medications"]),
        },
        "page_right": count["page_right"],
        "page_right_rate": _rate(count["page_right"], count["row_reported"]),
        "rows_not_in_the_list": count["rows_not_in_the_list"],
        "most_missed": [[name, number] for name, number in missed.most_common(10)],
    }


# ------------------------------------------------------------------ card


def _rate(part: int, whole: int) -> float | None:
    return round(part / whole, 3) if whole else None


def _held(score: dict[str, Any]) -> dict[str, Any]:
    # Mistakes are only listed for the part that is open for study.
    return {key: value for key, value in score.items() if key != "most_missed"}


def score_more(folder: Path | None = None) -> dict[str, Any]:
    """Scores for whichever sets are on this machine."""

    today = datetime.now(UTC).date().isoformat()
    scored: dict[str, Any] = {}
    files = load_summaries(folder)
    if files is not None:
        cut = int(len(files) * DEV_SHARE)
        printed = _folder(folder) / "summaries-printed"
        scored["summaries"] = {
            **{key: SUMMARIES[key] for key in ("name", "source", "paper", "license", "what")},
            "scored_at": today,
            "carried_forward": False,
            "study_part": score_summaries(files[:cut], printed),
            "held_back_part": _held(score_summaries(files[cut:], printed)),
        }
    return scored


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.1f}%"


def _when(item: dict[str, Any]) -> str:
    return f"Scored on {item['scored_at']}" + (
        " and carried forward, because the set is not on this machine."
        if item["carried_forward"]
        else "."
    )


def render_more(more: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    for key, table in (
        ("summaries", _summary_rows),
    ):
        item = more.get(key)
        if not item:
            continue
        study, held = item["study_part"], item["held_back_part"]
        lines += [
            f"**{item['name']}** ({item['license']}): {item['what']} "
            f"[Source]({item['source']}), [paper]({item['paper']}).",
            "",
            _when(item) + " " + _CAVEAT[key],
            "",
            "| Measure | Part open for study | Part held back |",
            "| --- | --- | --- |",
            *(f"| {label} | {pick(study)} | {pick(held)} |" for label, pick in table()),
            "",
        ]
        if "most_missed" in study:
            lines += [
                "Most missed in the part open for study: "
                + (
                    ", ".join(f"{name} ({count})" for name, count in study["most_missed"])
                    or "none"
                )
                + ".",
                "",
            ]
    return lines


_CAVEAT = {
    "summaries": (
        "The medication list is the patient's own structured list, printed as a table "
        "the way a record viewer would. The page layout is ours, the content is not."
    ),
}


def _summary_rows() -> list[tuple[str, Any]]:
    return [
        ("Patients with medications", lambda part: f"{part['patients']:,}"),
        ("Pages read", lambda part: f"{part['pages']:,}"),
        ("Medications listed", lambda part: f"{part['medications']:,}"),
        ("Drug names found", lambda part: _pct(part["name_found_rate"])),
        ("Reported as a medication row", lambda part: _pct(part["row_reported_rate"])),
        (
            "Dose right",
            lambda part: f"{_pct(part['dose']['rate'])} of {part['dose']['labeled']:,}",
        ),
        ("Dose wrong", lambda part: str(part["dose"]["wrong"])),
        ("Start date right", lambda part: _pct(part["start_date"]["rate"])),
        ("Page right, for rows reported", lambda part: _pct(part["page_right_rate"])),
        ("Rows reported that are not in the list", lambda part: str(part["rows_not_in_the_list"])),
    ]
