"""A harder test for the question box: about a thousand questions, from
simple to complex and from specific to vague, never trained on.

The training questions (``medextract.tuning``) mostly name the drug and ask
one thing. People ask other ways: by what the drug is for ("anything for
her sugar?"), by its class or brand, two things at once, what changed or was
stopped, which drugs one doctor ordered, or with almost no context. Every
question here still has an answer a program can check, because each packet
is made up (or hand-made with an answer key) and its facts are known:

* **samples**: the hand-made sample packets and their answer keys.
* **notes**, **histories**: new made-up clinic notes and visit histories,
  from seeds the training files never use.
* **patients**: made-up Synthea patients from the held-back part only.

Levels: ``simple`` (the drug by name, one fact), ``standard`` (how often,
start, prescriber, a brand name, a drug that is not there), ``complex`` (the
newest of two orders, what it was before, stopped, two facts at once, one
doctor's orders, how many, a near miss in the same class), ``vague`` (by
condition or class in plain words, what changed, what was stopped).

The passages are the ones the app's lookup sends (by words and, when an
embedding function is given, by meaning too). A question is kept even when
the lookup misses its answer; ``lookup_sent`` says whether it did, so a
miss can be put on the lookup or on the model. A question is only kept when
its answer is written somewhere in the packet.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import random
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from medextract import assistant, lookup_tuning, tuning
from medextract.dictionary import dictionary

VERSION = 1
SEED = 20261221
LEVELS = ("simple", "standard", "complex", "vague")
# How many of each level, at most. About a thousand in all.
QUOTA = {"simple": 220, "standard": 260, "complex": 280, "vague": 260}
# Practice questions for the next tuning run, from other packets.
PRACTICE = {"simple": 1100, "standard": 1500, "complex": 1700, "vague": 1500}
_NUMBER_WORDS = "zero one two three four five six seven eight nine ten eleven twelve".split()


@dataclass
class Med:
    drug: str  # as the packet writes it, capitalized
    dose: list[str] = field(default_factory=list)  # ways the page may write it
    often: str = ""
    start: list[str] = field(default_factory=list)
    who: str = ""
    old_dose: list[str] = field(default_factory=list)  # before a change
    changed: str = ""  # "dose" or "often"
    old_often: str = ""
    stopped: bool = False


@dataclass
class Packet:
    id: str
    set: str
    packet: Any
    meds: list[Med]

    @property
    def text(self) -> str:
        return tuning._flat(" ".join(page.text for page in self.packet.pages))


# --- packets with known facts ---------------------------------------------------


def note_packets(count: int, seed: int = SEED, tag: str = "challenge") -> list[Packet]:
    out = []
    for index in range(count):
        rng = random.Random(f"{seed}:{tag}-note:{index}")  # noqa: S311 - not for security
        pages, raw = tuning.note_packet(rng)
        meds = [
            Med(
                drug=m["drug"],
                dose=tuning._dose_forms(m["dose"]),
                often=m.get("often", ""),
                start=[m["start"]] if m.get("start") else [],
                who=m.get("who", ""),
            )
            for m in raw
        ]
        out.append(
            Packet(f"{tag[0]}note-{index:04d}", "notes", tuning.packet_from_pages(pages), meds)
        )
    return out


def history_packets(count: int, seed: int = SEED, tag: str = "challenge") -> list[Packet]:
    out = []
    for index in range(count):
        rng = random.Random(f"{seed}:{tag}-history:{index}")  # noqa: S311
        pages, raw = tuning.history_packet(rng)
        meds = []
        for m in raw:
            changed = m.get("changed", "")
            meds.append(
                Med(
                    drug=m["drug"],
                    dose=tuning._dose_forms(m["new_dose"] if changed == "dose" else m["dose"]),
                    often=m["new_often"] if changed == "often" else m["often"],
                    start=[m["start"]],
                    old_dose=tuning._dose_forms(m["dose"]) if changed == "dose" else [],
                    old_often=m["often"] if changed == "often" else "",
                    changed=changed,
                    stopped=bool(m.get("stopped")),
                )
            )
        out.append(
            Packet(f"{tag[0]}hist-{index:04d}", "notes", tuning.packet_from_pages(pages), meds)
        )
    return out


def patient_packets(
    summaries: list[Path], printed: Path, most: int, part: str = "test"
) -> list[Packet]:
    """Made-up patients from one part of the split: ``test`` (held back from
    all training) for the test, ``train`` for practice."""

    from medextract.openbench import print_summary, summary_medications
    from medextract.pdftext import read_pdf

    out = []
    for xml in summaries:
        if tuning._part(xml.name) != part:
            continue
        listed = summary_medications(xml)
        meds = []
        for product, starts in sorted(listed.items()):
            match = tuning._SIMPLE_PRODUCT.match(product)
            if not match:
                continue
            days = sorted(day for day in starts if day)
            meds.append(
                Med(
                    drug=match.group(1),
                    dose=tuning._dose_forms(f"{match.group(2)} {match.group(3)}"),
                    start=tuning._date_forms(days[0]) if len(days) == 1 else [],
                )
            )
        if not meds:
            continue
        pdf = printed / f"{xml.stem}.pdf"
        if not pdf.is_file():
            printed.mkdir(parents=True, exist_ok=True)
            print_summary(xml, pdf)
        packet_id = "patient-" + hashlib.sha256(xml.name.encode()).hexdigest()[:12]
        out.append(Packet(packet_id, "patients", tuning.packet_from_pages(read_pdf(pdf)), meds))
        if len(out) >= most:
            break
    return out


def sample_packets() -> list[Packet]:
    from medextract.paths import ground_truth_dir, samples_dir
    from medextract.pipeline import extract_pdf

    out = []
    for pdf in sorted(samples_dir().glob("*.pdf")):
        key = ground_truth_dir() / f"{pdf.stem}.json"
        if not key.is_file():
            continue
        try:
            packet = extract_pdf(pdf, provider="offline")
        except Exception:  # noqa: BLE001, S112 - a packet this machine cannot read is left out
            continue
        meds = [
            Med(
                drug=str(m["medication_name"]).capitalize(),
                dose=tuning._dose_forms(m["dose"]) if m.get("dose") else [],
                often=m.get("frequency") or "",
                start=tuning._date_forms(m["start_date"]) if m.get("start_date") else [],
                who=m.get("prescriber") or "",
            )
            for m in json.loads(key.read_text())["medications"]
        ]
        out.append(Packet(f"sample-{pdf.stem}", "samples", packet, meds))
    return out


# --- questions ------------------------------------------------------------------

# A question before the lookup runs: its words, level, kind, how vague, and
# what a right answer must say. ``all`` is a list of groups; an answer must
# carry one form from every group. ``none`` are forms it must not carry.


def _q(level, kind, question, all_, *, none=(), not_found=False, say=None, every=()):
    """``say`` writes the model answer from each group's fact as a passage
    writes it, with its passage number ("10 mg [2]")."""

    return {
        "level": level,
        "kind": kind,
        "question": question,
        "expect": {"not_found": not_found, "all": [list(g) for g in all_], "none": list(none)},
        "say": say or (lambda facts: "; ".join(facts) + "."),
        # Any one of these is right; the model answer names every one sent.
        "every": list(every),
    }


def _brand(generic: str) -> str | None:
    book = dictionary()
    names = [
        b for b, gs in book.brands.items() if gs == [generic.lower()] or gs == (generic.lower(),)
    ]
    return sorted(names)[0] if names else None


# Label links that read true but would mislead a person asking in plain words:
# a statin "reduces the risk of stroke" but is not a blood thinner, and
# amlodipine's label names heart failure only as a caution.
_NOT_FOR = {
    "amlodipine": {"heart_failure"},
    "atorvastatin": {"angina", "clots"},
    "simvastatin": {"angina", "clots"},
    "rosuvastatin": {"angina", "clots"},
    "pravastatin": {"angina", "clots"},
    "lovastatin": {"angina", "clots"},
    "hydrochlorothiazide": {"heart_failure"},
    "chlorthalidone": {"heart_failure"},
    "lorazepam": {"depression"},
    # Low-dose aspirin in these packets is for the heart, not for a fever.
    "aspirin": {"fever", "pain"},
    "meperidine": {"seizures"},
    "alprazolam": {"depression"},
}
_NAMED_FEVER = re.compile(
    r"\b(?:typhoid|enteric|scarlet|rheumatic|q|yellow|hay|spotted)\s+fever", re.IGNORECASE
)
_RISK = re.compile(r"reduc\w* the risk of[^.;•]*", re.IGNORECASE)


def primary_uses(drug: str) -> frozenset[str]:
    """What a person would call the drug for: conditions its label names in
    sentences of "Indications and usage" that say what it is indicated for
    (or "Uses"), less risk-reduction clauses and the hand-checked exceptions
    above. Narrower than
    ``lookup_tuning.treats``, which reads the whole section."""

    from medextract import library

    held = library._by_drug(str(library.library_dir()))
    name = drug.lower().strip()
    words = name.split()
    tries = [name, " ".join(words[:2]), words[0] if words else ""]
    documents = next((held[t] for t in tries if t and t in held), ())
    found: set[str] = set()
    for document in documents:
        if document.kind != "label":
            continue
        for heading, body in document.sections:
            if not heading.lower().startswith("indications"):
                continue
            said = " ".join(
                sentence
                for sentence in re.split(r"(?<=[.;])\s+", body)
                if re.search(r"indicated|adjunct|\buses?\b|relie", sentence, re.IGNORECASE)
            )
            said = lookup_tuning._WHO_WITH.sub(" ", _RISK.sub(" ", said))
            # An antibiotic for typhoid fever is not a fever medicine.
            said = _NAMED_FEVER.sub(" ", said)
            for key, pattern in lookup_tuning._patterns():
                if pattern.search(said):
                    found.add(key)
    return frozenset(found - _NOT_FOR.get(words[0] if words else "", set()))


def _first(drug: str) -> str:
    return drug.split()[0]


def _words_for(key: str) -> tuple[str, ...]:
    return next(item.words for item in lookup_tuning.CONDITIONS if item.key == key)


_CLASSES = None


def _class_of(drug: str) -> list[str]:
    global _CLASSES
    if _CLASSES is None:
        _CLASSES = [(names, members) for names, members in assistant.drug_classes()]
    low = drug.lower()
    return [names[0] for names, members in _CLASSES if low in members or _first(low) in members]


def questions(p: Packet, rng: random.Random) -> list[dict]:
    """Every question this packet can carry, at every level."""

    out: list[dict] = []
    meds = [m for m in p.meds if m.dose]
    names = {_first(m.drug.lower()) for m in p.meds}
    for m in meds:
        d = m.drug
        current = not m.stopped
        # simple
        if current:
            out.append(
                _q(
                    "simple",
                    "dose",
                    rng.choice(["What is the dose of {d}?", "What dose of {d} is listed?"]).format(
                        d=d
                    ),
                    [m.dose],
                    none=m.old_dose,
                    say=lambda f, d=d: f"The dose of {d} is {f[0]}.",
                )
            )
            out.append(
                _q(
                    "simple",
                    "taking",
                    rng.choice(
                        ["Is the patient taking {d}?", "Is {d} on the medication list?"]
                    ).format(d=d),
                    [[_first(d)]],
                    say=lambda f: (
                        "Yes. " + f[0].replace(" [", " is on the medication list [", 1) + "."
                    ),
                )
            )
        # standard
        if m.often and current and not m.changed:
            out.append(
                _q(
                    "standard",
                    "frequency",
                    rng.choice(
                        ["How often is {d} taken?", "{l} freq?", "How often does she take {l}?"]
                    ).format(d=d, l=d.lower()),
                    [[m.often]],
                    say=lambda f, d=d: f"{d} is taken {f[0]}.",
                )
            )
        if m.start:
            out.append(
                _q(
                    "standard",
                    "start",
                    rng.choice(
                        ["When was {d} started?", "{l} start date?", "When did she begin {l}?"]
                    ).format(d=d, l=d.lower()),
                    [m.start],
                    say=lambda f, d=d: f"{d} was started on {f[0]}.",
                )
            )
        if m.who:
            out.append(
                _q(
                    "standard",
                    "prescriber",
                    rng.choice(["Who prescribed {d}?", "Which doctor ordered the {l}?"]).format(
                        d=d, l=d.lower()
                    ),
                    [[m.who]],
                    say=lambda f, d=d: f"{d} was prescribed by {f[0]}.",
                )
            )
        brand = _brand(_first(d))
        if brand and current and brand.lower() not in p.text:
            out.append(
                _q(
                    "standard",
                    "brand",
                    rng.choice(
                        ["What dose of {b} is she on?", "How much {b} does he take?"]
                    ).format(b=brand.title()),
                    [m.dose],
                    none=m.old_dose,
                    say=lambda f, d=d, b=brand: f"{b.title()} is {d}. The dose is {f[0]}.",
                )
            )
        # complex
        if m.changed == "dose":
            out.append(
                _q(
                    "complex",
                    "current_dose",
                    rng.choice(
                        [
                            "What is the current dose of {d}?",
                            "The {l} dose was changed. What is it now?",
                            "What dose of {l} should she be taking today?",
                        ]
                    ).format(d=d, l=d.lower()),
                    [m.dose],
                    none=m.old_dose,
                    say=lambda f, d=d: f"The newest dose of {d} is {f[0]}.",
                )
            )
            out.append(
                _q(
                    "complex",
                    "earlier_dose",
                    rng.choice(
                        [
                            "What was the {l} dose before it was changed?",
                            "What dose of {d} was she on at the first visit?",
                        ]
                    ).format(d=d, l=d.lower()),
                    [m.old_dose],
                    say=lambda f, d=d: f"Before the change, {d} was {f[0]}.",
                )
            )
        if m.changed == "often":
            out.append(
                _q(
                    "complex",
                    "current_frequency",
                    rng.choice(
                        ["How often is {d} taken now?", "What is the newest schedule for {l}?"]
                    ).format(d=d, l=d.lower()),
                    [[m.often]],
                    say=lambda f, d=d: f"{d} is now taken {f[0]}.",
                )
            )
        if m.stopped:
            out.append(
                _q(
                    "complex",
                    "stopped",
                    rng.choice(["Is she still on {l}?", "Is the patient still taking {d}?"]).format(
                        d=d, l=d.lower()
                    ),
                    [["stopped", "discontinued", "d/c", "no longer"]],
                    say=lambda f, d=d: f"No. {d} was {f[0][:1].lower() + f[0][1:]}.",
                )
            )
        if m.often and current and not m.changed:
            out.append(
                _q(
                    "complex",
                    "dose_and_frequency",
                    rng.choice(
                        [
                            "What dose of {d} is she on and how often?",
                            "Give the {l} dose and schedule.",
                        ]
                    ).format(d=d, l=d.lower()),
                    [m.dose, [m.often]],
                    say=lambda f, d=d: f"{d} {f[0]}, taken {f[1]}.",
                )
            )
        for name in _class_of(d)[:1]:
            sibling = next(
                (
                    member
                    for names_, members in assistant.drug_classes()
                    if names_[0] == name
                    for member in members
                    if member not in names and member not in p.text
                ),
                None,
            )
            if sibling:
                out.append(
                    _q(
                        "complex",
                        "near_miss",
                        rng.choice(
                            ["Is the patient taking {s}?", "What dose of {s} is she on?"]
                        ).format(s=sibling.capitalize()),
                        [],
                        not_found=True,
                    )
                )
        # vague: by class, in the words people use
        current_in_class = []
        for name in _class_of(d):
            current_in_class = [o for o in p.meds if not o.stopped and name in _class_of(o.drug)]
            if len(current_in_class) == 1 and current:
                out.append(
                    _q(
                        "vague",
                        "class_dose",
                        rng.choice(
                            [
                                "What dose is her {c}?",
                                "How much of the {c} does he take?",
                                "{c} dose?",
                            ]
                        ).format(c=name),
                        [m.dose],
                        none=m.old_dose,
                        say=lambda f, d=d, c=name: f"The {c} is {d}, {f[0]}.",
                    )
                )
                break
    # standard: a drug that is not in the packet at all
    missing = tuning._absent(rng, [page.text for page in p.packet.pages])
    if missing:
        out.append(
            _q(
                "standard",
                "absent",
                rng.choice(tuning.TAKING + tuning.DOSE).format(d=missing),
                [],
                not_found=True,
            )
        )
    # complex: one doctor's orders
    doctors: dict[str, list[Med]] = {}
    for m in p.meds:
        if m.who:
            doctors.setdefault(m.who, []).append(m)
    if len(doctors) >= 2:
        who, theirs = rng.choice(sorted(doctors.items()))
        if len(theirs) <= 4:
            out.append(
                _q(
                    "complex",
                    "by_prescriber",
                    rng.choice(
                        [
                            "Which medications did {w} prescribe?",
                            "What did {w} order for this patient?",
                        ]
                    ).format(w=who),
                    [[_first(m.drug)] for m in theirs],
                    say=lambda f: "They ordered " + ", ".join(f) + ".",
                )
            )
    # complex: how many
    whole = [item for item in assistant.passages(p.packet) if item.kind == "whole_list"]
    if whole:
        listed = whole[0].text.split(": ", 1)[1].rstrip(".").split("; ")
        n = len(listed)
        if 1 <= n <= 12:
            out.append(
                _q(
                    "complex",
                    "count",
                    rng.choice(
                        [
                            "How many medications are on the list?",
                            "How many different medicines is the patient on?",
                        ]
                    ),
                    [[str(n), _NUMBER_WORDS[n]]],
                    say=lambda f: "The list has " + f[0].replace(" [", " medications [", 1) + ".",
                )
            )
    # vague: what changed, what was stopped
    changed = [m for m in p.meds if m.changed == "dose"]
    if changed:
        out.append(
            _q(
                "vague",
                "what_changed",
                rng.choice(
                    [
                        "Which medication doses were changed at the follow-up?",
                        "Did any doses change?",
                        "What got adjusted at the last visit?",
                    ]
                ),
                [[_first(m.drug)] for m in changed],
                say=lambda f: "The dose was changed for " + ", ".join(f) + ".",
            )
        )
    stopped = [m for m in p.meds if m.stopped]
    if stopped:
        out.append(
            _q(
                "vague",
                "what_stopped",
                rng.choice(
                    [
                        "Was anything stopped?",
                        "Which medicine was discontinued?",
                        "What did they take her off?",
                    ]
                ),
                [[_first(m.drug)] for m in stopped],
                say=lambda f: "Yes. Stopped: " + ", ".join(f) + ".",
            )
        )
    # vague: by what the drug is for
    by_condition: dict[str, list[Med]] = {}
    for m in p.meds:
        if m.stopped:
            continue
        for key in primary_uses(m.drug.lower()):
            by_condition.setdefault(key, []).append(m)
    for key, theirs in sorted(by_condition.items()):
        # Two products of one drug (two strengths of acetaminophen) are one answer.
        theirs = list({_first(m.drug.lower()): m for m in theirs}.values())
        word = rng.choice(_words_for(key))
        if len(theirs) == 1 and theirs[0].dose:
            m = theirs[0]
            question = rng.choice(
                [
                    "What dose is she on for {w}?",
                    "How much of the medicine for {w} does he take?",
                    "Her pill for {w}, what strength?",
                ]
            ).format(w=word)
            out.append(
                _q(
                    "vague",
                    "condition_dose",
                    question,
                    [m.dose],
                    none=m.old_dose,
                    say=lambda f, d=m.drug: f"{d}, {f[0]}.",
                )
            )
        else:
            question = rng.choice(
                [
                    "What is she taking for {w}?",
                    "Anything for {w}?",
                    "{W} meds?",
                    "Is he on something for {w}?",
                ]
            ).format(w=word, W=word[:1].upper() + word[1:])
            out.append(
                _q(
                    "vague",
                    "condition",
                    question,
                    [[_first(m.drug) for m in theirs]],
                    say=lambda f: "For that: " + ", ".join(f) + ".",
                    every=[_first(m.drug) for m in theirs],
                )
            )
    return out


# --- passages and the finished rows -------------------------------------------------


def _on_page(p: Packet, expect: dict) -> bool:
    """Every group of a fact is written in the packet, and its drug too."""

    text = p.text
    return all(any(tuning._flat(f) in text for f in group) for group in expect["all"])


def _written(chosen: list, form: str) -> tuple[int, str] | None:
    """The first passage sent that writes ``form``, and how it writes it."""

    want = tuning._flat(form)
    for number, item in enumerate(chosen, start=1):
        flat = " ".join(item.text.split())
        at = flat.lower().find(want)
        if at >= 0:
            return number, flat[at : at + len(want)]
    return None


def finish(
    p: Packet,
    item: dict,
    embed: Callable[[list[str]], list[list[float]]] | None,
    number: int,
    *,
    practice: bool = False,
) -> dict | None:
    """The question as the app would send it, with what a right answer says.
    For practice, only questions whose answer the lookup sent are kept, so
    every model answer to learn from can be checked against its passages."""

    expect = dict(item["expect"])
    if not expect["not_found"] and not _on_page(p, expect):
        return None
    found = assistant.passages(p.packet)
    question = item["question"]
    if embed is not None:
        saved = assistant._embed
        assistant._embed = embed
        try:
            chosen = [x for x, _s in assistant.retrieve_combined(question, found)]
        finally:
            assistant._embed = saved
        lookup = "words and meaning"
    else:
        chosen = [x for x, _s in assistant.retrieve(question, found)]
        lookup = "words"
    if not chosen:
        # The app then says not found itself and never asks the model.
        return None
    if expect["not_found"]:
        sent_text = tuning._flat(" ".join(x.text for x in chosen))
        if expect["all"] or any(tuning._flat(f) in sent_text for f in expect["none"]):
            return None
        answer, cite, lookup_sent = assistant.NOT_FOUND, None, True
    else:
        places = []
        for group in expect["all"]:
            place = next((w for w in (_written(chosen, f) for f in group) if w), None)
            places.append(place)
        lookup_sent = all(places)
        if not lookup_sent and practice:
            return None
        if lookup_sent:
            facts = [f"{text} [{n}]" for n, text in places]
            if item.get("every"):
                seen = [_written(chosen, drug) for drug in item["every"]]
                facts = [f"{text} [{n}]" for n, text in (w for w in seen if w)]
            answer = item["say"](facts)
            cite = places[0][0]
        else:
            answer = item["say"]([group[0] for group in expect["all"]])
            cite = next((place[0] for place in places if place), None)
    expect["cite"] = cite
    return {
        "id": f"{p.id}:c{number}",
        "set": p.set,
        "level": item["level"],
        "kind": item["kind"],
        "lookup": lookup,
        "lookup_sent": lookup_sent,
        "messages": [
            {"role": "system", "content": assistant.SYSTEM_PROMPT},
            {"role": "user", "content": assistant.build_prompt(question, chosen)},
            {"role": "assistant", "content": answer},
        ],
        "expect": expect,
    }


def build(
    packets: list[Packet],
    *,
    embed: Callable[[list[str]], list[list[float]]] | None = None,
    seed: int = SEED,
    quota: dict[str, int] | None = None,
    practice: bool = False,
) -> list[dict]:
    """The questions, each level filled up to its quota with as many kinds as
    it has, in a fixed order for a given seed."""

    quota = quota or QUOTA
    rng = random.Random(f"{seed}:questions")  # noqa: S311
    pool: dict[tuple[str, str], list[tuple[Packet, dict]]] = {}
    for p in packets:
        for item in questions(p, random.Random(f"{seed}:{p.id}")):  # noqa: S311
            pool.setdefault((item["level"], item["kind"]), []).append((p, item))
    out: list[dict] = []
    for level in LEVELS:
        kinds = sorted(k for lv, k in pool if lv == level)
        for k in kinds:
            # Each set in turn (hand-made samples, made-up patients, made-up
            # notes), so the many generated notes do not crowd out the
            # packets that look most like real ones.
            by_set: dict[str, list] = {}
            for entry in pool[(level, k)]:
                by_set.setdefault(entry[0].set, []).append(entry)
            turns = []
            for name in sorted(by_set):
                rng.shuffle(by_set[name])
            while any(by_set.values()):
                for name in ("samples", "patients", "notes"):
                    if by_set.get(name):
                        turns.append(by_set[name].pop())
            pool[(level, k)] = turns[::-1]
        kept: list[dict] = []
        # Round robin over kinds, so a common kind does not crowd out a rare one.
        while len(kept) < quota[level] and any(pool[(level, k)] for k in kinds):
            for k in kinds:
                if len(kept) >= quota[level] or not pool[(level, k)]:
                    continue
                p, item = pool[(level, k)].pop()
                row = finish(p, item, embed, len(out) + len(kept), practice=practice)
                if row:
                    kept.append(row)
        out.extend(kept)
    return out


def write(rows: list[dict], folder: Path) -> dict:
    """``test.jsonl.gz`` (read by ``scripts/tune_model.py --examples``) and a
    manifest with counts."""

    folder.mkdir(parents=True, exist_ok=True)
    blob = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows).encode()
    with (
        (folder / "test.jsonl.gz").open("wb") as raw,
        gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as packed,
    ):
        packed.write(blob)
    counts: dict[str, dict[str, int]] = {}
    for row in rows:
        counts.setdefault(row["level"], {})
        counts[row["level"]][row["kind"]] = counts[row["level"]].get(row["kind"], 0) + 1
    manifest = {
        "version": VERSION,
        "seed": SEED,
        "questions": len(rows),
        "lookup_sent": sum(row["lookup_sent"] for row in rows),
        "by_level": counts,
        "by_set": {s: sum(r["set"] == s for r in rows) for s in sorted({r["set"] for r in rows})},
        "sha256": hashlib.sha256(blob).hexdigest(),
    }
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def write_practice(rows: list[dict], folder: Path) -> dict:
    """``train.jsonl.gz`` and ``valid.jsonl.gz`` (one packet in twenty, by
    name) for a tuning run, and a manifest."""

    parts = {"train": [], "valid": []}
    for row in rows:
        packet = row["id"].rsplit(":", 1)[0]
        spot = int(hashlib.sha256(packet.encode()).hexdigest()[:8], 16) % 20
        parts["valid" if spot == 0 else "train"].append(row)
    folder.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, Any] = {"version": VERSION, "seed": SEED, "files": {}}
    for name, mine in parts.items():
        blob = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in mine).encode()
        with (
            (folder / f"{name}.jsonl.gz").open("wb") as raw,
            gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as packed,
        ):
            packed.write(blob)
        by: dict[str, int] = {}
        for row in mine:
            by[row["level"]] = by.get(row["level"], 0) + 1
        manifest["files"][name] = {
            "questions": len(mine),
            "by_level": by,
            "sha256": hashlib.sha256(blob).hexdigest(),
        }
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def main(argv: list[str] | None = None) -> int:
    """Build both sets. ``--embed-model`` names a sentence-transformers model
    (the one the embedding service runs) so the passages are the ones the
    app's joined lookup would send; without it, the word lookup only."""

    import argparse

    from medextract.openbench import load_summaries

    parser = argparse.ArgumentParser(description="Build the challenge test and practice sets.")
    parser.add_argument("--embed-model", help="for example BAAI/bge-small-en-v1.5")
    parser.add_argument("--printed", type=Path, default=Path("data/benchmarks/printed"))
    parser.add_argument("--test", type=Path, default=Path("data/tuning/challenge-v1"))
    parser.add_argument("--practice", type=Path, default=Path("data/tuning/practice-v1"))
    args = parser.parse_args(argv)

    embed = None
    if args.embed_model:
        from sentence_transformers import SentenceTransformer

        model = SentenceTransformer(args.embed_model, device="cpu")
        kept: dict[str, list[float]] = {}

        def embed(texts: list[str]) -> list[list[float]]:
            new = [t for t in dict.fromkeys(texts) if t not in kept]
            if new:
                vectors = model.encode(new, batch_size=64, normalize_embeddings=True)
                kept.update(zip(new, (v.tolist() for v in vectors), strict=True))
            return [kept[t] for t in texts]

    summaries = load_summaries() + sorted(Path("data/benchmarks/stress/patients").glob("*.xml"))
    test_packets = (
        sample_packets()
        + note_packets(300)
        + history_packets(300)
        + patient_packets(summaries, args.printed, 300, "test")
    )
    print(write(build(test_packets, embed=embed), args.test), flush=True)
    practice_packets = (
        note_packets(2000, tag="practice")
        + history_packets(2000, tag="practice")
        + patient_packets(summaries, args.printed, 1500, "train")
    )
    rows = build(practice_packets, embed=embed, quota=PRACTICE, practice=True)
    print(write_practice(rows, args.practice), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
