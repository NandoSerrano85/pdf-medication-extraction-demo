"""Training and test examples for tuning the small model behind "Ask about
this packet".

Every example is one question exactly as the app would send it: the same
instruction, the same numbered passages the lookup would pick, and the answer
the model should have written. The right answer is known without a person
reading anything, because every packet here is made up and its facts come
with it:

* **patients**: Synthea's made-up patients. The medication list in each
  summary is structured, so drug, strength and start date are known.
* **notes**: clinic notes this module writes itself around names from the
  drug dictionary, in four layouts, with a prescriber, how often and a start
  date. The made-up patients carry none of those three, and a model that only
  ever saw "prescriber not written" would learn to say so every time.
* **samples**: the hand-made sample packets in ``data/samples``. They are
  never trained on. They are the check that tuning on the two sets above did
  not make the model worse on documents that look different.

Patients and notes are split by packet into train, valid and test, so no
packet's facts are both learned and tested. No real patient record is used,
and none may be added here.

The files this writes are read by ``scripts/tune_model.py``, which does the
tuning and the scoring on a Mac and needs nothing from this package.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import random
import re
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from medextract import assistant
from medextract.dictionary import dictionary
from medextract.pdftext import PageText

VERSION = 2
SEED = 20261219
SETS = ("patients", "notes", "samples")

_SIMPLE_PRODUCT = re.compile(
    r"^([A-Za-z][A-Za-z ]*?) (\d+(?:\.\d+)?) (MG|MCG|UNT|ML|MEQ) [A-Za-z ]+$"
)
_MONTHS = (
    "January February March April May June July August September October November December"
).split()


# --- packets ----------------------------------------------------------------


def packet_from_pages(pages: list[PageText]) -> Any:
    """Pages read into what the question box works from: the page words and
    the medication list the rules reader makes of them."""

    from medextract.pipeline import _medications_from_raw
    from medextract.rules import extract_rules

    medications = _medications_from_raw(extract_rules(pages), page_count=len(pages))
    return SimpleNamespace(
        pages=[SimpleNamespace(page=page.number, text=page.text) for page in pages],
        medications=medications,
    )


def _flat(text: str) -> str:
    return " ".join(text.lower().split())


def _date_forms(iso: str) -> list[str]:
    """The ways a page may write one day. The first is the plain form."""

    year, month, day = (int(part) for part in iso.split("-"))
    name = _MONTHS[month - 1]
    return [
        iso,
        f"{month:02d}/{day:02d}/{year}",
        f"{month}/{day}/{year}",
        f"{month:02d}/{day:02d}/{year % 100:02d}",
        f"{name} {day}, {year}",
        f"{name[:3]} {day}, {year}",
        f"{day} {name[:3]} {year}",
        f"{day} {name} {year}",
    ]


def _dose_forms(dose: str) -> list[str]:
    match = re.match(r"^(\d+(?:\.\d+)?)\s*([A-Za-z]+)$", dose.strip())
    if not match:
        return [dose]
    return [f"{match.group(1)} {match.group(2)}", f"{match.group(1)}{match.group(2)}"]


def _pieces(text: str) -> list[str]:
    """A passage cut into its lines, and the whole list into its rows."""

    return [
        " ".join(part.split())
        for line in text.splitlines()
        for part in line.split("; ")
        if part.strip()
    ]


def _beside(chosen, drug: str, forms) -> bool:
    """Whether a passage sent has one of ``forms`` on the drug's own line."""

    return any(
        drug.lower() in piece.lower() and any(f.lower() in piece.lower() for f in forms)
        for item in chosen
        for piece in _pieces(item.text)
    )


