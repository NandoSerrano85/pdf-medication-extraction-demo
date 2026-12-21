"""Published sources for the question box: what a drug's label says.

The packet answers "what is this patient on". It does not answer "what is
the most the label allows" or "does the label warn about this pair". For
those the question box can look in a small library of published sources,
kept apart from the packet in every way a reader can see:

* the person chooses which to ask, the packet or the published sources;
* a published answer is headed as such and says it is not about the patient;
* every passage shown carries its source, its date and a link to the same
  text at the publisher, so it can be checked.

The library is files under ``data/library/``, one document a line: FDA drug
labels (public domain, built by ``scripts/build_library.py``) and a short
list of papers and guidelines from PubMed Central whose own license allows
reuse (``scripts/build_library_papers.py``). A document says which drugs and
topics it is about, and the lookup only reads documents about a drug or
topic the question names: a brand, a generic, a drug class when a drug of
that class is on this packet, or a paper's topic word such as "opioid".
That keeps the lookup small enough for the demo's one processor and keeps a
label for the wrong drug out.

Nothing here is medical advice and nothing changes the packet.
"""

from __future__ import annotations

import gzip
import json
import os
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from medextract import assistant
from medextract.dictionary import dictionary
from medextract.models import Extraction
from medextract.paths import repo_root

LIBRARY_ENV = "MEDEXTRACT_LIBRARY_DIR"
NOT_FOUND = "Not found in the published sources."
# Passages ranked by their words that go on to be ranked by meaning. The
# embedding service has one small processor: 24 passages take about a second.
SHORTLIST = 24
# Documents read for one question. A drug with two labels and a question
# naming three drugs is six.
MOST_DOCUMENTS = 8

# Words in a question that point at a section of a label. A label says
# "geriatric" where a person asks about "older adults", so passages of the
# section asked about are always among those ranked by meaning.
_SECTION_WORDS = {
    "Boxed warning": "boxed box black",
    "Dosage and administration": "dose dosage dosing maximum max most highest starting start "
    "titrate taper much often frequency",
    "Contraindications": "contraindicated contraindication avoid never",
    "Drug interactions": "interact interaction interacts together combine combined with",
    "Geriatric use": "older elderly geriatric senior aged age",
    "Overdosage": "overdose overdosage",
    "Indications and usage": "for used use indication indicated treat treats approved",
}
# Passages of a section asked about that join the shortlist, at most.
_FROM_SECTION = 8

SYSTEM_PROMPT = (
    "You answer questions from published drug references in a software demo. "
    "Use only the numbered passages you are given. Each one says which "
    "published source it is from. "
    "Answer in one to three short sentences. "
    "After each fact, put the number of the passage it came from in square "
    "brackets, like [2]. "
    "Copy doses, numbers and drug names exactly as the passage writes them. "
    "A line that starts with 'Drug class note:' comes from the app's own drug "
    "class list. Use it only to tell which drug belongs to a class. "
    f"If the passages do not answer the question, reply exactly: {NOT_FOUND} "
    "Say what the source says. Do not say what a patient should do, and do "
    "not add anything the passages do not say."
)

