"""Tuning examples and the scoring of answers."""

from __future__ import annotations

import gzip
import hashlib
import importlib.util
import json
import random
from pathlib import Path

import pytest

from medextract import assistant, tuning

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("tune_model", ROOT / "scripts" / "tune_model.py")
tune_model = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tune_model)


@pytest.fixture(scope="module", autouse=True)
def examples(tmp_path_factory):
    """A small set of example files, built the way the real ones are.

    The files a tuning run uses are not kept in this repository, so the
    tests build their own from made-up notes and the sample packets."""

    folder = tmp_path_factory.mktemp("examples")
    parts = tuning.build([], folder / "printed", notes=80, test_most=40)
    tuning.write(parts, folder)
    kept = tune_model.EXAMPLES
    tune_model.EXAMPLES = folder
    yield folder
    tune_model.EXAMPLES = kept


def _rows(count: int = 30) -> list[dict]:
    rows: list[dict] = []
    for index in range(count):
        rows.extend(tuning.note_examples(index, random.Random(f"test:{index}")))
    return rows


def test_note_examples_are_the_same_every_time():
    assert _rows(5) == _rows(5)


def test_every_example_is_asked_the_way_the_app_asks():
    for row in _rows():
        system, user, answer = row["messages"]
        assert system == {"role": "system", "content": assistant.SYSTEM_PROMPT}
        assert user["content"].startswith("Passages:\n[1] ")
        assert user["content"].endswith("\nAnswer:")
        assert answer["role"] == "assistant"


def test_the_written_answer_scores_as_right_and_names_its_passage():
    rows = _rows()
    assert {row["kind"] for row in rows} >= {"dose", "start", "frequency", "prescriber", "absent"}
    for row in rows:
        graded = tune_model.grade(row["messages"][2]["content"], row)
        assert graded["right"], row
        assert not graded["made_up"], row
        if row["expect"]["not_found"]:
            assert row["messages"][2]["content"] == assistant.NOT_FOUND
        else:
            assert graded["cited"], row


def test_a_fact_is_only_asked_when_a_passage_carries_it():
    for row in _rows():
        if row["expect"]["not_found"]:
            continue
        sent = " ".join(row["messages"][1]["content"].lower().split())
        for forms in row["expect"]["all"]:
            assert any(form.lower() in sent for form in forms), row


def _example(**expect) -> dict:
    return {
        "set": "notes",
        "messages": [
            {"role": "system", "content": "s"},
            {"role": "user", "content": "Passages:\n[1] (page 1) Lisinopril 10 mg daily"},
        ],
        "expect": {"not_found": False, "all": [["10 mg", "10mg"]], "cite": 1, **expect},
    }


def test_grading_an_answer():
    grade = tune_model.grade
    assert grade("The dose is 10 mg [1].", _example()) == {
        "right": True, "cited": True, "made_up": False,
    }  # fmt: skip
    assert grade("<think>hm 99</think>The dose is 10MG.", _example())["right"]
    assert not grade("The dose is 10MG.", _example())["cited"]
    wrong = grade("The dose is 20 mg [1].", _example())
    assert not wrong["right"] and wrong["made_up"]
    assert not grade("Not found in this packet.", _example())["right"]
    nothing = _example(not_found=True, all=[], cite=None)
    assert grade("Not found in this packet.", nothing)["right"]
    assert not grade("It is 10 mg [1].", nothing)["right"]
    assert not grade("", _example())["right"]


def _counts(right: int, made_up: int = 0, samples: int = 5) -> dict:
    one = {"questions": 10, "right": right, "cited": 0, "with_a_fact": 0, "made_up": made_up}
    return {
        "patients": dict(one),
        "notes": dict(one),
        "samples": {**one, "right": samples},
        "all": {**one, "questions": 30, "right": right * 2 + samples},
    }


def test_the_tuned_model_must_be_better_everywhere_it_is_checked():
    assert tune_model.verdict(_counts(5), _counts(8))[0]
    assert not tune_model.verdict(_counts(5), _counts(5))[0]
    # More right over all, but worse on the packets it never saw the like of.
    assert not tune_model.verdict(_counts(5), _counts(9, samples=4))[0]
    assert not tune_model.verdict(_counts(5), _counts(8, made_up=1))[0]


def test_the_files_written_are_the_ones_the_manifest_names(examples):
    folder = examples
    manifest = json.loads((folder / "manifest.json").read_text())
    seen: dict[str, set[str]] = {}
    for name, facts in manifest["files"].items():
        blob = gzip.decompress((folder / f"{name}.jsonl.gz").read_bytes())
        assert hashlib.sha256(blob).hexdigest() == facts["sha256"]
        rows = [json.loads(line) for line in blob.decode().splitlines()]
        assert len(rows) == facts["examples"]
        seen[name] = {row["id"].rsplit(":", 1)[0] for row in rows}
    # No packet is both learned from and tested on.
    assert not seen["train"] & seen["test"]
    assert not seen["train"] & seen["valid"]
    assert not any(packet.startswith("sample-") for packet in seen["train"] | seen["valid"])


def test_a_whole_night_with_the_model_stood_in_for(tmp_path, monkeypatch):
    """Two settings tried, the better kept, a report written, and a second
    start answers nothing again."""

    answers = {
        row["messages"][1]["content"]: row["messages"][2]["content"]
        for name in ("test", "valid")
        for row in tune_model.read_examples(name)
    }
    asked = []

    def answerer(model, adapters):
        def answer(messages):
            asked.append(adapters)
            good = answers[messages[1]["content"]]
            # Untuned says nothing useful; plan "a" is right; plan "b" is not.
            return good if adapters and adapters.name == "adapters-a" else "I do not know."

        return answer

    def tune(args, name, work, log, stop_at=None):
        folder = work / f"adapters-{name}"
        folder.mkdir(exist_ok=True)
        return folder

    monkeypatch.setattr(tune_model, "_mlx_answerer", answerer)
    monkeypatch.setattr(tune_model, "tune", tune)
    monkeypatch.setattr(tune_model, "trial", lambda *a: None)
    monkeypatch.setattr(tune_model, "fuse", lambda *a: None)
    monkeypatch.setattr(tune_model, "_stay_awake", lambda: None)
    args = ["--work", str(tmp_path), "--plans", "a,b", "--limit", "40"]
    assert tune_model.main(args) == 0
    result = json.loads((tmp_path / "result.json").read_text())
    assert result["kept"] == "a" and result["better"] is True
    assert result["before"]["test"]["all"]["right"] == 0
    test = result["runs"]["a"]["test"]["all"]
    assert test["right"] == test["questions"] > 0
    text = (tmp_path / "report.md").read_text()
    assert "Better on the test questions" in text and "| a: pace" in text
    count = len(asked)
    assert tune_model.main(args) == 0
    assert len(asked) == count


class _Args:
    model = "m"
    iters = 100


def test_the_trial_steps_down_until_a_size_fits_graphics_memory(tmp_path, monkeypatch):
    tried = []

    def run(settings, folder, log, stop_at=None):
        tried.append(settings["batch_size"])
        if settings["batch_size"] > 1:
            error = RuntimeError("out")
            error.out_of_memory = True
            raise error
        return True

    monkeypatch.setattr(tune_model, "_run_lora", run)
    tune_model.trial(_Args, tmp_path, lambda *a: None)
    assert tried == [4, 2, 1]
    fit = json.loads((tmp_path / "fit.json").read_text())
    assert fit["batch_size"] == 1 and fit["grad_checkpoint"] is True
    tune_model.trial(_Args, tmp_path, lambda *a: None)
    assert tried == [4, 2, 1]


def test_tuning_carries_on_and_can_be_stopped_for_the_time(tmp_path, monkeypatch):
    (tmp_path / "fit.json").write_text(json.dumps(tune_model.FITS[2]))
    monkeypatch.setattr(tune_model, "_write_training_files", lambda work: work)
    calls = []

    def run(settings, folder, log, stop_at=None):
        folder.mkdir(parents=True, exist_ok=True)
        calls.append((settings["iters"], settings["resume_adapter_file"]))
        assert settings["grad_accumulation_steps"] == 4
        if len(calls) == 1:
            # Stopped by a power cut after one save: 200 of 400 tuner steps.
            (folder / "0000200_adapters.safetensors").write_text("x")
            raise RuntimeError("power")
        if stop_at is not None:
            (folder / "0000080_adapters.safetensors").write_text("y")
            return False
        (folder / "adapters.safetensors").write_text("z")
        return True

    monkeypatch.setattr(tune_model, "_run_lora", run)
    log = lambda *a: None  # noqa: E731
    try:
        tune_model.tune(_Args, "a", tmp_path, log)
    except RuntimeError:
        pass
    last = tune_model.tune(_Args, "a", tmp_path, log, stop_at=1.0)
    assert calls[1] == (
        200,
        str(tmp_path / "adapters-a" / "run-01" / "0000200_adapters.safetensors"),
    )
    assert (last / "adapters.safetensors").read_text() == "y"
    # 280 tuner steps at one example each are 70 changes to the model.
    assert tune_model.steps_done(tmp_path, "a") == 70
    assert tune_model.tune(_Args, "a", tmp_path, log) == last
    assert len(calls) == 2


def test_the_same_schedule_in_chart_words_counts_as_right():
    def often(answer, expected):
        row = {**_example(all=[[expected]]), "kind": "frequency"}
        return tune_model.grade(answer, row)["right"]

    assert often("Lisinopril is taken daily [1].", "once daily")
    assert often("Lisinopril is taken QD [1].", "once daily")
    assert often("Atorvastatin is taken QHS [1].", "at bedtime")
    assert often("Apixaban is taken BID [1].", "twice daily")
    assert often("Tylenol is taken q6h PRN for headache [1].", "every 6 hours as needed")
    # A different schedule is still wrong, though it ends in "daily".
    assert not often("Apixaban is taken twice daily [1].", "once daily")
    assert not often("It is taken three times daily [1].", "twice daily")
    assert not often("It is taken daily [1].", "twice daily")
    assert not often("It is taken every 6 hours [1].", "every 6 hours as needed")
    # Outside how-often questions the words are compared as they are.
    assert not tune_model.grade(
        "Taken daily [1].", {**_example(all=[["once daily"]]), "kind": "dose"}
    )["right"]


def test_grading_again_rewrites_the_report_from_saved_answers(tmp_path):
    tests = tune_model.read_examples("test")[:30]
    picks = tune_model.read_examples("valid")[:20]

    def save(name, rows, good):
        with (tmp_path / f"answers-{name}.jsonl").open("w") as out:
            for row in rows:
                text = row["messages"][2]["content"] if good else "I do not know."
                out.write(json.dumps({"id": row["id"], "set": row["set"], "answer": text}) + "\n")

    save("before", tests, False)
    save("before-pick", picks, False)
    save("a", tests, True)
    save("a-pick", picks, True)
    (tmp_path / "result-a.json").write_text(json.dumps({"steps": 7}))
    (tmp_path / "report.md").write_text("first")

    class Args:
        model, iters, limit = "m", 100, 20

    assert tune_model.regrade(tmp_path, Args, tests, lambda *a: None) == 0
    result = json.loads((tmp_path / "result.json").read_text())
    assert result["kept"] == "a" and result["graded_again"]
    assert result["runs"]["a"]["steps"] == 7
    assert result["runs"]["a"]["test"]["all"]["right"] == 30
    assert (tmp_path / "report-first-grading.md").read_text() == "first"


def test_a_drug_that_changes_is_asked_for_its_newest_entry():
    rows = []
    for index in range(40):
        rows.extend(tuning.history_examples(index, random.Random(f"h:{index}")))
    kinds = {row["kind"] for row in rows}
    assert {"changed_dose", "stopped"} <= kinds
    for row in rows:
        graded = tune_model.grade(row["messages"][2]["content"], row)
        assert graded["right"] and graded["cited"] and not graded["made_up"], row


def test_an_earlier_tuning_is_scored_beside_the_new_ones(tmp_path, monkeypatch):
    answers = {
        row["messages"][1]["content"]: row["messages"][2]["content"]
        for name in ("test", "valid")
        for row in tune_model.read_examples(name)
    }

    def answerer(model, adapters):
        def answer(messages):
            good = adapters is not None and adapters.name == "night1"
            return answers[messages[1]["content"]] if good else "I do not know."

        return answer

    def tune(args, name, work, log, stop_at=None):
        folder = work / f"adapters-{name}"
        folder.mkdir(exist_ok=True)
        return folder

    monkeypatch.setattr(tune_model, "_mlx_answerer", answerer)
    monkeypatch.setattr(tune_model, "tune", tune)
    monkeypatch.setattr(tune_model, "trial", lambda *a: None)
    monkeypatch.setattr(tune_model, "fuse", lambda *a: None)
    monkeypatch.setattr(tune_model, "_stay_awake", lambda: None)
    old = tmp_path / "night1"
    old.mkdir()
    args = [
        "--work",
        str(tmp_path),
        "--plans",
        "a",
        "--limit",
        "30",
        "--also-score",
        f"night1={old}",
    ]
    assert tune_model.main(args) == 0
    result = json.loads((tmp_path / "result.json").read_text())
    assert result["kept"] == "night1"
    assert "an earlier tuning" in (tmp_path / "report.md").read_text()