class _Asked:
    """One packet with its passages, ready to turn facts into examples."""

    def __init__(self, packet_id: str, source: str, packet: Any, rng: random.Random):
        self.packet_id = packet_id
        self.source = source
        self.found = assistant.passages(packet)
        self.rng = rng
        self.rows: list[dict] = []

    def _chosen(self, question: str) -> list[assistant.Passage]:
        self.last_chosen = [item for item, _score in assistant.retrieve(question, self.found)]
        return self.last_chosen

    def _where(self, chosen: list[assistant.Passage], drug: str, forms: list[str]):
        """The first passage sent that has the drug and the fact, and the
        fact as that passage writes it."""

        for number, item in enumerate(chosen, start=1):
            # The fact has to be on the drug's own line (or its own part of
            # the whole list), not anywhere in a passage that names it.
            for piece in _pieces(item.text):
                low = piece.lower()
                if drug.lower() not in low:
                    continue
                for form in forms:
                    at = low.find(form.lower())
                    if at >= 0:
                        return number, piece[at : at + len(form)]
        return None

    def _add(self, kind: str, question: str, chosen, answer: str, expect: dict) -> None:
        self.rows.append(
            {
                "id": f"{self.packet_id}:{len(self.rows)}",
                "set": self.source,
                "kind": kind,
                "messages": [
                    {"role": "system", "content": assistant.SYSTEM_PROMPT},
                    {"role": "user", "content": assistant.build_prompt(question, chosen)},
                    {"role": "assistant", "content": answer},
                ],
                "expect": expect,
            }
        )

    def fact(self, kind: str, wordings: list[str], drug: str, forms: list[str], said: str) -> bool:
        """A question whose answer is on a passage. ``said`` is the answer
        with ``{drug}``, ``{value}`` and ``{n}`` left to fill in. Nothing is
        added when the lookup did not bring the fact, because then the right
        answer depends on reading the passages, and nobody has."""

        question = self.rng.choice(wordings).format(d=drug)
        chosen = self._chosen(question)
        place = self._where(chosen, drug, forms)
        if place is None:
            return False
        number, written = place
        self._add(
            kind,
            question,
            chosen,
            said.format(drug=drug, value=written, n=number),
            {"not_found": False, "all": [forms], "cite": number},
        )
        return True

    def nothing(self, kind: str, wordings: list[str], drug: str, forms: list[str] = ()) -> bool:
        """A question the packet does not answer. Asked only when the lookup
        still sends passages, since otherwise the app never asks the model.
        ``forms`` are wordings that must be on none of the passages."""

        question = self.rng.choice(wordings).format(d=drug)
        chosen = self._chosen(question)
        if not chosen:
            return False
        sent = _flat(" ".join(item.text for item in chosen))
        if any(form.lower() in sent for form in forms):
            return False
        self._add(
            kind,
            question,
            chosen,
            assistant.NOT_FOUND,
            {"not_found": True, "all": [], "cite": None},
        )
        return True

    def whole_list(self, wordings: list[str], *, most: int = 6) -> bool:
        question = self.rng.choice(wordings)
        chosen = self._chosen(question)
        if not chosen or chosen[0].kind != "whole_list":
            return False
        listed = chosen[0].text.split(": ", 1)[1].rstrip(".").split("; ")
        if not 1 <= len(listed) <= most:
            return False
        word = "medication" if len(listed) == 1 else "medications"
        self._add(
            "whole_list",
            question,
            chosen,
            f"The list has {len(listed)} {word}: " + "; ".join(listed) + " [1].",
            {"not_found": False, "all": [[row] for row in listed], "cite": 1},
        )
        return True

    def sentence(self, kind: str, question: str, needle: str, said: str) -> bool:
        """A question answered by a sentence that is on a passage as it is."""

        chosen = self._chosen(question)
        for number, item in enumerate(chosen, start=1):
            if needle.lower() in _flat(item.text):
                self._add(
                    kind,
                    question,
                    chosen,
                    f"{said} [{number}].",
                    {"not_found": False, "all": [[needle]], "cite": number},
                )
                return True
        return False


START = [
    "When was {d} started?",
    "What is the start date of {d}?",
    "When did the patient start {d}?",
    "{d} start date?",
]
DOSE = [
    "What dose of {d} is listed?",
    "What is the dose of {d}?",
    "What strength is the {d}?",
    "{d} dose?",
]
OFTEN = [
    "How often is {d} taken?",
    "What is the frequency for {d}?",
    "How often does she take {d}?",
]
WHO = ["Who prescribed {d}?", "Which prescriber ordered {d}?", "Who is the prescriber for {d}?"]
TAKING = ["Is the patient taking {d}?", "Is {d} on the medication list?"]
ALL = [
    "Which medications is the patient taking?",
    "List the medications.",
    "What medicines is the patient on?",
]


