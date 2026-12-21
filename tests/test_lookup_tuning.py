"""Questions for tuning and testing the lookup by meaning."""

import importlib.util
from pathlib import Path

from medextract import assistant, lookup_tuning

HERE = Path(__file__).resolve().parent.parent


def _script():
    spec = importlib.util.spec_from_file_location(
        "tune_lookup", HERE / "scripts" / "tune_lookup.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_what_a_drug_is_for_comes_from_its_label():
    assert {"hypertension", "heart_failure"} <= lookup_tuning.treats("lisinopril")
    assert "diabetes" in lookup_tuning.treats("metformin hydrochloride")
    assert "osteoporosis" in lookup_tuning.treats("alendronic acid")
    assert lookup_tuning.treats("not a drug at all") == frozenset()


def test_background_in_a_label_is_not_what_the_drug_is_for():
    # A blood pressure label speaks of strokes, cholesterol and smoking; a
    # statin's label of adults with diabetes.
    assert not {"cholesterol", "smoking"} & lookup_tuning.treats("lisinopril")
    assert "diabetes" not in lookup_tuning.treats("atorvastatin")


def test_every_held_back_condition_exists():
    keys = {item.key for item in lookup_tuning.CONDITIONS}
    assert lookup_tuning.HELD_BACK <= keys
    assert len(keys) == len(lookup_tuning.CONDITIONS)


def _small():
    return lookup_tuning.build([], Path("/nonexistent"), notes=60, histories=10, samples=False)


def test_build_splits_by_packet_and_keeps_held_back_conditions_out_of_learning():
    built = _small()
    assert built == _small()
    by_part = {part: {row["packet"] for row in built[part]} for part in ("train", "valid", "test")}
    assert not by_part["train"] & by_part["test"]
    assert not by_part["valid"] & by_part["test"]
    for part in ("train", "valid"):
        assert not [
            row
            for row in built[part]
            if row["kind"] == "condition" and row["key"] in lookup_tuning.HELD_BACK
        ]


def test_every_answer_names_one_of_the_drugs_asked_about():
    built = _small()
    packets = {packet["id"]: packet for packet in built["packets"]}
    rows = built["train"] + built["valid"] + built["test"]
    assert {row["kind"] for row in rows} >= {"condition", "name"}
    for row in rows:
        passages = packets[row["packet"]]["passages"]
        assert row["answers"]
        for place in row["answers"]:
            text = passages[place]["text"].lower()
            assert any(drug in text for drug in row["drugs"])


def test_written_files_read_back(tmp_path):
    built = _small()
    manifest = lookup_tuning.write(built, tmp_path)
    assert manifest["files"]["train"]["rows"] == len(built["train"])
    assert lookup_tuning.read(tmp_path) == built


def test_a_name_question_is_found_by_words_and_scores():
    built = _small()
    packets = {packet["id"]: packet for packet in built["packets"]}
    named = [row for row in built["test"] + built["train"] if row["kind"] == "name"][:10]

    def embed(texts):
        return [[1.0, 0.0] for _ in texts]

    assert all(
        lookup_tuning.found_at(row, packets[row["packet"]]["passages"], embed, how="words")
        for row in named
    )


def test_training_triplets_pair_an_answer_with_a_passage_that_does_not_answer():
    built = _small()
    packets = {packet["id"]: packet for packet in built["packets"]}
    script = _script()
    for row in built["train"]:
        made = script.triplets([row], packets, seed=1)
        if not made:
            continue
        question, good, bad = made[0]
        passages = packets[row["packet"]]["passages"]
        answers = {passages[place]["text"][: assistant.EMBED_CHARS] for place in row["answers"]}
        assert question.endswith(row["question"])
        assert good in answers
        assert bad not in answers
