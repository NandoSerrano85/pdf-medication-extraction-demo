"""The accuracy scorecard: open-data scoring, the answer key, and our own packets."""

import json
from pathlib import Path

import pytest

from medextract.normalize import normalize_frequency
from medextract.scorecard import (
    build_scorecard,
    frequency_key,
    load_open_set,
    names_found,
    render,
    score_history,
    score_packet,
    score_sentences,
    write_scorecard,
)

# Invented sentences in the open set's file format. No line is from the real set.
ROWS = [
    {"text": "Using metformin BID.", "labels": [[6, 15, "DRUG"], [16, 19, "FREQUENCY"]]},
    {"text": "Started zzzdrop QHS.", "labels": [[8, 15, "DRUG"], [16, 19, "FREQUENCY"]]},
    {"text": "Follow-up visit", "labels": []},
    {"text": "Uses it 8x daily", "labels": [[8, 16, "FREQUENCY"]]},
    {"text": "***** 5 mg daily", "labels": [[0, 5, "DRUG"], [11, 16, "FREQUENCY"]]},
]


def _write_set(folder: Path, lines: list[str]) -> None:
    target = folder / "glaucoma" / "Annotations"
    target.mkdir(parents=True)
    (target / "Combined_annotations.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_names_are_scored_against_the_labels():
    score = score_sentences(ROWS, {"bid": "twice daily", "qhs": "at bedtime", "8x daily": None})
    # metformin is on the product's list, zzzdrop is not. A starred-out name is skipped.
    assert score["drug_names"]["tp"] == 1
    assert score["drug_names"]["fn"] == 1
    assert score["drug_names"]["recall"] == 0.5
    assert score["drug_names_on_our_list"] == {"labeled": 1, "found": 1, "recall": 1.0}
    assert score["most_missed_names"] == [["zzzdrop", 1]]
    assert score["false_alarms"]["with_a_drug_reported"] == 0


def test_frequency_is_checked_against_the_answer_key_not_just_read():
    key = {"bid": "twice daily", "qhs": "once daily", "8x daily": None}
    score = score_sentences(ROWS, key)["frequency_wording"]
    # bid is right, qhs disagrees with this key, 8x daily is rightly left, daily is unchecked.
    assert score == {
        "labeled": 4,
        "checked": 3,
        "right": 2,
        "wrong": 1,
        "left_for_a_person": 0,
        "rate": 0.667,
    }


@pytest.mark.parametrize(
    ("wording", "expected"),
    [
        ("2x/day", "twice daily"),
        ("3 x a day", "three times daily"),
        ("4 times daily", "four times daily"),
        ("hs", "at bedtime"),
        ("q hs", "at bedtime"),
        ("at night", "at bedtime"),
        ("q am", "once daily"),
        # A count with no standard wording is left for a person, never called once daily.
        ("8x daily", None),
        ("2-3x/day", "2 to 3 times daily"),
        ("5 times daily", "five times daily"),
    ],
)
def test_clinic_shorthand_found_on_the_open_set(wording, expected):
    assert normalize_frequency(wording) == expected


def test_every_answer_in_the_key_is_a_wording_the_product_uses():
    allowed = {
        None, "as needed", "once daily", "twice daily", "three times daily",
        "four times daily", "five times daily", "six times daily", "at bedtime",
        "2 to 3 times daily", "3 to 4 times daily",
    }
    assert set(frequency_key().values()) <= allowed


def test_open_set_loader_repairs_starred_ids_and_skips_broken_lines(tmp_path):
    _write_set(
        tmp_path,
        [
            '{"id": 1, "text": "Using metformin BID.", "labels": [[6, 15, "DRUG"]]}',
            '{"id": *****, "text": "Follow-up visit", "labels": []}',
            '{"id": 3, "text": "IOP 12\\*", "labels": []}',
            "not json at all",
        ],
    )
    rows = load_open_set(tmp_path)
    assert [row["id"] for row in rows] == [1, None, 3]
    assert load_open_set(tmp_path / "nowhere") is None


def test_names_found_uses_the_list_and_the_order_parser():
    assert names_found("Continue metformin.") == {"metformin"}
    assert names_found("Follow-up visit") == set()


def test_history_and_packet_scores_on_the_sample_packets(sample_extractions):
    by_id, _destination = sample_extractions
    labels = Path("data/scorecard")
    history = score_history(
        by_id["history-moreno-back"],
        json.loads((labels / "history-moreno-back.events.json").read_text()),
    )
    assert history["events"]["fn"] == 0
    assert history["events"]["fp"] == 0
    assert history["events"]["tp"] == 12
    packet = score_packet(
        by_id["dupes-chen-knee"],
        json.loads((labels / "dupes-chen-knee.packet.json").read_text()),
    )
    for name in ("copies", "almost_the_same", "another_patient", "missing_records"):
        assert packet[name]["fn"] == 0 and packet[name]["fp"] == 0, name


def test_a_wrong_history_label_shows_as_a_miss(sample_extractions):
    by_id, _destination = sample_extractions
    labels = {
        "events": [
            {"drug": "oxycodone", "kind": "stopped", "date": "2025-06-09", "dose": "5 mg",
             "page": 4}
        ]
    }
    score = score_history(by_id["history-moreno-back"], labels)
    assert score["events"]["tp"] == 0
    assert score["missed"] == [["oxycodone", "stopped", "2025-06-09", "5 mg", 4]]


def test_scorecard_scores_the_set_when_present_and_carries_it_forward_when_not(tmp_path):
    _write_set(tmp_path / "bench", [json.dumps(row) for row in ROWS * 2])
    reports = tmp_path / "reports"
    card = build_scorecard(
        outputs=tmp_path / "outputs", reports=reports, benchmarks=tmp_path / "bench",
        labels=tmp_path / "labels",
    )
    assert card["open_data"]["carried_forward"] is False
    assert card["open_data"]["study_part"]["sentences"] == 2
    assert card["open_data"]["held_back_part"]["sentences"] == 8
    # Mistakes are listed only for the part open for study.
    assert "most_missed_names" not in card["open_data"]["held_back_part"]
    write_scorecard(card, reports)
    text = (reports / "scorecard.md").read_text()
    assert "Open data we did not write" in text
    assert "never committed" in text

    again = build_scorecard(
        outputs=tmp_path / "outputs", reports=reports, benchmarks=tmp_path / "missing",
        labels=tmp_path / "labels",
    )
    assert again["open_data"]["carried_forward"] is True
    assert again["open_data"]["held_back_part"] == card["open_data"]["held_back_part"]
    assert "carried forward" in render(again)


def test_no_open_data_and_no_earlier_run_says_so(tmp_path):
    card = build_scorecard(
        outputs=tmp_path, reports=tmp_path, benchmarks=tmp_path, labels=tmp_path
    )
    assert card["open_data"] is None
    assert "Not scored yet" in render(card)


def test_the_open_set_itself_is_never_committed():
    assert "data/benchmarks/" in Path(".gitignore").read_text().splitlines()