def _absent(rng: random.Random, texts: list[str]) -> str | None:
    """A drug from the dictionary that no page of this packet names."""

    everything = _flat(" ".join(texts))
    names = sorted(dictionary().generics)
    for _ in range(20):
        name = rng.choice(names)
        if name not in everything:
            return name.capitalize()
    return None


# --- Synthea patients -------------------------------------------------------


def patient_examples(xml: Path, printed: Path, rng: random.Random, *, most: int = 8) -> list[dict]:
    """Examples from one made-up patient summary, printed and read as the
    app would read it."""

    from medextract.openbench import print_summary, summary_medications
    from medextract.pdftext import read_pdf

    listed = summary_medications(xml)
    if not listed:
        return []
    pdf = printed / f"{xml.stem}.pdf"
    if not pdf.is_file():
        printed.mkdir(parents=True, exist_ok=True)
        print_summary(xml, pdf)
    pages = read_pdf(pdf)
    packet_id = "patient-" + hashlib.sha256(xml.name.encode()).hexdigest()[:12]
    asked = _Asked(packet_id, "patients", packet_from_pages(pages), rng)
    simple = []
    for product, starts in sorted(listed.items()):
        match = _SIMPLE_PRODUCT.match(product)
        if match:
            simple.append((match.group(1), f"{match.group(2)} {match.group(3)}", sorted(starts)))
    rng.shuffle(simple)
    for drug, strength, starts in simple[:3]:
        if len(starts) == 1 and starts[0]:
            asked.fact("start", START, drug, [starts[0]], "{drug} was started on {value} [{n}].")
        asked.fact(
            "dose", DOSE, drug, _dose_forms(strength), "The dose of {drug} is {value} [{n}]."
        )
    if simple:
        drug, strength, _starts = simple[0]
        asked.fact("taking", TAKING, drug, [drug], "Yes, {value} is on the medication list [{n}].")
        # Nothing in these summaries says who prescribed or how often.
        if rng.random() < 0.35:
            asked.nothing("no_prescriber", WHO, drug, ["dr.", " md"])
        if rng.random() < 0.25:
            asked.nothing("no_frequency", OFTEN, drug, ["daily", "times a day", "every "])
    texts = [page.text for page in pages]
    missing = _absent(rng, texts)
    if missing:
        asked.nothing("absent", TAKING, missing, [missing])
        if rng.random() < 0.5:
            asked.nothing("absent", START + DOSE, missing, [missing])
    if rng.random() < 0.6:
        asked.whole_list(ALL)
    if rng.random() < 0.3:
        asked.sentence(
            "allergies",
            rng.choice(["Does the patient have any allergies?", "What allergies are listed?"]),
            "There are no current allergies",
            "There are no current allergies at the time of this document's creation",
        )
    rng.shuffle(asked.rows)
    return asked.rows[:most]


# --- clinic notes written here ----------------------------------------------

_FIRST = (
    "Elena Marcus Priya Tobias Ingrid Samuel Noor Felix Carmen Dmitri Aiko Rafael Greta Owen "
    "Leila Hugo Maeve Idris Sofia Anders Thandi Julian Mirela Kenji"
).split()
_LAST = (
    "Cho Albright Raman Whitfield Soto Lindqvist Okoro Bannerjee Castellan Yoon Farrow Mbeki "
    "Novak Delacroix Hartwell Ibarra Stavros Kimura Underhill Ferreira Quist Oyelaran Brandt Vale"
).split()
_DOSES = (
    "2.5 mg|5 mg|10 mg|20 mg|25 mg|40 mg|50 mg|75 mg|81 mg|100 mg|150 mg|200 mg|250 mg|"
    "500 mg|850 mg|1000 mg|25 mcg|50 mcg|88 mcg|112 mcg"
).split("|")
_OFTEN = (
    "once daily|twice daily|three times daily|every 8 hours|every 12 hours|at bedtime|"
    "every morning|once weekly|daily|BID|TID|QHS|twice a day with meals|every evening"
).split("|")
_FILLER = [
    "Reason for visit: follow-up of long-term conditions.",
    "Vitals: BP {a}/{b}, pulse {c}, weight {w} lb.",
    "Assessment: stable. Continue the current plan.",
    "Return to clinic in {k} weeks. Call sooner with new symptoms.",
    "Labs ordered: basic metabolic panel, lipid panel.",
    "Patient reports taking medications as directed.",
    "Clinic phone 555-01{c}. Fax 555-01{k}{k}.",
    "No falls. No new allergies reported at this visit.",
    "Diet and exercise reviewed. Smoking status: never.",
    "Next appointment to be scheduled at the front desk.",
]


