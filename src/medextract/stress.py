"""Stress tests: large public sets run through the reader to see where it breaks.

The scorecard asks "how right is it" on small labeled sets. This asks the
other question, on volume: across half a million real dose wordings, every
drug Medicare paid for, every prescription product the FDA lists, five
thousand typed reports and several hundred bad scans, what does the reader
fail to read, read differently, or choke on?

Nine sets. All are public and one needs a free sign-up:

* **FDA adverse event reports** (FAERS, one quarter). Each drug row has the
  dose as the reporter wrote it and the FDA's own structured amount, unit
  and frequency code beside it.
* **Medicare Part D spending by drug.** Every brand and generic Medicare
  paid for in a year, with its claim count: the drug list weighed by what is
  really prescribed.
* **FDA drug directory** (openFDA NDC). Every marketed prescription product
  with its strength.
* **MTSamples.** About five thousand typed sample reports over forty
  specialties. No answer key: it measures speed, crashes and odd rows.
* **ClinOCR-Bench.** 384 made-up clinical documents printed, crumpled,
  rotated and scanned, each with its true text.
* **Opioid prescription instructions.** 101,782 real, de-identified opioid
  prescriptions from one health system, each with its instructions as
  written and the doses a day its authors worked out.
* **Fresh Synthea patients.** Made-up patients from the Synthea generator,
  as C-CDA summaries, printed to PDF and read like any document. Not
  downloaded: run the generator and put its ``ccda`` files in
  ``data/benchmarks/stress/patients/``.

Everything is fetched into ``data/benchmarks/stress/``, which git ignores.
Only the scores are kept. Where a set can be split, a fifth is open for
studying mistakes and the rest is only ever scored.
"""

from __future__ import annotations

import csv
import io
import json
import re
import time
import urllib.request
import zipfile
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from medextract.normalize import normalize_dose, normalize_frequency, normalize_name
from medextract.paths import reports_dir, write_text_atomic
from medextract.pdftext import PageText
from medextract.rules import extract_rules

SOURCES = {
    "faers": {
        "name": "FDA adverse event reports (FAERS), July to September 2026",
        "source": "https://fis.fda.gov/extensions/FPD-QDE-FAERS/FPD-QDE-FAERS.html",
        "license": "US government public data",
        "url": "https://fis.fda.gov/content/Exports/faers_ascii_2026q3.zip",
        "file": "faers.zip",
    },
    "part_d": {
        "name": "Medicare Part D spending by drug, 2024",
        "source": "https://data.cms.gov/summary-statistics-on-use-and-payments/"
        "medicare-medicaid-spending-by-drug/medicare-part-d-spending-by-drug",
        "license": "US government public data",
        "url": "https://data.cms.gov/sites/default/files/2026-06/"
        "98218f98-166c-4723-8438-c344a4ef96a6/DSD_PTD_RY26_P04_V10_DY24_BGM.csv",
        "file": "part_d.csv",
    },
    "directory": {
        "name": "FDA drug directory (openFDA NDC)",
        "source": "https://open.fda.gov/apis/drug/ndc/download/",
        "license": "US government public data (CC0 where it applies)",
        "url": "https://download.open.fda.gov/drug/ndc/drug-ndc-0001-of-0001.json.zip",
        "file": "ndc.zip",
    },
    "reports": {
        "name": "MTSamples typed sample reports",
        "source": "https://huggingface.co/datasets/harishnair04/mtsamples",
        "license": "Apache 2.0 as posted; the samples come from mtsamples.com",
        "url": "https://huggingface.co/datasets/harishnair04/mtsamples/resolve/main/mtsamples.csv",
        "file": "mtsamples.csv",
    },
    "sigs": {
        "name": "Opioid prescription instructions (Goud and others, JAMIA Open 2019)",
        "source": "https://zenodo.org/records/5004798",
        "license": "CC0, de-identified real prescriptions",
        "url": "https://zenodo.org/api/records/5004798/files/"
        "MMED_Opioid_JAMIA_Open_Data.xlsx/content",
        "file": "opioid_sigs.xlsx",
    },
    "patients": {
        "name": "Fresh made-up patients from the Synthea generator",
        "source": "https://github.com/synthetichealth/synthea",
        "license": "Apache 2.0 generator, made-up patients",
        "url": "",
        "file": "patients",
    },
    "scans": {
        "name": "ClinOCR-Bench scanned clinical documents",
        "source": "https://github.com/ClinOCR-Bench/ClinOCR-Bench",
        "license": "MIT",
        "url": "https://huggingface.co/datasets/ClinOCR-Bench/ClinOCR-Bench/resolve/main/"
        "{subset}/{part}-00000-of-00001.parquet",
        "file": "scans",
    },
}
SCAN_SUBSETS = ("normal", "tables", "rotated", "poor", "mixed")
STUDY_ONE_IN = 5
NOTE = (
    "Stress tests of the offline reader on large public sets. They show where it "
    "breaks, not how accurate it is on a case file. The FDA and Medicare files were "
    "not made to test a reader, so a disagreement is a lead to look at, not always "
    "our mistake."
)