_WORD = re.compile(r"[a-z0-9]+")
_SAYS_NOTHING = re.compile(
    r"^(the )?(provided |given )?(passages?|sources?) (do|does) not "
    r"(contain|provide|mention|include|say|address|answer)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Document:
    id: str
    kind: str
    title: str
    publisher: str
    dated: str
    url: str
    license: str
    drugs: tuple[str, ...]
    sections: tuple[tuple[str, str], ...]
    # Words that bring the document into a question without a drug being
    # named: a guideline on opioids answers "opioid".
    topics: tuple[str, ...] = ()


@dataclass(frozen=True)
class Published:
    """One passage of a published document, as sent to the model."""

    document: Document = field(compare=False)
    heading: str
    text: str
    kind: str = "published"
    page: None = None
    medication_id: None = None

    @property
    def where(self) -> str:
        return f"{self.document.title}, {self.heading}"


def library_dir() -> Path:
    set_to = os.environ.get(LIBRARY_ENV, "").strip()
    return Path(set_to) if set_to else repo_root() / "data" / "library"


@lru_cache(maxsize=2)
def _load(folder: str) -> tuple[Document, ...]:
    found = []
    for path in sorted(Path(folder).glob("*.jsonl.gz")):
        with gzip.open(path, "rt", encoding="utf-8") as lines:
            for line in lines:
                if not line.strip():
                    continue
                row = json.loads(line)
                # A document without a link or a license cannot be checked
                # or shown to be free to use, so it is not offered.
                if not str(row.get("url", "")).startswith("https://") or not row.get("license"):
                    continue
                found.append(
                    Document(
                        id=row["id"],
                        kind=row.get("kind", "document"),
                        title=row["title"],
                        publisher=row.get("publisher", ""),
                        dated=row.get("dated", ""),
                        url=row["url"],
                        license=row["license"],
                        drugs=tuple(drug.lower() for drug in row.get("drugs") or ()),
                        sections=tuple(
                            (part["heading"], part["text"]) for part in row.get("sections") or ()
                        ),
                        topics=tuple(str(topic).lower() for topic in row.get("topics") or ()),
                    )
                )
    return tuple(found)


def documents() -> tuple[Document, ...]:
    return _load(str(library_dir()))


@lru_cache(maxsize=2)
def _by_drug(folder: str) -> dict[str, tuple[Document, ...]]:
    index: dict[str, list[Document]] = {}
    for document in _load(folder):
        for drug in document.drugs:
            index.setdefault(drug, []).append(document)
    return {drug: tuple(found) for drug, found in index.items()}


def summary() -> dict:
    """What the library holds, for the screen."""

    found = documents()
    kinds: dict[str, int] = {}
    for document in found:
        kinds[document.kind] = kinds.get(document.kind, 0) + 1
    return {
        "documents": len(found),
        "labels": kinds.get("label", 0),
        "papers": len(found) - kinds.get("label", 0),
        "drugs": len(
            {drug for document in found if document.kind == "label" for drug in document.drugs}
        ),
    }


def drugs_asked(question: str, extraction: Extraction | None = None) -> list[str]:
    """The generic names a question is about: a generic, a brand (as its
    ingredients), or a drug class, which means the drugs of that class this
    packet names. A class is never opened to every drug in it: "what do
    beta blockers interact with" on a packet with metoprolol reads the
    metoprolol label, not ten labels."""

    words = _WORD.findall(question.lower())
    spaced = " " + " ".join(words) + " "
    book = dictionary()
    held = _by_drug(str(library_dir()))
    asked: list[str] = []
    for brand, generics in book.brands.items():
        if f" {' '.join(_WORD.findall(brand))} " in spaced:
            asked.extend(generics)
    for generic in held:
        if f" {' '.join(_WORD.findall(generic))} " in spaced:
            asked.append(generic)
    classes = assistant.classes_asked(question)
    if classes and extraction is not None:
        on_packet: set[str] = set()
        for item in assistant.passages(extraction):
            on_packet.update(_WORD.findall(item.text.lower()))
        for _name, members in classes:
            asked.extend(drug for drug in members if set(drug.split()) <= on_packet)
    return [drug for drug in dict.fromkeys(asked) if drug in held]


@lru_cache(maxsize=256)
def _cut(document_id: str, folder: str) -> tuple[Published, ...]:
    document = next(item for item in _load(folder) if item.id == document_id)
    out = []
    for heading, text in document.sections:
        words = text.split()
        step = assistant.PASSAGE_WORDS
        for start in range(0, len(words), step):
            # A little of the passage before, so a sentence cut in two can
            # still be read.
            piece = " ".join(words[max(0, start - 10) : start + step])
            out.append(Published(document=document, heading=heading, text=piece))
    return tuple(out)


def documents_asked(question: str, drugs: list[str]) -> list[Document]:
    """The documents a question reads: those about a drug it names, labels
    first, then papers and guidelines whose topic it names."""

    folder = str(library_dir())
    held = _by_drug(folder)
    spaced = " " + " ".join(_WORD.findall(question.lower())) + " "
    about_drug = [document for drug in drugs for document in held.get(drug, ())]
    on_topic = [
        document
        for document in _load(folder)
        if any(f" {' '.join(_WORD.findall(topic))} " in spaced for topic in document.topics)
    ]
    ordered = [
        *(document for document in about_drug if document.kind == "label"),
        *(document for document in about_drug if document.kind != "label"),
        *on_topic,
    ]
    return list(dict.fromkeys(ordered))[:MOST_DOCUMENTS]


def passages(drugs: list[str], question: str = "") -> list[Published]:
    folder = str(library_dir())
    return [
        item for document in documents_asked(question, drugs) for item in _cut(document.id, folder)
    ]


def retrieve(question: str, found: list[Published]) -> tuple[list[Published], str, list[str]]:
    """The best passages for a question, how they were found, and notes."""

    by_words = [item for item, _score in assistant.retrieve(question, found, limit=SHORTLIST)]
    asked = set(_WORD.findall(question.lower()))
    pointed = [heading for heading, words in _SECTION_WORDS.items() if asked & set(words.split())]
    for heading in pointed:
        extra = [item for item in found if item.heading == heading and item not in by_words]
        by_words.extend(extra[:_FROM_SECTION])
    if not by_words:
        return [], "words", []
    if not assistant.embed_url():
        return by_words[: assistant.TOP_PASSAGES], "words", []
    try:
        ranked = assistant.retrieve_combined(question, by_words)
    except assistant.AssistantFailed:
        return (
            by_words[: assistant.TOP_PASSAGES],
            "words",
            [
                "The lookup by meaning was not available, so passages were matched by "
                "their words only. A reworded question may have missed its passage."
            ],
        )
    return [item for item, _score in ranked], "words and meaning", []


def _nothing(note: str, lookup: str = "words", notes: list[str] | None = None) -> dict:
    return {
        "scope": "published",
        "answer": NOT_FOUND,
        "found": False,
        "asked_model": False,
        "sources": [],
        "notes": [*(notes or []), note],
        "lookup": lookup,
        "model": assistant.model_name(),
        "seconds": 0.0,
        "tokens": None,
    }


def ask(extraction: Extraction, question: str) -> dict:
    """Answer one question from the published sources, never from the packet."""

    if not assistant.enabled():
        raise assistant.AssistantOff("No model service is set up.")
    question = " ".join(question.split())[: assistant.MAX_QUESTION]
    if not documents():
        return _nothing("No published sources are loaded.")
    drugs = drugs_asked(question, extraction)
    found = passages(drugs, question)
    if not found:
        return _nothing(
            "Published sources are looked up by medication. Name a medication in the "
            "question, by its generic or brand name."
        )
    chosen, lookup, lookup_notes = retrieve(question, found)
    if not chosen:
        return _nothing(
            "The published sources read do not match the question.", lookup, lookup_notes
        )
    sources = [
        {
            "number": number,
            "page": None,
            "text": item.text,
            "line": None,
            "kind": "published",
            "medication_id": None,
            "used": False,
            "title": item.document.title,
            "document_kind": item.document.kind,
            "heading": item.heading,
            "publisher": item.document.publisher,
            "dated": item.document.dated,
            "url": item.document.url,
            "license": item.document.license,
        }
        for number, item in enumerate(chosen, start=1)
    ]
    answer, cited, notes, seconds, tokens = assistant.answer_from(
        question, chosen, system=SYSTEM_PROMPT, not_found=NOT_FOUND, go_by="the source"
    )
    if _SAYS_NOTHING.search(answer):
        # A small model often says this in its own words.
        answer, cited, notes = NOT_FOUND, [], []
    for source in sources:
        source["used"] = source["number"] in cited
    return {
        "scope": "published",
        "answer": answer,
        "found": answer != NOT_FOUND,
        "asked_model": True,
        "sources": sources,
        "notes": [*lookup_notes, *notes],
        "lookup": lookup,
        "model": assistant.model_name(),
        "seconds": seconds,
        "tokens": tokens,
    }