def _person(rng: random.Random) -> str:
    return f"{rng.choice(_FIRST)} {rng.choice(_LAST)}"


def _prescriber(rng: random.Random) -> str:
    name = _person(rng)
    return rng.choice([f"Dr. {name}", f"Dr. {name}", f"{name}, MD", f"{name}, NP"])


def _day(rng: random.Random, style: int) -> str:
    when = date(2019, 1, 1) + timedelta(days=rng.randrange(0, 2900))
    return _date_forms(when.isoformat())[(0, 1, 4, 6)[style]]


def _line(layout: str, med: dict) -> list[str]:
    drug, dose = med["drug"], med["dose"]
    often, start, who = med.get("often"), med.get("start"), med.get("who")
    if layout == "prose":
        text = f"{drug} {dose}" + (f" {often}" if often else "")
        text += f", started {start}" if start else ""
        text += f", prescribed by {who}" if who else ""
        return [text + "."]
    if layout == "rx":
        text = f"Rx: {drug} {dose} PO" + (f" {often}." if often else ".")
        text += f" Start: {start}." if start else ""
        text += f" Prescriber: {who}." if who else ""
        return [text]
    if layout == "table":
        return [" | ".join([drug, dose, often or "-", start or "-", who or "-"])]
    lines = [f"Medication: {drug}", f"Dose: {dose}"]
    if often:
        lines.append(f"Directions: take {often}")
    if start:
        lines.append(f"Start date: {start}")
    if who:
        lines.append(f"Ordered by: {who}")
    return lines


def note_packet(rng: random.Random) -> tuple[list[PageText], list[dict]]:
    """One made-up clinic note: its pages and the facts written on them."""

    generics = sorted(name for name in dictionary().generics if " " not in name and "-" not in name)
    layout = rng.choice(["prose", "rx", "table", "label"])
    style = rng.randrange(4)
    doctors = [_prescriber(rng) for _ in range(rng.choice([1, 1, 2]))]
    meds = []
    for drug in rng.sample(generics, rng.randint(3, 7)):
        med = {"drug": drug.capitalize(), "dose": rng.choice(_DOSES)}
        if rng.random() > 0.15:
            med["often"] = rng.choice(_OFTEN)
        if rng.random() > 0.25:
            med["start"] = _day(rng, style)
        if rng.random() > 0.25:
            med["who"] = rng.choice(doctors)
        meds.append(med)

    def filler(count: int) -> list[str]:
        return [
            line.format(
                a=rng.randint(104, 158),
                b=rng.randint(62, 96),
                c=rng.randint(58, 99),
                w=rng.randint(110, 260),
                k=rng.randint(2, 9),
            )
            for line in rng.sample(_FILLER, count)
        ]

    patient = _person(rng)
    page_count = rng.randint(1, 3)
    split = [meds[index::page_count] for index in range(page_count)]
    pages = []
    for number, part in enumerate(split, start=1):
        lines = [
            f"Patient: {patient}",
            f"Visit date: {_day(rng, style)}",
            *filler(rng.randint(1, 3)),
        ]
        if part:
            lines.append(rng.choice(["Medications", "Current medications", "Medication orders"]))
            if layout == "table":
                lines.append("Medication | Dose | Frequency | Start | Prescriber")
            for med in part:
                lines.extend(_line(layout, med))
        lines.extend(filler(rng.randint(1, 2)))
        pages.append(PageText(number=number, kind="text", text="\n".join(lines)))
    return pages, meds