def stress_dir() -> Path:
    from medextract.scorecard import benchmarks_dir

    return benchmarks_dir() / "stress"


def fetch(folder: Path | None = None) -> list[str]:
    """Download every set not already here. Returns the ones that failed."""

    root = folder or stress_dir()
    root.mkdir(parents=True, exist_ok=True)
    wanted = [(SOURCES[key]["url"], root / SOURCES[key]["file"]) for key in SOURCES
              if key != "scans" and SOURCES[key]["url"]]
    wanted += [
        (SOURCES["scans"]["url"].format(subset=subset, part=part),
         root / "scans" / f"{subset}-{part}.parquet")
        for subset in SCAN_SUBSETS
        for part in ("train", "test")
    ]
    failed = []
    for url, target in wanted:
        if target.is_file():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            with urllib.request.urlopen(url, timeout=300) as response:  # noqa: S310
                target.write_bytes(response.read())
        except OSError as error:
            failed.append(f"{target.name}: {error}")
    return failed


def _rate(part: int | float, whole: int | float) -> float | None:
    return round(part / whole, 3) if whole else None


def _study(key: str | int) -> bool:
    """A fixed fifth of a set, chosen by its own ids, is open for study."""

    digits = re.sub(r"\D", "", str(key))
    return int(digits[-6:] or 0) % STUDY_ONE_IN == 0


def _known(text: str) -> bool:
    """Whether any drug name the product knows is in the text."""

    from medextract.history import _vocabulary

    return _vocabulary(()).search(text) is not None


# ------------------------------------------------ FDA adverse event reports

_FDA_UNITS = {"MG": "mg", "UG": "mcg", "GM": "g", "ML": "mL", "IU": "IU", "MEQ": "mEq"}
# What each FDA frequency code may be written as in our wording.
_FDA_FREQUENCY = {
    "QD": {"once daily"},
    "BID": {"twice daily", "every 12 hours"},
    "Q12H": {"twice daily", "every 12 hours"},
    "TID": {"three times daily", "every 8 hours"},
    "Q8H": {"three times daily", "every 8 hours"},
    "QID": {"four times daily", "every 6 hours"},
    "Q6H": {"four times daily", "every 6 hours"},
    "Q4H": {"every 4 hours"},
    "/WK": {"weekly", "every 7 days", "twice weekly"},
    "QW": {"weekly", "every 7 days"},
    "HS": {"at bedtime"},
    "PRN": {"as needed"},
}


def faers_rows(path: Path):
    """Each drug row of the quarter's DRUG file as a dict."""

    with zipfile.ZipFile(path) as archive:
        name = next(item for item in archive.namelist() if re.search(r"DRUG\d+Q\d\.txt$", item))
        with archive.open(name) as handle:
            lines = io.TextIOWrapper(handle, encoding="latin-1")
            header = next(lines).rstrip("\n").split("$")
            for line in lines:
                cells = line.rstrip("\n").split("$")
                if len(cells) == len(header):
                    yield dict(zip(header, cells, strict=True))


def score_faers(rows) -> dict[str, Any]:
    """Dose and frequency wordings against the FDA's structured fields.

    A dose is compared when the reporter's words hold a number and the FDA's
    unit is one we use. "Different" is often the FDA recording a daily total
    ("150 mg, bid" as 300 mg) and not a misreading, so the commonest ones are
    listed for the study part to be looked at.
    """

    parts = {True: _FaersTally(), False: _FaersTally()}
    for row in rows:
        parts[_study(row.get("caseid") or row["primaryid"])].add(row)
    return {"study_part": parts[True].result(lists=True), "held_back_part": parts[False].result()}


def _daily_total(read: str, gold: str) -> bool:
    """Whether the FDA's figure is our single dose taken two to six times a day."""

    ours, _, unit = read.partition(" ")
    theirs, _, their_unit = gold.partition(" ")
    try:
        times = float(theirs) / float(ours)
    except (ValueError, ZeroDivisionError):
        return False
    return unit == their_unit and times in (2.0, 3.0, 4.0, 6.0)


def _repeated(seen: Counter[str]) -> list[tuple[str, int]]:
    """The commonest wordings, leaving out any written only once."""

    return [(text[:90], number) for text, number in seen.most_common(12) if number > 1]


