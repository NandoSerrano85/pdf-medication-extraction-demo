"""Questions for tuning and testing the lookup by meaning: the small
embedding model that finds the passage when a question does not name the
drug ("What is she taking for her blood pressure?").

Each question comes with the passages of its packet, cut exactly as the app
cuts them, and the places of the passages that answer it. The answer is
known without anyone reading, because every packet is made up:

* **patients** and **notes** and **histories**: the same made-up packets as
  ``medextract.tuning`` builds for the answering model.
* What a drug is for comes from its FDA label ("Indications and usage", in
  ``data/library``, public domain), not from a list written here. Only the
  words people use for each condition are written here (``CONDITIONS``).

Kinds of question:

* ``condition``: what the patient takes for a condition, in plain or
  clinical words. The answer is every passage naming a drug whose label is
  for that condition.
* ``class``: a drug class from ``config/drug_classes.yaml`` ("Which beta
  blocker?"). That list is hand-written; the word lookup already uses it.
* ``name``: the drug by name, so tuning can be seen not to lose what the
  word lookup and the model already get right.

Packets are split into train, valid and test by name, as for the answering
model. Some conditions are never trained on (``HELD_BACK``): the test reports
them apart, as the honest measure of wording the model has not seen.
No real patient record is used, and none may be added here.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import random
import re
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from medextract import assistant, library, tuning

VERSION = 1
SEED = 20261220


@dataclass(frozen=True)
class Condition:
    key: str
    # What the label's "Indications and usage" says when the drug is for it.
    label: str
    # How a person asking may name it. Plain words first.
    words: tuple[str, ...]


CONDITIONS: tuple[Condition, ...] = (
    Condition(
        "hypertension",
        r"(?<!pulmonary arterial )(?<!ocular )(?<!intracranial )hypertension",
        ("high blood pressure", "blood pressure", "hypertension", "her pressure"),
    ),
    Condition("heart_failure", r"heart failure", ("heart failure", "a weak heart", "CHF")),
    Condition("angina", r"angina", ("chest pain", "angina", "chest pain from the heart")),
    Condition(
        "cholesterol",
        r"hyperlipidemia|hypercholesterolemia|ldl-c|dyslipidemia",
        ("cholesterol", "high cholesterol", "lipids"),
    ),
    Condition(
        "diabetes",
        r"diabetes mellitus|glycemic control",
        ("diabetes", "blood sugar", "sugar", "high sugar"),
    ),
    Condition("pain", r"\bpain\b", ("pain", "aches", "the pain", "her back pain")),
    Condition("fever", r"(?<!hay )\bfever", ("fever", "a temperature")),
    Condition(
        "infection",
        r"infections? (?:caused by|due to)|bacterial infections?|"
        r"susceptible (?:strains|bacteria|isolates)",
        ("an infection", "the infection", "bacteria", "a bacterial infection"),
    ),
    Condition(
        "contraception",
        r"prevention of pregnancy|prevent pregnancy|contracepti",
        ("birth control", "contraception", "preventing pregnancy"),
    ),
    Condition(
        "allergy",
        r"allergic rhinitis|urticaria|hay fever|allergic conditions",
        ("allergies", "hay fever", "hives", "itching"),
    ),
    Condition("asthma", r"asthma|bronchospasm", ("asthma", "wheezing", "breathing problems")),
    Condition("copd", r"chronic obstructive pulmonary", ("COPD", "emphysema", "her lungs")),
    Condition(
        "clots",
        r"thrombo|embolism|stroke",
        ("preventing clots", "clots", "stroke prevention", "thinning the blood"),
    ),
    Condition("osteoporosis", r"osteoporosis", ("osteoporosis", "her bones", "thin bones")),
    Condition("anemia", r"anemia|iron deficiency", ("anemia", "low iron", "low blood count")),
    Condition("depression", r"depressi", ("depression", "mood", "feeling down")),
    Condition("anxiety", r"anxiety", ("anxiety", "nerves", "worry")),
    Condition("sleep", r"insomnia", ("sleep", "insomnia", "trouble sleeping")),
    Condition("seizures", r"seizure|epilep", ("seizures", "epilepsy", "fits")),
    Condition(
        "reflux",
        r"gastroesophageal reflux|gerd|erosive esophagitis|heartburn",
        ("heartburn", "reflux", "stomach acid", "acid reflux"),
    ),
    Condition("thyroid", r"hypothyroidism", ("thyroid", "an underactive thyroid")),
    Condition("nausea", r"nausea|vomiting", ("nausea", "throwing up", "an upset stomach")),
    Condition("dementia", r"dementia|alzheimer", ("memory loss", "dementia", "Alzheimer's")),
    Condition(
        "anaphylaxis",
        r"anaphyla",
        ("a severe allergic reaction", "anaphylaxis", "bee stings"),
    ),
    Condition("cough", r"\bcough", ("cough", "a cold", "coughing")),
    Condition(
        "bladder",
        r"overactive bladder|urinary tract infection|urinary incontinence",
        ("bladder problems", "a UTI", "leaking urine"),
    ),
    Condition("gout", r"\bgout", ("gout", "high uric acid")),
    Condition(
        "arthritis",
        r"rheumatoid arthritis|osteoarthritis",
        ("arthritis", "joint pain", "stiff joints"),
    ),
    Condition("edema", r"edema", ("swelling", "fluid retention", "swollen legs")),
    Condition("teeth", r"caries|cavit", ("teeth", "cavities", "tooth decay")),
    Condition("spasm", r"muscle spasm|musculoskeletal conditions", ("muscle spasms", "spasms")),
    Condition("migraine", r"migraine", ("migraines", "headaches")),
    Condition("parkinson", r"parkinson", ("Parkinson's", "tremor")),
    Condition(
        "psychosis",
        r"schizophreni|bipolar",
        ("schizophrenia", "bipolar disorder", "hearing voices"),
    ),
    Condition(
        "adhd", r"attention deficit|adhd", ("ADHD", "attention problems", "trouble focusing")
    ),
    Condition("smoking", r"smoking cessation", ("quitting smoking", "nicotine cravings")),
)

# Never trained on, only tested: a fixed choice of about a quarter, spread
# over common and rare. Chosen before any score was seen.
HELD_BACK = frozenset(
    {"angina", "anemia", "reflux", "gout", "migraine", "anxiety", "teeth", "copd"}
)

ASK = (
    "What is the patient taking for {w}?",
    "Which medication is for {w}?",
    "Is anything prescribed for {w}?",
    "What is the dose of the medicine for {w}?",
    "What does she take for {w}?",
    "When was the medication for {w} started?",
    "How often does he take the medicine for {w}?",
)
ASK_CLASS = (
    "Which {w} is the patient on?",
    "What {w} is listed and at what dose?",
    "Is there a {w} on the list?",
)
SETS = ("patients", "notes", "histories", "samples")


# --- what a drug is for -------------------------------------------------------


@lru_cache(maxsize=1)
def _patterns() -> tuple[tuple[str, re.Pattern[str]], ...]:
    return tuple((item.key, re.compile(item.label, re.IGNORECASE)) for item in CONDITIONS)


@lru_cache(maxsize=4096)
def treats(drug: str) -> frozenset[str]:
    """The conditions a drug's FDA label names in "Indications and usage".
    Empty when the library has no label for it."""

    held = library._by_drug(str(library.library_dir()))
    name = drug.lower().strip()
    name = _ALIASES.get(name, name)
    words = name.split()
    tries = [name, " ".join(words[:2]), words[0] if words else ""]
    documents = next((held[t] for t in tries if t and t in held), ())
    body = " ".join(
        text
        for document in documents
        if document.kind == "label"
        for heading, text in document.sections
        if heading.lower().startswith("indications")
    )
    # Only sentences that say what the drug is for. A blood pressure label
    # goes on about strokes, cholesterol and smoking as background.
    said = " ".join(
        sentence for sentence in re.split(r"(?<=[.;])\s+", body) if _FOR.search(sentence)
    )
    # "Reduces the risk of a stroke in adults with diabetes" does not make a
    # statin a diabetes medicine: who the patients are is not what it is for.
    said = _WHO_WITH.sub(" ", said)
    return frozenset(key for key, pattern in _patterns() if pattern.search(said))


_FOR = re.compile(
    r"indicated|treatment of|adjunct|used (?:to|for|in)|relie(?:f|ves?)|management of|"
    r"\buses?\b|prevent",
    re.IGNORECASE,
)
_WHO_WITH = re.compile(
    r"\b(?:patients|adults|children|those|people|women|men|subjects)\s+"
    r"(?:who have|with)\b[^.;:()]*",
    re.IGNORECASE,
)
# Names the reader writes that the labels file under another name.
_ALIASES = {"alendronic acid": "alendronate"}


def _classes() -> list[tuple[str, tuple[str, ...]]]:
    return [(names[0], members) for names, members in assistant.drug_classes()]


# --- questions ----------------------------------------------------------------


def _names_drug(text: str, drug: str) -> bool:
    return re.search(rf"\b{re.escape(drug)}\b", text, re.IGNORECASE) is not None


def _drugs(packet: Any) -> list[str]:
    """The drugs the app read from the packet, by the first word of the
    generic name ("metoprolol" for "metoprolol succinate")."""

    out = []
    for medication in packet.medications:
        name = (medication.medication_name.normalized or "").lower().strip()
        if name and len(name.split()[0]) >= 4:
            out.append(name)
    return list(dict.fromkeys(out))


def packet_questions(
    packet_id: str,
    source: str,
    packet: Any,
    rng: random.Random,
    *,
    most: int = 8,
    every: bool = False,
) -> tuple[dict, list[dict]]:
    """One packet's passages and the questions asked of it. With ``every``,
    each condition in each of its wordings, each class and each drug."""

    found = assistant.passages(packet)
    passages = [{"text": item.text, "kind": item.kind, "page": item.page} for item in found]
    drugs = _drugs(packet)

    def answering(names: list[str]) -> list[int]:
        firsts = {name.split()[0] for name in names}
        return [
            place
            for place, item in enumerate(found)
            if item.kind in ("page", "list") and any(_names_drug(item.text, d) for d in firsts)
        ]

    rows: list[dict] = []

    def add(kind: str, key: str, question: str, names: list[str]) -> None:
        places = answering(names)
        if not places:
            return
        rows.append(
            {
                "packet": packet_id,
                "set": source,
                "kind": kind,
                "key": key,
                "question": question,
                "drugs": sorted({name.split()[0] for name in names}),
                "answers": places,
            }
        )

    by_condition: dict[str, list[str]] = {}
    for drug in drugs:
        for key in treats(drug):
            by_condition.setdefault(key, []).append(drug)
    for item in CONDITIONS:
        if item.key in by_condition:
            for word in item.words if every else [rng.choice(item.words)]:
                question = rng.choice(ASK).format(w=word)
                add("condition", item.key, question, by_condition[item.key])
    for name, members in _classes():
        mine = [drug for drug in drugs if drug.split()[0] in members or drug in members]
        if mine and (every or rng.random() < 0.5):
            add("class", name, rng.choice(ASK_CLASS).format(w=name), mine)
    for drug in drugs if every else rng.sample(drugs, min(2, len(drugs))):
        template = rng.choice(tuning.DOSE + tuning.START + tuning.OFTEN)
        add("name", drug.split()[0], template.format(d=drug.split()[0].capitalize()), [drug])
    rng.shuffle(rows)
    return {"id": packet_id, "set": source, "passages": passages}, rows[:most]


def _packets(
    summaries: list[Path], printed: Path, notes: int, histories: int, seed: int, samples: bool
) -> Iterator[tuple[str, str, Any, random.Random]]:
    from medextract.openbench import print_summary
    from medextract.pdftext import read_pdf

    for xml in summaries:
        pdf = printed / f"{xml.stem}.pdf"
        if not pdf.is_file():
            printed.mkdir(parents=True, exist_ok=True)
            print_summary(xml, pdf)
        packet_id = "patient-" + hashlib.sha256(xml.name.encode()).hexdigest()[:12]
        rng = random.Random(f"{seed}:{xml.name}")  # noqa: S311 - not for security
        yield packet_id, "patients", tuning.packet_from_pages(read_pdf(pdf)), rng
    for index in range(notes):
        rng = random.Random(f"{seed}:note:{index}")  # noqa: S311
        pages, _meds = tuning.note_packet(rng)
        yield f"note-{index:05d}", "notes", tuning.packet_from_pages(pages), rng
    for index in range(histories):
        rng = random.Random(f"{seed}:history:{index}")  # noqa: S311
        pages, _meds = tuning.history_packet(rng)
        yield f"history-{index:05d}", "histories", tuning.packet_from_pages(pages), rng
    if samples:
        from medextract.paths import samples_dir
        from medextract.pipeline import extract_pdf

        for pdf in sorted(samples_dir().glob("*.pdf")):
            try:
                packet = extract_pdf(pdf, provider="offline")
            except Exception:  # noqa: BLE001, S112 - a packet this machine cannot read is left out
                continue
            rng = random.Random(f"{seed}:sample:{pdf.stem}")  # noqa: S311
            yield f"sample-{pdf.stem}", "samples", packet, rng


def build(
    summaries: list[Path],
    printed: Path,
    *,
    notes: int = 1200,
    histories: int = 600,
    seed: int = SEED,
    samples: bool = True,
) -> dict[str, Any]:
    """Packets and questions, split by packet. Questions on a condition in
    ``HELD_BACK`` are kept only in the test part. The hand-made sample
    packets are only ever tested on, with every question they give."""

    out: dict[str, Any] = {"packets": [], "train": [], "valid": [], "test": []}
    found = _packets(summaries, printed, notes, histories, seed, samples)
    for packet_id, source, packet, rng in found:
        part = "test" if source == "samples" else tuning._part(packet_id)
        every = source == "samples"
        kept, rows = packet_questions(
            packet_id, source, packet, rng, most=1000 if every else 8, every=every
        )
        if part != "test":
            rows = [r for r in rows if not (r["kind"] == "condition" and r["key"] in HELD_BACK)]
        if not rows:
            continue
        out["packets"].append(kept)
        out[part].extend(rows)
    return out


def write(parts: dict[str, Any], folder: Path) -> dict[str, Any]:
    folder.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, Any] = {
        "version": VERSION,
        "seed": SEED,
        "held_back": sorted(HELD_BACK),
        "files": {},
    }
    for name, rows in parts.items():
        blob = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows).encode()
        path = folder / f"{name}.jsonl.gz"
        with path.open("wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as packed:
            packed.write(blob)
        counts: dict[str, int] = {}
        for row in rows:
            label = row["set"] if name == "packets" else row["kind"]
            counts[label] = counts.get(label, 0) + 1
        manifest["files"][name] = {
            "rows": len(rows),
            "by": counts,
            "sha256": hashlib.sha256(blob).hexdigest(),
        }
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def read(folder: Path) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name in ("packets", "train", "valid", "test"):
        with gzip.open(folder / f"{name}.jsonl.gz", "rt", encoding="utf-8") as lines:
            out[name] = [json.loads(line) for line in lines if line.strip()]
    return out


# --- scoring ------------------------------------------------------------------


def found_at(
    row: dict, passages: list[dict], embed, *, how: str = "combined", limit: int = 4
) -> bool:
    """Whether a passage that answers is among the ``limit`` the app would
    send. ``embed`` turns texts into unit vectors, as the service does."""

    found = [assistant.Passage(page=p["page"], text=p["text"], kind=p["kind"]) for p in passages]
    saved = assistant._embed
    assistant._embed = embed
    assistant._kept.clear()
    try:
        if how == "words":
            ranked = assistant.retrieve(row["question"], found, limit=limit)
        elif how == "meaning":
            ranked = assistant._room_for_pages(
                [
                    pair
                    for pair in assistant.retrieve_by_meaning(row["question"], found)
                    if pair[0].kind != "whole_list"
                ],
                limit,
            )[:limit]
        else:
            ranked = assistant.retrieve_combined(row["question"], found, limit=limit)
    finally:
        assistant._embed = saved
    sent = {id(item) for item, _score in ranked}
    return any(id(found[place]) in sent for place in row["answers"])