def note_examples(index: int, rng: random.Random, *, most: int = 7) -> list[dict]:
    pages, meds = note_packet(rng)
    asked = _Asked(f"note-{index:05d}", "notes", packet_from_pages(pages), rng)
    for med in rng.sample(meds, min(3, len(meds))):
        drug = med["drug"]
        if "start" in med:
            asked.fact("start", START, drug, [med["start"]], "{drug} was started on {value} [{n}].")
        else:
            asked.nothing("no_start", START, drug, ["start"])
        asked.fact(
            "dose", DOSE, drug, _dose_forms(med["dose"]), "The dose of {drug} is {value} [{n}]."
        )
        if "often" in med:
            asked.fact("frequency", OFTEN, drug, [med["often"]], "{drug} is taken {value} [{n}].")
        if "who" in med:
            asked.fact("prescriber", WHO, drug, [med["who"]], "{value} prescribed {drug} [{n}].")
        elif not any("who" in other for other in meds):
            asked.nothing("no_prescriber", WHO, drug, ["dr.", ", md", ", np"])
    missing = _absent(rng, [page.text for page in pages])
    if missing:
        asked.nothing("absent", TAKING + START, missing, [missing])
    if rng.random() < 0.4:
        asked.whole_list(ALL)
    rng.shuffle(asked.rows)
    return asked.rows[:most]


# --- packets where a drug changes ---------------------------------------------

_CHANGED_DOSE = {
    "up": ["Increased {drug} to {dose} {often}.", "{drug} increased to {dose} {often}."],
    "down": ["Decreased {drug} to {dose} {often}.", "{drug} reduced to {dose} {often}."],
    "any": [
        "{drug} changed to {dose} {often}.",
        "{drug} dose corrected to {dose} {often}.",
        "Continue {drug} at the new dose of {dose} {often}.",
    ],
}
_CHANGED_OFTEN = [
    "{drug} changed to {often}.",
    "Now take {drug} {dose} {often}.",
    "{drug} {dose}: schedule changed to {often}.",
]


def _amount(dose: str) -> tuple[float, str]:
    number, unit = dose.split()
    return float(number), unit


