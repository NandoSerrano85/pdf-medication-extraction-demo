"""The accuracy scorecard: every measured number in one place, with its limits.

Two kinds of evidence, kept apart because they are not worth the same:

* **Open data we did not write.** Real, de-identified clinic notes that
  outside annotators labeled. The product was not built on them, so this is
  the number that says how it does on someone else's records.
* **Our own synthetic packets.** We wrote the packets and the parser, so
  these scores show that nothing has broken, not how the product does in
  the field.

The open set is real patient text (de-identified, BSD licensed). It is
fetched into ``data/benchmarks/``, which git ignores, and is never committed.
Only the scores are kept. When the set is not on the machine, the last
recorded scores are carried forward with their date.
"""

from __future__ import annotations

import json
import re
import subprocess
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from medextract.history import _known_names, _vocabulary, build_history
from medextract.models import Extraction
from medextract.normalize import normalize_frequency
from medextract.openbench import render_more, score_more
from medextract.packet import check_packet
from medextract.paths import output_dir, read_text, repo_root, reports_dir, write_text_atomic
from medextract.pdftext import PageText
from medextract.rules import extract_rules

OPEN_SET = {
    "name": "Glaucoma medication dataset",
    "source": "https://github.com/jche253/Glaucoma_Med_Dataset",
    "commit": "15e67ea86ed0678425ec0948032f3fe9f77f30db",
    "license": "BSD 3-Clause",
    "what": (
        "480 de-identified glaucoma clinic notes from one eye institute, 5,520 sentences, "
        "labeled by outside annotators for drug name, frequency, route and more."
    ),
    "paper": "https://pmc.ncbi.nlm.nih.gov/articles/PMC9710490/",
}
NOTE = (
    "Scores for the offline reader only. The clinic notes are eye-clinic notes from one "
    "hospital and the patient summaries are made-up patients, so "
    "none of them stands for a real case file. The synthetic packets were "
    "written by the same people as the parser. None of this is a clinical validation."
)
# The first fifth of the open set is for looking at mistakes. The rest is
# only ever scored, so a later fix cannot be fitted to it.
DEV_SHARE = 0.2
_CENSORED_ID = re.compile(r'^\{"id": \*+,')
_STRAY_BACKSLASH = re.compile(r'(?<!\\)\\(?!["\\/bfnrtu])')
_SPLIT_NAME = re.compile(r"\s*/\s*")


def benchmarks_dir() -> Path:
    return repo_root() / "data" / "benchmarks"


def labels_dir() -> Path:
    return repo_root() / "data" / "scorecard"


def fetch_open_set(folder: Path | None = None) -> Path:
    """Download the open set at the pinned commit. Needs github.com."""

    target = (folder or benchmarks_dir()) / "glaucoma"
    if not (target / "Annotations").is_dir():
        target.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["git", "clone", "--quiet", OPEN_SET["source"], str(target)], check=True
        )
    subprocess.run(
        ["git", "-C", str(target), "checkout", "--quiet", OPEN_SET["commit"]], check=True
    )
    return target


def load_open_set(folder: Path | None = None) -> list[dict[str, Any]] | None:
    """The labeled sentences, or None when the set is not on this machine."""

    path = (folder or benchmarks_dir()) / "glaucoma" / "Annotations" / "Combined_annotations.jsonl"
    if not path.is_file():
        return None
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        # De-identification starred out some row ids and left stray
        # backslashes, neither of which is valid JSON.
        line = _STRAY_BACKSLASH.sub(r"\\\\", _CENSORED_ID.sub('{"id": null,', line))
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def names_found(text: str) -> set[str]:
    """Every drug name the product finds in a piece of text."""

    found = {match.group(0).lower() for match in _vocabulary(()).finditer(text)}
    for row in extract_rules([PageText(number=1, kind="text", text=text)]):
        name = row.get("medication_name")
        if isinstance(name, dict):
            name = name.get("raw")
        if name:
            found.add(str(name).strip().lower())
    return found


def _gold(row: dict[str, Any], label: str) -> list[str]:
    spans = [row["text"][start:end].strip().lower() for start, end, kind in row["labels"]
             if kind == label]
    # A starred-out span is a censored word, not something to find.
    return [span for span in spans if span and "*" not in span]


def _prf(tp: int, fp: int, fn: int) -> dict[str, Any]:
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    f1 = (
        2 * precision * recall / (precision + recall)
        if precision and recall
        else (0.0 if precision is not None and recall is not None else None)
    )
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": _round(precision),
        "recall": _round(recall),
        "f1": _round(f1),
    }


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 3)


def frequency_key(labels: Path | None = None) -> dict[str, str | None]:
    """What each frequency wording should become, written by hand."""

    path = (labels or labels_dir()) / "frequency_wordings.json"
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))["wordings"]


def score_sentences(
    rows: list[dict[str, Any]], key: dict[str, str | None] | None = None
) -> dict[str, Any]:
    """Drug names found and frequency wordings understood, on labeled sentences.

    A name counts when the product's name equals the labeled words, or one
    part of a labeled combination ("dorzolamide/timolol").
    """

    known = _known_names()
    tp = fp = fn = 0
    known_tp = known_fn = 0
    clean = alarms = 0
    missed: Counter[str] = Counter()
    key = frequency_key() if key is None else key
    right = wrong = left = unchecked = 0
    wrong_wordings: Counter[str] = Counter()
    not_understood: Counter[str] = Counter()
    for row in rows:
        gold = set(_gold(row, "DRUG"))
        found = names_found(row["text"])
        gold_parts = {part for name in gold for part in _SPLIT_NAME.split(name)}
        for name in gold:
            hit = name in found or any(part in found for part in _SPLIT_NAME.split(name))
            tp += hit
            fn += not hit
            if name in known:
                known_tp += hit
                known_fn += not hit
            if not hit:
                missed[name] += 1
        fp += sum(1 for name in found if name not in gold and name not in gold_parts)
        if not any(kind == "DRUG" for _s, _e, kind in row["labels"]):
            clean += 1
            alarms += bool(found)
        for wording in _gold(row, "FREQUENCY"):
            read = normalize_frequency(wording)
            if wording not in key:
                unchecked += 1
            elif read == key[wording]:
                right += 1
            elif read is None:
                left += 1
                not_understood[wording] += 1
            else:
                wrong += 1
                wrong_wordings[f"{wording} read as {read}"] += 1
    return {
        "sentences": len(rows),
        "drug_names": _prf(tp, fp, fn),
        "drug_names_on_our_list": {
            "labeled": known_tp + known_fn,
            "found": known_tp,
            "recall": _round(known_tp / (known_tp + known_fn)) if known_tp + known_fn else None,
        },
        "false_alarms": {
            "sentences_without_a_drug": clean,
            "with_a_drug_reported": alarms,
            "rate": _round(alarms / clean) if clean else None,
        },
        # Checked against the hand-written key. "left" is a wording the product
        # could not read and left for a person. "wrong" is one it read wrongly.
        "frequency_wording": {
            "labeled": right + wrong + left + unchecked,
            "checked": right + wrong + left,
            "right": right,
            "wrong": wrong,
            "left_for_a_person": left,
            "rate": _round(right / (right + wrong + left)) if right + wrong + left else None,
        },
        "wrong_frequencies": [[text, count] for text, count in wrong_wordings.most_common(10)],
        "most_missed_names": [[name, count] for name, count in missed.most_common(10)],
        "most_missed_frequencies": [
            [wording, count] for wording, count in not_understood.most_common(10)
        ],
    }


def score_open_set(rows: list[dict[str, Any]]) -> dict[str, Any]:
    cut = int(len(rows) * DEV_SHARE)
    test = score_sentences(rows[cut:])
    # Mistakes are only listed for the part that is open for study.
    test.pop("most_missed_names")
    test.pop("most_missed_frequencies")
    test.pop("wrong_frequencies")
    return {
        **OPEN_SET,
        "scored_at": datetime.now(UTC).date().isoformat(),
        "carried_forward": False,
        "study_part": score_sentences(rows[:cut]),
        "held_back_part": test,
    }


def score_history(extraction: Extraction, labels: dict[str, Any]) -> dict[str, Any]:
    """History events against hand labels: drug, what happened, date, dose and page."""

    def key(drug: str, event: dict[str, Any]) -> tuple:
        return (drug, event["kind"], event["date"], event["dose"], event["page"])

    gold = {key(event["drug"], event) for event in labels["events"]}
    found = {
        key(drug["name"], event)
        for drug in build_history(extraction)["drugs"]
        for event in drug["events"]
        if event["kind"] != "mentioned"
    }
    return {
        "case_id": extraction.case_id,
        "events": _prf(len(gold & found), len(found - gold), len(gold - found)),
        "missed": sorted(map(list, gold - found)),
        "extra": sorted(map(list, found - gold)),
    }


def score_packet(extraction: Extraction, labels: dict[str, Any]) -> dict[str, Any]:
    """The packet check against hand labels, one count per kind of finding."""

    packet = check_packet(extraction)
    pairs = {
        "copies": (
            {tuple(pair) for pair in labels["copies"]},
            {(item["page"], item["copy_of"]) for item in packet["copies"]},
        ),
        "almost_the_same": (
            {tuple(pair) for pair in labels["near"]},
            {(item["page"], item["like"]) for item in packet["near"]},
        ),
        "another_patient": (
            set(labels["other_patient"]),
            {item["page"] for item in packet["other_patient"]},
        ),
        "missing_records": (
            set(labels["missing"]),
            {
                wanted
                for wanted in labels["missing"]
                for item in packet["missing"]
                if wanted in item["reason"].lower()
            }
            | {item["reason"] for item in packet["missing"]
               if not any(wanted in item["reason"].lower() for wanted in labels["missing"])},
        ),
    }
    return {
        "case_id": extraction.case_id,
        **{
            name: _prf(len(gold & found), len(found - gold), len(gold - found))
            for name, (gold, found) in pairs.items()
        },
    }


def _extraction(case_id: str, outputs: Path) -> Extraction | None:
    path = outputs / case_id / "extraction.json"
    if not path.is_file():
        return None
    return Extraction.model_validate_json(read_text(path))


def _own_packets(report: dict[str, Any]) -> list[dict[str, Any]]:
    """One row per set from the eval report: fields, whole rows, pages."""

    sets = [("core", report)] + sorted((report.get("other_sets") or {}).items())
    rows = []
    for name, part in sets:
        overall = part["overall"]
        rows.append(
            {
                "set": name,
                "cases": part["case_count"],
                "medications": overall["gold_medications"],
                "field_f1": overall["fields_micro"]["f1"],
                "medication_precision": overall["medication"]["precision"],
                "medication_recall": overall["medication"]["recall"],
                "whole_row_right": overall["exact_match_rate"],
                "page_right": overall["page_citation_accuracy"],
            }
        )
    return rows


def build_scorecard(
    *,
    outputs: Path | None = None,
    reports: Path | None = None,
    benchmarks: Path | None = None,
    labels: Path | None = None,
) -> dict[str, Any]:
    outputs = outputs or output_dir()
    reports = reports or reports_dir()
    labels = labels or labels_dir()
    rows = load_open_set(benchmarks)
    if rows is not None:
        open_data: dict[str, Any] | None = score_open_set(rows)
    else:
        open_data = _last_open_scores(reports)
    more = score_more(benchmarks)
    last_more = _last_more_scores(reports)
    for key, item in last_more.items():
        if key in _MORE_SETS:
            more.setdefault(key, item)
    eval_path = reports / "eval_report.json"
    own = (
        _own_packets(json.loads(eval_path.read_text(encoding="utf-8")))
        if eval_path.is_file()
        else []
    )
    history, packet = [], []
    for path in sorted(labels.glob("*.events.json")):
        gold = json.loads(path.read_text(encoding="utf-8"))
        extraction = _extraction(gold["case_id"], outputs)
        if extraction:
            history.append(score_history(extraction, gold))
    for path in sorted(labels.glob("*.packet.json")):
        gold = json.loads(path.read_text(encoding="utf-8"))
        extraction = _extraction(gold["case_id"], outputs)
        if extraction:
            packet.append(score_packet(extraction, gold))
    return {
        "generated_at": datetime.now(UTC).replace(microsecond=0).isoformat(),
        "note": NOTE,
        "open_data": open_data,
        "more_open_data": more,
        "own_packets": own,
        "history": history,
        "packet_check": packet,
    }


# The extra open sets this copy scores. Older reports may hold others.
_MORE_SETS = ("summaries",)


def _last_open_scores(reports: Path) -> dict[str, Any] | None:
    path = reports / "scorecard.json"
    if not path.is_file():
        return None
    last = json.loads(path.read_text(encoding="utf-8")).get("open_data")
    return {**last, "carried_forward": True} if last else None


def _last_more_scores(reports: Path) -> dict[str, Any]:
    path = reports / "scorecard.json"
    if not path.is_file():
        return {}
    last = json.loads(path.read_text(encoding="utf-8")).get("more_open_data") or {}
    return {key: {**item, "carried_forward": True} for key, item in last.items()}


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.1f}%"


def render(card: dict[str, Any]) -> str:
    lines = ["# Accuracy scorecard", "", card["note"], ""]
    lines += ["## Open data we did not write", ""]
    open_data = card["open_data"]
    if not open_data:
        lines += [
            "Not scored yet. Run `python -m medextract scorecard --fetch` on a machine "
            "that can reach github.com.",
            "",
        ]
    else:
        lines += [
            f"**{open_data['name']}** ({open_data['license']}): {open_data['what']} "
            f"[Source]({open_data['source']}), [paper]({open_data['paper']}).",
            "",
            f"Scored on {open_data['scored_at']}"
            + (" and carried forward, because the set is not on this machine." if
               open_data["carried_forward"] else ".")
            + " The notes are real, de-identified patient text. They are downloaded when "
            "scoring and never committed.",
            "",
            "| Measure | Part open for study | Part held back |",
            "| --- | --- | --- |",
        ]
        study, held = open_data["study_part"], open_data["held_back_part"]

        def row(label: str, pick) -> str:
            return f"| {label} | {pick(study)} | {pick(held)} |"

        lines += [
            row("Sentences", lambda part: f"{part['sentences']:,}"),
            row("Drug names found (recall)", lambda part: _pct(part["drug_names"]["recall"])),
            row(
                "Drug names reported that were right (precision)",
                lambda part: _pct(part["drug_names"]["precision"]),
            ),
            row(
                "Drug names found, when the drug is on our list",
                lambda part: f"{_pct(part['drug_names_on_our_list']['recall'])} "
                f"of {part['drug_names_on_our_list']['labeled']}",
            ),
            row(
                "Sentences with no drug where one was reported",
                lambda part: _pct(part["false_alarms"]["rate"]),
            ),
            row(
                "Frequency wordings read right",
                lambda part: f"{_pct(part['frequency_wording']['rate'])} "
                f"of {part['frequency_wording']['checked']:,} checked",
            ),
            row(
                "Frequency wordings read wrong",
                lambda part: str(part["frequency_wording"]["wrong"]),
            ),
            row(
                "Frequency wordings not in our answer key",
                lambda part: str(
                    part["frequency_wording"]["labeled"] - part["frequency_wording"]["checked"]
                ),
            ),
            "",
            "Most missed in the part open for study: "
            + (", ".join(f"{name} ({count})" for name, count in study["most_missed_names"])
               or "none")
            + ".",
            "",
            "Frequency wordings left for a person there: "
            + (
                ", ".join(
                    f"`{wording}` ({count})"
                    for wording, count in study["most_missed_frequencies"]
                )
                or "none"
            )
            + ".",
            "",
        ]
    lines += render_more(card.get("more_open_data") or {})
    lines += [
        "## Our own synthetic packets",
        "",
        "We wrote these packets and the parser. The scores show nothing has broken. "
        "They do not show how the product does on a stranger's records.",
        "",
        "| Set | Packets | Medications | Field F1 | Found | Reported and right | Whole row "
        "right | Page right |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for item in card["own_packets"]:
        lines.append(
            f"| {item['set']} | {item['cases']} | {item['medications']} | "
            f"{_pct(item['field_f1'])} | {_pct(item['medication_recall'])} | "
            f"{_pct(item['medication_precision'])} | {_pct(item['whole_row_right'])} | "
            f"{_pct(item['page_right'])} |"
        )
    lines += ["", "### Medication history", ""]
    for item in card["history"]:
        events = item["events"]
        lines.append(
            f"- `{item['case_id']}`: {events['tp']} of {events['tp'] + events['fn']} labeled "
            f"changes found with the right drug, date, dose and page. "
            f"{events['fp']} reported that were not labeled."
        )
    lines += ["", "### Packet check", ""]
    for item in card["packet_check"]:
        parts = []
        for name in ("copies", "almost_the_same", "another_patient", "missing_records"):
            score = item[name]
            parts.append(
                f"{name.replace('_', ' ')} {score['tp']} of {score['tp'] + score['fn']}"
                + (f" ({score['fp']} extra)" if score["fp"] else "")
            )
        lines.append(f"- `{item['case_id']}`: " + ", ".join(parts) + ".")
    lines += [
        "",
        "## What is not measured",
        "",
        "- Prescriber and frequency on open data. No open set labels them in a way "
        "that can be scored. Dose and start date are scored on the patient summaries.",
        "- Handwritten pages and recordings. This demo reads typed and scanned pages only.",
        "- The benchmarks most papers use (MIMIC, n2c2). They need a signed data "
        "agreement.",
        "- Any hosted model. Only the offline reader is scored.",
        "",
    ]
    return "\n".join(lines)


def write_scorecard(card: dict[str, Any], folder: Path | None = None) -> tuple[Path, Path]:
    folder = folder or reports_dir()
    folder.mkdir(parents=True, exist_ok=True)
    json_path, md_path = folder / "scorecard.json", folder / "scorecard.md"
    write_text_atomic(json_path, json.dumps(card, indent=2) + "\n")
    write_text_atomic(md_path, render(card))
    return md_path, json_path