class _FaersTally:
    def __init__(self) -> None:
        self.count: Counter[str] = Counter()
        self.dose_different: Counter[str] = Counter()
        self.dose_unread: Counter[str] = Counter()
        self.frequency_different: Counter[str] = Counter()
        self.frequency_unread: Counter[str] = Counter()
        self.names: Counter[tuple[str, str]] = Counter()

    def add(self, row: dict[str, str]) -> None:
        self.count["rows"] += 1
        self.names[(row["drugname"], row["prod_ai"])] += 1
        said = row["dose_vbm"]
        if said and row["dose_amt"] and row["dose_unit"] in _FDA_UNITS and re.search(r"\d", said):
            try:
                amount = f"{float(row['dose_amt']):g}"
            except ValueError:
                amount = ""
            gold = normalize_dose(f"{amount} {_FDA_UNITS[row['dose_unit']]}") if amount else None
            if gold:
                read = normalize_dose(said)
                self.count["doses"] += 1
                # A two-drug strength ("250/50 mcg") agrees when its first part does.
                first = re.sub(r"/[\d.]+(?= )", "", read or "")
                if gold in (read, first, (read or "").replace(" units", " IU")):
                    self.count["dose_same"] += 1
                elif read is None:
                    self.count["dose_unread"] += 1
                    self.dose_unread[said] += 1
                elif _daily_total(read, gold):
                    self.count["dose_daily_total"] += 1
                else:
                    self.count["dose_different"] += 1
                    self.dose_different[f"{said} (FDA {gold}, read {read})"] += 1
        code = row["dose_freq"]
        if said and code in _FDA_FREQUENCY:
            read = normalize_frequency(said)
            base = (read or "").replace(" as needed", "").strip() or read
            self.count["frequencies"] += 1
            if read and (read in _FDA_FREQUENCY[code] or base in _FDA_FREQUENCY[code]):
                self.count["frequency_same"] += 1
            elif read is None:
                self.count["frequency_unread"] += 1
                self.frequency_unread[f"{said} (FDA {code})"] += 1
            elif code == "QD":
                # The FDA often codes "once a day" beside a daily total.
                self.count["frequency_fda_daily"] += 1
            else:
                self.count["frequency_different"] += 1
                self.frequency_different[f"{said} (FDA {code}, read {read})"] += 1

    def result(self, *, lists: bool = False) -> dict[str, Any]:
        count = self.count
        known = sum(
            number for (name, ingredient), number in self.names.items()
            if _known(name) or _known(ingredient)
        )
        out: dict[str, Any] = {
            "drug_rows": count["rows"],
            "drug_names_known": _rate(known, count["rows"]),
            "doses": count["doses"],
            "dose_same": _rate(count["dose_same"], count["doses"]),
            "dose_daily_total": _rate(count["dose_daily_total"], count["doses"]),
            "dose_different": _rate(count["dose_different"], count["doses"]),
            "dose_unread": _rate(count["dose_unread"], count["doses"]),
            "frequencies": count["frequencies"],
            "frequency_same": _rate(count["frequency_same"], count["frequencies"]),
            "frequency_fda_daily": _rate(count["frequency_fda_daily"], count["frequencies"]),
            "frequency_different": _rate(count["frequency_different"], count["frequencies"]),
            "frequency_unread": _rate(count["frequency_unread"], count["frequencies"]),
        }
        if lists:
            out["commonest"] = {
                "dose_different": _repeated(self.dose_different),
                "dose_unread": _repeated(self.dose_unread),
                "frequency_different": _repeated(self.frequency_different),
                "frequency_unread": _repeated(self.frequency_unread),
                "names_not_known": [
                    [f"{name} ({ingredient})" if ingredient and ingredient != name else name, n]
                    for (name, ingredient), n in self.names.most_common(600)
                    if not (_known(name) or _known(ingredient))
                ][:25],
            }
        return out


# ------------------------------------------------------- Medicare Part D


def part_d_rows(path: Path) -> list[dict[str, Any]]:
    with path.open(encoding="latin-1", newline="") as handle:
        rows = []
        for row in csv.DictReader(handle):
            if row.get("Mftr_Name") != "Overall":
                continue
            claims = row.get("Tot_Clms_2024") or ""
            try:
                number = int(float(claims))
            except ValueError:
                continue
            rows.append({"brand": row["Brnd_Name"], "generic": row["Gnrc_Name"], "claims": number})
    return rows