def history_packet(rng: random.Random) -> tuple[list[PageText], list[dict]]:
    """A made-up packet of visits in date order where some drugs change dose
    or schedule at a later visit, and some are stopped. The newest entry is
    the one that holds; the older one stays on its page."""

    generics = sorted(name for name in dictionary().generics if " " not in name and "-" not in name)
    style = rng.randrange(4)
    doctor = _prescriber(rng)
    patient = _person(rng)
    first = date(2020, 1, 1) + timedelta(days=rng.randrange(0, 2200))
    visits = [first + timedelta(days=sum(rng.randint(14, 90) for _ in range(k))) for k in range(3)]
    forms = [_date_forms(day.isoformat())[(0, 1, 4, 6)[style]] for day in visits]
    meds = []
    for drug in rng.sample(generics, rng.randint(3, 5)):
        first_dose = rng.choice(_DOSES)
        unit = _amount(first_dose)[1]
        doses = [
            first_dose,
            rng.choice([d for d in _DOSES if d.endswith(unit) and d != first_dose]),
        ]
        meds.append(
            {
                "drug": drug.capitalize(),
                "dose": doses[0],
                "often": rng.choice(_OFTEN),
                "start": forms[0],
                "new_dose": doses[1],
                "new_often": rng.choice(_OFTEN),
            }
        )
    changing = rng.sample(meds, rng.randint(1, max(1, len(meds) - 1)))
    stopped = rng.choice([med for med in meds if med not in changing] or [None])
    pages = []
    lines = [
        f"Patient: {patient}",
        rng.choice(["Visit note", "Clinic note", "Office visit"]),
        f"Date of service: {forms[0]}",
        f"Provider: {doctor}",
    ]
    for med in meds:
        lines.append(
            f"Started {med['drug'].lower()} {med['dose']} by mouth {med['often']} on {forms[0]}. "
            f"Prescriber: {doctor}."
        )
    pages.append(lines)
    later = [
        f"Patient: {patient}",
        rng.choice(["Follow-up visit", "Follow-up note", "Return visit"]),
        f"Date of service: {forms[1]}",
        f"Provider: {doctor}",
    ]
    for med in changing:
        what = rng.choice(["dose", "dose", "often"])
        if what == "often" and med["new_often"] == med["often"]:
            continue
        med["changed"] = what
        name = med["drug"].lower()
        if what == "dose":
            way = "up" if _amount(med["new_dose"])[0] > _amount(med["dose"])[0] else "down"
            said = rng.choice(_CHANGED_DOSE[way] + _CHANGED_DOSE["any"])
            later.append(said.format(drug=name, dose=med["new_dose"], often=med["often"]))
        else:
            said = rng.choice(_CHANGED_OFTEN)
            later.append(said.format(drug=name, dose=med["dose"], often=med["new_often"]))
    if stopped:
        stopped["stopped"] = True
        later.append(
            rng.choice(["Stopped {d}.", "{d} was discontinued today.", "D/C {d}."]).format(
                d=stopped["drug"].lower()
            )
        )
    pages.append(later)
    if rng.random() < 0.5:
        # A reconciled list at the end that agrees with the newest entries.
        last = [f"Patient: {patient}", "Medication list", f"List reconciled: {forms[2]}"]
        for med in meds:
            if med.get("stopped"):
                continue
            dose = med["new_dose"] if med.get("changed") == "dose" else med["dose"]
            often = med["new_often"] if med.get("changed") == "often" else med["often"]
            last.append(f"{med['drug']} {dose} by mouth {often}. Start date: {med['start']}.")
        pages.append(last)
    return (
        [
            PageText(number=number, kind="text", text="\n".join(lines))
            for number, lines in enumerate(pages, start=1)
        ],
        meds,
    )


def history_examples(index: int, rng: random.Random, *, most: int = 5) -> list[dict]:
    """Questions whose answer is the newest entry. Asked only when the older
    entry is on the passages sent too, so the choice is really there."""

    pages, meds = history_packet(rng)
    asked = _Asked(f"history-{index:05d}", "notes", packet_from_pages(pages), rng)
    for med in meds:
        drug = med["drug"]
        if med.get("changed") == "dose":
            asked.fact(
                "changed_dose",
                DOSE,
                drug,
                _dose_forms(med["new_dose"]),
                "The newest dose of {drug} is {value} [{n}].",
            )
            if asked.rows and asked.rows[-1]["kind"] == "changed_dose":
                if not _beside(asked.last_chosen, drug, _dose_forms(med["dose"])):
                    asked.rows.pop()
        elif med.get("changed") == "often":
            asked.fact(
                "changed_frequency",
                OFTEN,
                drug,
                [med["new_often"]],
                "{drug} is now taken {value} [{n}].",
            )
            if asked.rows and asked.rows[-1]["kind"] == "changed_frequency":
                if not _beside(asked.last_chosen, drug, [med["often"]]):
                    asked.rows.pop()
        elif med.get("stopped"):
            question = rng.choice(TAKING).format(d=drug)
            chosen = asked._chosen(question)
            for number, item in enumerate(chosen, start=1):
                text = _flat(item.text)
                said = next((w for w in ("discontinued", "stopped", "d/c") if w in text), None)
                if said and drug.lower() in text:
                    asked._add(
                        "stopped",
                        question,
                        chosen,
                        f"No. {drug} was {'stopped' if said == 'd/c' else said} [{number}].",
                        {
                            "not_found": False,
                            "all": [["stopped", "discontinued", "d/c"]],
                            "cite": number,
                        },
                    )
                    break
    rng.shuffle(asked.rows)
    return asked.rows[:most]


# --- the hand-made sample packets (test only) -------------------------------


