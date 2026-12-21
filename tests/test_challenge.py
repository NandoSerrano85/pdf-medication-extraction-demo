"""The harder test questions and the practice questions built like them."""

import re

from medextract import assistant, challenge, tuning


def _packets(tag="challenge"):
    return challenge.note_packets(30, tag=tag) + challenge.history_packets(30, tag=tag)


def test_plain_word_uses_leave_out_misleading_label_links():
    assert "hypertension" in challenge.primary_uses("amlodipine")
    assert "heart_failure" not in challenge.primary_uses("amlodipine")
    assert "cholesterol" in challenge.primary_uses("simvastatin")
    assert "clots" not in challenge.primary_uses("simvastatin")
    assert not {"fever", "pain"} & challenge.primary_uses("aspirin")


def test_every_level_is_built_and_the_answer_is_on_the_pages():
    packets = {p.id: p for p in _packets()}
    rows = challenge.build(list(packets.values()), quota=dict.fromkeys(challenge.LEVELS, 60))
    assert {row["level"] for row in rows} == set(challenge.LEVELS)
    assert len({row["id"] for row in rows}) == len(rows)
    for row in rows:
        text = packets[row["id"].rsplit(":", 1)[0]].text
        for group in row["expect"]["all"]:
            assert any(tuning._flat(form) in text for form in group)
        if row["expect"]["not_found"]:
            assert row["messages"][2]["content"] == assistant.NOT_FOUND


def test_a_model_answer_cites_passages_that_hold_its_facts():
    rows = challenge.build(_packets(), quota=dict.fromkeys(challenge.LEVELS, 40), practice=True)
    assert rows and all(row["lookup_sent"] for row in rows)
    for row in rows:
        if row["expect"]["not_found"]:
            continue
        prompt = row["messages"][1]["content"]
        cited = [int(n) for n in re.findall(r"\[(\d+)\]", row["messages"][2]["content"])]
        assert cited
        for number in cited:
            assert f"[{number}]" in prompt


def test_newest_order_questions_name_the_old_value_as_wrong():
    rows = challenge.build(_packets(), quota=dict.fromkeys(challenge.LEVELS, 200))
    current = [row for row in rows if row["kind"] == "current_dose"]
    assert current
    for row in current:
        assert row["expect"]["none"]
        assert not set(row["expect"]["none"]) & set(row["expect"]["all"][0])


def test_practice_packets_are_not_test_packets():
    test_ids = {p.id for p in _packets()}
    practice_ids = {p.id for p in _packets("practice")}
    assert not test_ids & practice_ids