def score_part_d(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """How much of what Medicare paid for the drug list knows, by drug and by claim."""

    known = [row for row in rows if _known(row["brand"]) or _known(row["generic"])]
    missed = sorted(
        (row for row in rows if row not in known), key=lambda row: row["claims"], reverse=True
    )
    claims = sum(row["claims"] for row in rows)
    return {
        "drugs": len(rows),
        "claims": claims,
        "drugs_known": _rate(len(known), len(rows)),
        "claims_known": _rate(sum(row["claims"] for row in known), claims),
        "most_claimed_not_known": [
            [f"{row['brand']} ({row['generic']})", row["claims"]] for row in missed[:30]
        ],
    }


# ---------------------------------------------------- FDA drug directory

_STRENGTH = re.compile(r"^\s*(\.?\d[\d.,]*)\s*([A-Za-z\[\]]+)\s*/\s*(\d[\d.]*)?\s*([A-Za-z]+)?\s*$")


def directory_lines(path: Path) -> list[dict[str, str]]:
    """One line per distinct single-ingredient prescription product.

    The line is the product as a medication list would write it: its name,
    its strength as the FDA gives it ("10 mg" for "10 mg/1", "5 mg/mL"
    unchanged) and its form.
    """

    with zipfile.ZipFile(path) as archive:
        data = json.load(archive.open(archive.namelist()[0]))
    seen: dict[str, dict[str, str]] = {}
    for item in data["results"]:
        parts = item.get("active_ingredients") or []
        if item.get("product_type") != "HUMAN PRESCRIPTION DRUG" or len(parts) != 1:
            continue
        match = _STRENGTH.match(parts[0].get("strength") or "")
        name = (item.get("brand_name") or item.get("generic_name") or "").strip()
        if not match or not name:
            continue
        amount = match.group(1).replace(",", "")
        amount = f"0{amount}" if amount.startswith(".") else amount
        per = "" if match.group(3) in (None, "1") and match.group(4) in (None, "1") else (
            f"/{'' if match.group(3) in (None, '1') else match.group(3)}{match.group(4) or ''}"
        )
        strength = f"{amount} {match.group(2)}{per}"
        line = f"{name} {strength} {(item.get('dosage_form') or '').title()}".strip()
        seen.setdefault(
            line.lower(),
            {"id": item.get("product_ndc", ""), "line": line, "name": name,
             "dose": f"{amount} {match.group(2)}"},
        )
    return list(seen.values())


def score_directory(lines: list[dict[str, str]]) -> dict[str, Any]:
    parts: dict[bool, Counter[str]] = {True: Counter(), False: Counter()}
    unread: Counter[str] = Counter()
    wrong: list[str] = []
    for item in lines:
        study = _study(item["id"])
        count = parts[study]
        gold = normalize_dose(item["dose"])
        count["products"] += 1
        count["name_known"] += _known(item["name"])
        if gold is None:
            # A unit the reader does not use at all (%, [USP'U], g/100mL).
            count["unit_not_ours"] += 1
            continue
        count["with_our_unit"] += 1
        rows = extract_rules([PageText(number=1, kind="text", text=item["line"])])
        if not rows:
            count["no_row"] += 1
            if study:
                unread[_shape(item["name"])] += 1
            continue
        want = normalize_name(item["name"])
        named = [row for row in rows if normalize_name(row["medication_name"]) == want]
        right = any(normalize_dose(row.get("dose")) == gold for row in rows)
        count["row"] += 1
        count["name_whole"] += bool(named)
        count["dose_right"] += right
        if study and not right and len(wrong) < 12:
            wrong.append(f"{item['line']} (read {rows[0]['dose']})")

    def result(count: Counter[str]) -> dict[str, Any]:
        return {
            "products": count["products"],
            "name_known": _rate(count["name_known"], count["products"]),
            "unit_not_ours": count["unit_not_ours"],
            "with_our_unit": count["with_our_unit"],
            "row_reported": _rate(count["row"], count["with_our_unit"]),
            "whole_name_right": _rate(count["name_whole"], count["with_our_unit"]),
            "dose_right": _rate(count["dose_right"], count["with_our_unit"]),
        }

    study = result(parts[True])
    study["commonest"] = {"no_row_name_shapes": unread.most_common(12), "dose_wrong": wrong}
    return {"study_part": study, "held_back_part": result(parts[False])}


def _shape(name: str) -> str:
    """What kind of name was not read: digits in it, many words, short words."""

    words = name.split()
    if re.search(r"\d", name):
        return "has a digit"
    if len(words) > 4:
        return "more than four words"
    if any(len(word) < 3 for word in words):
        return "has a word under three letters"
    if re.search(r"[^A-Za-z\s-]", name):
        return "has punctuation"
    return "plain name"


# -------------------------------------------------------- typed reports


def report_texts(path: Path) -> list[tuple[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return [
            (str(index), row.get("transcription") or "")
            for index, row in enumerate(csv.DictReader(handle))
            if (row.get("transcription") or "").strip()
        ]


# The samples were saved with their line breaks turned into commas.
_UNFLATTEN = re.compile(r"([.:])\s*,\s*|\s*,\s*(?=\d{1,2}\.\s)")
_DOSE_AFTER = re.compile(r"\s{1,3}(\d[\d.,]*\s*(?:mg|mcg|g|mL|units?|mEq))\b", re.IGNORECASE)


def named_with_dose(text: str) -> list[tuple[str, str]]:
    """Each known drug name with a dose written straight after it, as (name, dose).

    The plainest kind of mention there is, found without the reader, so the
    share of them that became a row says how much a typed report loses.
    """

    from medextract.history import _vocabulary

    found = []
    for match in _vocabulary(()).finditer(text):
        after = _DOSE_AFTER.match(text, match.end())
        dose = normalize_dose(after.group(1)) if after else None
        if dose:
            found.append((normalize_name(match.group(0)), dose))
    return found


def score_reports(texts: list[tuple[str, str]]) -> dict[str, Any]:
    """No answer key: speed, crashes, and rows whose name is not a known drug."""

    count: Counter[str] = Counter()
    odd: Counter[str] = Counter()
    missed: list[str] = []
    slowest = seconds = 0.0
    for key, text in texts:
        page = _UNFLATTEN.sub(lambda found: (found.group(1) or "") + "\n", text)
        started = time.perf_counter()
        try:
            rows = extract_rules([PageText(number=1, kind="text", text=page)])
        except Exception:  # noqa: BLE001 - a crash is the finding
            count["crashed"] += 1
            continue
        took = time.perf_counter() - started
        seconds += took
        slowest = max(slowest, took)
        count["reports"] += 1
        count["characters"] += len(text)
        count["with_a_row"] += bool(rows)
        count["rows"] += len(rows)
        read = {
            (normalize_name(str(row["medication_name"])), normalize_dose(row.get("dose")))
            for row in rows
        }
        for name, dose in named_with_dose(page):
            count["named_with_dose"] += 1
            hit = any(dose == got and (name in said or said in name) for said, got in read)
            count["named_with_dose_read"] += hit
            if not hit and _study(key) and len(missed) < 400:
                missed.append(f"{name} {dose}")
        for row in rows:
            name = str(row["medication_name"])
            if not _known(name):
                count["rows_name_not_known"] += 1
                if _study(key):
                    odd[name.lower()] += 1
    return {
        "reports": count["reports"],
        "crashed": count["crashed"],
        "characters": count["characters"],
        "seconds": round(seconds, 1),
        "reports_per_second": round(count["reports"] / seconds, 1) if seconds else None,
        "slowest_report_seconds": round(slowest, 2),
        "with_a_row": _rate(count["with_a_row"], count["reports"]),
        "rows": count["rows"],
        "named_with_dose": count["named_with_dose"],
        "named_with_dose_read": _rate(count["named_with_dose_read"], count["named_with_dose"]),
        "rows_name_not_known": _rate(count["rows_name_not_known"], count["rows"]),
        "commonest_names_not_known": odd.most_common(25),
    }


# ------------------------------------------- opioid prescription instructions

_SHEET = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def sig_rows(path: Path):
    """Each row of the spreadsheet's first sheet as a dict keyed by its header.

    Read with the standard library: an .xlsx file is a zip of XML.
    """

    from xml.etree import ElementTree

    with zipfile.ZipFile(path) as book:
        shared: list[str] = []
        with book.open("xl/sharedStrings.xml") as handle:
            for _, item in ElementTree.iterparse(handle):
                if item.tag == f"{_SHEET}si":
                    shared.append("".join(text.text or "" for text in item.iter(f"{_SHEET}t")))
                    item.clear()
        header: dict[str, str] = {}
        with book.open("xl/worksheets/sheet1.xml") as handle:
            for _, row in ElementTree.iterparse(handle):
                if row.tag != f"{_SHEET}row":
                    continue
                cells: dict[str, str] = {}
                for cell in row:
                    column = re.match(r"[A-Z]+", cell.get("r") or "")
                    value = cell.find(f"{_SHEET}v")
                    if column is None or value is None or value.text is None:
                        continue
                    text = shared[int(value.text)] if cell.get("t") == "s" else value.text
                    cells[column.group(0)] = text
                row.clear()
                if not header:
                    header = cells
                else:
                    yield {name: cells.get(column, "") for column, name in header.items()}


_COUNTED_FORMS = {"tablet", "capsule", "film", "lozenge", "patch", ""}


def _score_units(row: dict[str, str], said: str, count: Counter[str], reader) -> None:
    """Tablets (or capsules, films, patches) per dose against the authors' count."""

    if (row.get("DOSE_UNIT") or "").lower() not in _COUNTED_FORMS:
        return
    try:
        gold = float(row.get("UNITS_PER_DOSE_DISCRETE") or row.get("UNITS_PER_DOSE_FT") or "")
    except ValueError:
        return
    count["with_units"] += 1
    found = reader(said)
    if found is None:
        count["units_unread"] += 1
    elif found["units"] is None:
        count["units_unclear"] += 1
    elif abs(found["units"] - gold) < 0.01:
        count["units_same"] += 1
    else:
        count["units_different"] += 1


def score_sigs(rows) -> dict[str, Any]:
    """Prescription instructions against the doses a day their authors worked out.

    The frequency is read from the instructions and turned into doses a day
    the way the opioid check does it. An instruction with a range ("every 4
    to 6 hours") has no single count here, and is counted apart: the authors
    took the most the words allow. Each distinct product line ("OXYCODONE 5
    MG PO TABS") is also read once as a medication line.
    """

    from medextract.clinical import doses_per_day
    from medextract.perdose import units_per_dose

    parts: dict[bool, Counter[str]] = {True: Counter(), False: Counter()}
    lists = {name: Counter() for name in ("unread", "different", "no_count", "no_row")}
    products: set[str] = set()
    for row in rows:
        study = _study(row["ID"])
        count = parts[study]
        said = row.get("SIG") or row.get("FREETEXT_SIG") or ""
        count["prescriptions"] += 1
        product = row.get("DESCRIPTION") or ""
        if product and product not in products:
            products.add(product)
            count["products"] += 1
            count["product_known"] += _known(product)
            read = extract_rules([PageText(number=1, kind="text", text=product)])
            count["product_row"] += bool(read)
            if study and not read:
                lists["no_row"][product] += 1
        _score_units(row, said, count, units_per_dose)
        try:
            gold = float(row.get("DOSES_PER_DAY_DISCRETE") or row.get("DOSES_PER_DAY_FT") or "")
        except ValueError:
            continue
        count["with_count"] += 1
        frequency = normalize_frequency(said)
        per_day = doses_per_day(frequency)
        if frequency is None:
            count["unread"] += 1
            name = "unread"
        elif per_day is None:
            count["no_count"] += 1
            name = "no_count"
        elif abs(per_day - gold) < 0.01:
            count["same"] += 1
            continue
        else:
            count["different"] += 1
            name = "different"
        if study:
            lists[name][f"{said[:80]} (theirs {gold:g}, read {frequency})"] += 1

    def result(count: Counter[str]) -> dict[str, Any]:
        return {
            "prescriptions": count["prescriptions"],
            "with_count": count["with_count"],
            "same": _rate(count["same"], count["with_count"]),
            "no_count": _rate(count["no_count"], count["with_count"]),
            "different": _rate(count["different"], count["with_count"]),
            "unread": _rate(count["unread"], count["with_count"]),
            "with_units": count["with_units"],
            "units_same": _rate(count["units_same"], count["with_units"]),
            "units_unclear": _rate(count["units_unclear"], count["with_units"]),
            "units_different": _rate(count["units_different"], count["with_units"]),
            "units_unread": _rate(count["units_unread"], count["with_units"]),
            "products": count["products"],
            "product_known": _rate(count["product_known"], count["products"]),
            "product_row": _rate(count["product_row"], count["products"]),
        }

    study = result(parts[True])
    study["commonest"] = {
        "unread": _repeated(lists["unread"]),
        "different": _repeated(lists["different"]),
        "no_count": _repeated(lists["no_count"]),
        "no_row": [(text, number) for text, number in lists["no_row"].most_common(12)],
    }
    return {"study_part": study, "held_back_part": result(parts[False])}


# ------------------------------------------------- fresh made-up patients


def score_patients(folder: Path, printed: Path) -> dict[str, Any]:
    """Generated patient summaries, scored the way the scorecard scores its 555.

    Nothing in the reader was tuned on these, so there is no study part:
    every patient counts.
    """

    from medextract.openbench import score_summaries

    files = sorted(folder.glob("*.xml"))
    started = time.perf_counter()
    result = score_summaries(files, printed)
    result["files"] = len(files)
    result["seconds"] = round(time.perf_counter() - started, 1)
    return result


# ------------------------------------------------------- scanned documents

_TOKEN = re.compile(r"[a-z0-9]+")


def scan_pages(folder: Path):
    """Each scan as (subset, part, image bytes, true text)."""

    import pyarrow.parquet as parquet

    for subset in SCAN_SUBSETS:
        for part in ("train", "test"):
            path = folder / f"{subset}-{part}.parquet"
            if not path.is_file():
                continue
            for row in parquet.read_table(path).to_pylist():
                yield subset, part, row["image"]["bytes"], row["ground_truth"]


def words_recovered(read: str, truth: str) -> tuple[int, int]:
    """How many of the true words are in what was read, each counted as often as it occurs."""

    want = Counter(_TOKEN.findall(truth.lower()))
    got = Counter(_TOKEN.findall(read.lower()))
    return sum(min(number, got[word]) for word, number in want.items()), sum(want.values())


def score_scans(pages, workdir: Path) -> dict[str, Any]:
    """Each scan read the way an uploaded image is, against its true text.

    The benchmark's own exemplar documents are the part open for study. The
    rest are held back.
    """

    from medextract.pdftext import read_pdf

    workdir.mkdir(parents=True, exist_ok=True)
    tally: dict[tuple[str, str], Counter[str]] = {}
    for index, (subset, part, image, truth) in enumerate(pages):
        path = workdir / f"scan-{index}.png"
        path.write_bytes(image)
        count = tally.setdefault((subset, part), Counter())
        started = time.perf_counter()
        try:
            read = "\n".join(page.text for page in read_pdf(path))
        except Exception:  # noqa: BLE001 - a crash is the finding
            count["crashed"] += 1
            read = ""
        count["seconds"] += time.perf_counter() - started  # type: ignore[assignment]
        found, wanted = words_recovered(read, truth)
        count["documents"] += 1
        count["words"] += wanted
        count["words_found"] += found
        count["nothing_read"] += not read.strip()
        path.unlink()
    out: dict[str, Any] = {}
    for subset in SCAN_SUBSETS:
        out[subset] = {}
        for part, label in (("train", "study_part"), ("test", "held_back_part")):
            count = tally.get((subset, part), Counter())
            out[subset][label] = {
                "documents": count["documents"],
                "words": count["words"],
                "words_found": _rate(count["words_found"], count["words"]),
                "nothing_read": count["nothing_read"],
                "crashed": count["crashed"],
                "seconds_per_document": (
                    round(count["seconds"] / count["documents"], 1) if count["documents"] else None
                ),
            }
    return out


# ----------------------------------------------------------------- report


def build(folder: Path | None = None, *, only: tuple[str, ...] = ()) -> dict[str, Any]:
    """Run every stress test whose data is here. Others keep their last result."""

    root = folder or stress_dir()
    last_path = reports_dir() / "stress.json"
    last = json.loads(last_path.read_text(encoding="utf-8")) if last_path.is_file() else {}
    today = datetime.now(UTC).date().isoformat()
    runs = {
        "faers": lambda path: score_faers(faers_rows(path)),
        "part_d": lambda path: score_part_d(part_d_rows(path)),
        "directory": lambda path: score_directory(directory_lines(path)),
        "reports": lambda path: score_reports(report_texts(path)),
        "sigs": lambda path: score_sigs(sig_rows(path)),
        "patients": lambda path: score_patients(path, root / "patients-printed"),
        "scans": lambda path: score_scans(scan_pages(path), root / "scan-work"),
    }
    results: dict[str, Any] = {}
    for key, run in runs.items():
        path = root / SOURCES[key]["file"]
        wanted = not only or key in only
        if wanted and path.exists():
            meta = {name: SOURCES[key][name] for name in ("name", "source", "license")}
            results[key] = {**meta, "run_on": today, "result": run(path)}
        elif key in (last.get("results") or {}):
            results[key] = last["results"][key]
    return {
        "generated_at": datetime.now(UTC).replace(microsecond=0).isoformat(),
        "note": NOTE,
        "results": results,
    }


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.1f}%"


def _listed(items: list, limit: int = 12) -> str:
    return "; ".join(f"`{text}` ({count:,})" for text, count in items[:limit]) or "none"


def render(card: dict[str, Any]) -> str:
    lines = ["# Stress tests", "", card["note"], ""]
    results = card["results"]

    def head(key: str) -> dict[str, Any] | None:
        item = results.get(key)
        if not item:
            return None
        lines.extend(
            [f"## {item['name']}", "",
             f"[Source]({item['source']}). {item['license']}. Run on {item['run_on']}.", ""]
        )
        return item["result"]

    def two(study: dict[str, Any], held: dict[str, Any], rows: list[tuple[str, Any]]) -> None:
        lines.extend(["| Measure | Part open for study | Part held back |", "| --- | --- | --- |"])
        lines.extend(f"| {label} | {pick(study)} | {pick(held)} |" for label, pick in rows)
        lines.append("")

    result = head("faers")
    if result:
        study, held = result["study_part"], result["held_back_part"]
        two(study, held, [
            ("Drug rows", lambda part: f"{part['drug_rows']:,}"),
            ("Rows whose drug the product knows", lambda part: _pct(part["drug_names_known"])),
            ("Dose wordings with a number and FDA's amount", lambda part: f"{part['doses']:,}"),
            ("Dose read the same as FDA's", lambda part: _pct(part["dose_same"])),
            (
                "FDA recorded the daily total, we read the single dose",
                lambda part: _pct(part["dose_daily_total"]),
            ),
            ("Dose read differently", lambda part: _pct(part["dose_different"])),
            ("Dose not read", lambda part: _pct(part["dose_unread"])),
            ("Wordings with an FDA frequency code we use", lambda part: f"{part['frequencies']:,}"),
            ("Frequency read the same as FDA's", lambda part: _pct(part["frequency_same"])),
            (
                "FDA coded once a day, the wording says otherwise",
                lambda part: _pct(part["frequency_fda_daily"]),
            ),
            ("Frequency read differently", lambda part: _pct(part["frequency_different"])),
            ("Frequency not read", lambda part: _pct(part["frequency_unread"])),
        ])
        common = study["commonest"]
        lines.extend([
            "Commonest in the part open for study:", "",
            f"- Dose read differently: {_listed(common['dose_different'])}.",
            f"- Dose not read: {_listed(common['dose_unread'])}.",
            f"- Frequency read differently: {_listed(common['frequency_different'])}.",
            f"- Frequency not read: {_listed(common['frequency_unread'])}.",
            f"- Drugs not known: {_listed(common['names_not_known'], 25)}.",
            "",
        ])
    result = head("part_d")
    if result:
        lines.extend([
            "| Measure | Result |", "| --- | --- |",
            f"| Drugs Medicare paid for | {result['drugs']:,} |",
            f"| Claims | {result['claims']:,} |",
            f"| Drugs the product knows | {_pct(result['drugs_known'])} |",
            f"| Claims for a drug the product knows | {_pct(result['claims_known'])} |",
            "",
            f"Most claimed and not known: {_listed(result['most_claimed_not_known'], 30)}.",
            "",
        ])
    result = head("directory")
    if result:
        study, held = result["study_part"], result["held_back_part"]
        two(study, held, [
            ("Distinct single-drug prescription products", lambda part: f"{part['products']:,}"),
            ("Product name the product knows", lambda part: _pct(part["name_known"])),
            (
                "Strength in a unit the reader does not use",
                lambda part: f"{part['unit_not_ours']:,}",
            ),
            ("Lines in a unit it does use", lambda part: f"{part['with_our_unit']:,}"),
            ("Reported as a medication row", lambda part: _pct(part["row_reported"])),
            ("Whole name right", lambda part: _pct(part["whole_name_right"])),
            ("Dose right", lambda part: _pct(part["dose_right"])),
        ])
        common = study["commonest"]
        lines.extend([
            f"Names with no row, by shape, in the part open for study: "
            f"{_listed(common['no_row_name_shapes'])}.", "",
            "Doses read wrong there: "
            + ("; ".join(f"`{x}`" for x in common["dose_wrong"]) or "none")
            + ".", "",
        ])
    result = head("reports")
    if result:
        lines.extend([
            "| Measure | Result |", "| --- | --- |",
            f"| Reports read | {result['reports']:,} |",
            f"| Reports that crashed the reader | {result['crashed']} |",
            f"| Characters read | {result['characters']:,} |",
            f"| Time | {result['seconds']} seconds ({result['reports_per_second']} reports a "
            "second) |",
            f"| Slowest report | {result['slowest_report_seconds']} seconds |",
            f"| Reports with at least one medication row | {_pct(result['with_a_row'])} |",
            f"| Medication rows | {result['rows']:,} |",
            f"| Rows whose name the product does not know | "
            f"{_pct(result['rows_name_not_known'])} |",
            f"| Known drug with a dose written straight after it | "
            f"{result['named_with_dose']:,} |",
            f"| Of those, reported as a row with that dose | "
            f"{_pct(result['named_with_dose_read'])} |",
            "",
            "Commonest names it does not know, in a fifth of the reports: "
            f"{_listed(result['commonest_names_not_known'], 25)}.",
            "",
        ])
    result = head("sigs")
    if result:
        study, held = result["study_part"], result["held_back_part"]
        two(study, held, [
            ("Prescriptions", lambda part: f"{part['prescriptions']:,}"),
            ("With the authors' doses a day", lambda part: f"{part['with_count']:,}"),
            ("Doses a day the same as theirs", lambda part: _pct(part["same"])),
            (
                "Frequency read, but a range with no single count",
                lambda part: _pct(part["no_count"]),
            ),
            ("Doses a day different from theirs", lambda part: _pct(part["different"])),
            ("Frequency not read", lambda part: _pct(part["unread"])),
            (
                "With the authors' tablets (or capsules, patches) per dose",
                lambda part: f"{part.get('with_units', 0):,}",
            ),
            ("Tablets per dose the same as theirs", lambda part: _pct(part.get("units_same"))),
            (
                "Tablets per dose unclear (two different counts in the words)",
                lambda part: _pct(part.get("units_unclear")),
            ),
            (
                "Tablets per dose different from theirs",
                lambda part: _pct(part.get("units_different")),
            ),
            ("Tablets per dose not read", lambda part: _pct(part.get("units_unread"))),
            ("Product lines first seen in this part", lambda part: f"{part['products']:,}"),
            ("Product lines whose drug we know", lambda part: _pct(part["product_known"])),
            ("Product lines reported as a row", lambda part: _pct(part["product_row"])),
        ])
        common = study["commonest"]
        lines.extend([
            "Commonest in the part open for study:", "",
            f"- Frequency not read: {_listed(common['unread'])}.",
            f"- A range with no single count: {_listed(common['no_count'])}.",
            f"- Doses a day different: {_listed(common['different'])}.",
            f"- Product lines with no row: {_listed(common['no_row'])}.",
            "",
        ])
    result = head("patients")
    if result:
        dose, start = result["dose"], result["start_date"]
        lines.extend([
            "| Measure | Result |", "| --- | --- |",
            f"| Patients generated | {result['files']:,} |",
            f"| Patients with a medication list | {result['patients']:,} |",
            f"| Pages read | {result['pages']:,} |",
            f"| Medications listed | {result['medications']:,} |",
            f"| Drug name found | {_pct(result['name_found_rate'])} |",
            f"| Reported as a row | {_pct(result['row_reported_rate'])} |",
            f"| Dose right | {_pct(dose['rate'])} of {dose['labeled']:,} "
            f"({dose['wrong']:,} wrong) |",
            f"| Start date right | {_pct(start['rate'])} ({start['wrong']:,} wrong) |",
            f"| Page right | {_pct(result['page_right_rate'])} |",
            f"| Rows for a drug not in the patient's list | {result['rows_not_in_the_list']:,} |",
            f"| Time | {result['seconds']} seconds |",
            "",
            f"Most missed: {_listed(result['most_missed'])}.",
            "",
        ])
    result = head("scans")
    if result:
        lines.extend([
            "| Kind of scan | Documents held back | True words found | Nothing read | Crashed | "
            "Seconds a document | True words found, study part |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ])
        for subset in SCAN_SUBSETS:
            held, study = result[subset]["held_back_part"], result[subset]["study_part"]
            lines.append(
                f"| {subset} | {held['documents']} | {_pct(held['words_found'])} | "
                f"{held['nothing_read']} | {held['crashed']} | {held['seconds_per_document']} | "
                f"{_pct(study['words_found'])} |"
            )
        lines.append("")
    return "\n".join(lines)


def write(card: dict[str, Any], folder: Path | None = None) -> tuple[Path, Path]:
    folder = folder or reports_dir()
    folder.mkdir(parents=True, exist_ok=True)
    json_path, md_path = folder / "stress.json", folder / "stress.md"
    write_text_atomic(json_path, json.dumps(card, indent=2) + "\n")
    write_text_atomic(md_path, render(card))
    return md_path, json_path