def sample_examples(rng: random.Random) -> list[dict]:
    """Questions about the sample packets, from their answer keys. A fact is
    asked only when the lookup brings it in a wording the key gives."""

    from medextract.paths import ground_truth_dir, samples_dir
    from medextract.pipeline import extract_pdf

    rows: list[dict] = []
    for pdf in sorted(samples_dir().glob("*.pdf")):
        key = ground_truth_dir() / f"{pdf.stem}.json"
        if not key.is_file():
            continue
        try:
            packet = extract_pdf(pdf, provider="offline")
        except Exception:  # noqa: BLE001, S112 - a packet this machine cannot read is left out
            continue
        asked = _Asked(f"sample-{pdf.stem}", "samples", packet, rng)
        for med in json.loads(key.read_text())["medications"]:
            drug = str(med["medication_name"]).capitalize()
            if med.get("start_date"):
                asked.fact(
                    "start",
                    START,
                    drug,
                    _date_forms(med["start_date"]),
                    "{drug} was started on {value} [{n}].",
                )
            if med.get("dose"):
                asked.fact(
                    "dose",
                    DOSE,
                    drug,
                    _dose_forms(med["dose"]),
                    "The dose of {drug} is {value} [{n}].",
                )
            if med.get("prescriber"):
                asked.fact(
                    "prescriber", WHO, drug, [med["prescriber"]], "{value} prescribed {drug} [{n}]."
                )
            if med.get("frequency"):
                asked.fact(
                    "frequency", OFTEN, drug, [med["frequency"]], "{drug} is taken {value} [{n}]."
                )
        missing = _absent(rng, [page.text for page in packet.pages])
        if missing:
            asked.nothing("absent", TAKING, missing, [missing])
        rows.extend(asked.rows)
    return rows


# --- building the files -----------------------------------------------------


def _part(name: str) -> str:
    """Which file a packet goes to. Decided by its name alone, so adding
    packets never moves one from test into train."""

    spot = int(hashlib.sha256(name.encode()).hexdigest()[:8], 16) % 100
    return "test" if spot < 10 else "valid" if spot < 15 else "train"


def build(
    summaries: list[Path],
    printed: Path,
    *,
    notes: int = 1200,
    per_patient: int = 4,
    test_most: int = 400,
    seed: int = SEED,
    samples: bool = True,
    histories: int = 0,
) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {"train": [], "valid": [], "test": []}
    for xml in summaries:
        rng = random.Random(f"{seed}:{xml.name}")  # noqa: S311 - not for security
        out[_part(xml.name)].extend(patient_examples(xml, printed, rng, most=per_patient))
    for index in range(notes):
        rng = random.Random(f"{seed}:note:{index}")  # noqa: S311
        out[_part(f"note-{index}")].extend(note_examples(index, rng))
    for index in range(histories):
        rng = random.Random(f"{seed}:history:{index}")  # noqa: S311
        out[_part(f"history-{index}")].extend(history_examples(index, rng))
    # A test set larger than this adds scoring time and tells nothing new.
    kept: list[dict] = []
    for name in SETS:
        mine = [row for row in out["test"] if row["set"] == name]
        random.Random(f"{seed}:test:{name}").shuffle(mine)  # noqa: S311
        kept.extend(mine[:test_most])
    out["test"] = kept
    if samples:
        out["test"].extend(sample_examples(random.Random(f"{seed}:samples")))  # noqa: S311
    for name in ("train", "valid"):
        random.Random(f"{seed}:{name}").shuffle(out[name])  # noqa: S311
    return out


def write(parts: dict[str, list[dict]], folder: Path) -> dict[str, Any]:
    """The three files, gzipped, and a manifest with counts and hashes."""

    folder.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, Any] = {"version": VERSION, "seed": SEED, "files": {}}
    for name, rows in parts.items():
        blob = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows).encode()
        path = folder / f"{name}.jsonl.gz"
        with path.open("wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as packed:
            packed.write(blob)
        counts: dict[str, int] = {}
        for row in rows:
            counts[row["set"]] = counts.get(row["set"], 0) + 1
        manifest["files"][name] = {
            "examples": len(rows),
            "by_set": counts,
            "not_found": sum(1 for row in rows if row["expect"]["not_found"]),
            "sha256": hashlib.sha256(blob).hexdigest(),
        }
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest
