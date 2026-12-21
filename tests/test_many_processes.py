"""More than one server process: saves, the sign-in lock, and the case list cache."""

import json
import multiprocessing
import time

from medextract.auth import recent_failed_sign_ins
from medextract.cli import main
from medextract.models import FIELDS
from medextract.review import apply_decision, load_for_review
from test_api_and_llm import PASSWORDS, _client, sign_in


def _approve(tmp, medication_id, field, start_at, rounds):
    """One reviewer in one process, confirming and undoing the same value."""

    while time.time() < start_at:
        time.sleep(0.001)
    for _ in range(rounds):
        for action in ("undo", "approve"):
            apply_decision(
                "mini-case",
                medication_id=medication_id,
                field=field,
                action=action,
                value=None,
                page=None,
                reviewer=f"proc-{field}",
                outputs=tmp / "outputs",
                reviews=tmp / "review",
            )


def test_saves_from_several_processes_do_not_overwrite_each_other(tmp_path):
    client = _client(tmp_path)
    medication_id = client.get("/api/cases/mini-case").json()["extraction"]["medications"][0]["id"]
    # Each process works on its own value of the same medication. A save is a
    # read of the whole case followed by a write of the whole case, so without
    # a lock shared by the processes one would write back another's old value.
    context = multiprocessing.get_context("spawn")
    start_at = time.time() + 3.0
    rounds = 15
    workers = [
        context.Process(target=_approve, args=(tmp_path, medication_id, field, start_at, rounds))
        for field in FIELDS
    ]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(120)
        assert worker.exitcode == 0
    extraction, _stale = load_for_review(
        "mini-case", outputs=tmp_path / "outputs", reviews=tmp_path / "review"
    )
    medication = extraction.medications[0]
    assert {name: medication.field(name).human_status for name in FIELDS} == {
        name: "approved" for name in FIELDS
    }
    # Every decision reached the log, whole.
    lines = (tmp_path / "review" / "audit.jsonl").read_text().splitlines()
    assert len(lines) == len(FIELDS) * rounds * 2
    assert all(json.loads(line)["case_id"] == "mini-case" for line in lines)


def test_the_sign_in_lock_holds_in_a_process_that_saw_no_failures(tmp_path):
    first = _client(tmp_path, user=None)
    for _ in range(5):
        assert first.post(
            "/api/login", json={"username": "nurse", "password": "wrong"}
        ).status_code == 401
    assert recent_failed_sign_ins(tmp_path / "review", "Nurse") == 5
    # A second server process on the same data has an empty count of its own.
    second = _client(tmp_path, user=None)
    refused = second.post(
        "/api/login", json={"username": "nurse", "password": PASSWORDS["nurse"]}
    )
    assert refused.status_code == 429
    # Another person is not locked out by it.
    sign_in(second, "adjuster")


def test_a_good_sign_in_clears_the_shared_count(tmp_path):
    client = _client(tmp_path, user=None)
    for _ in range(3):
        client.post("/api/login", json={"username": "nurse", "password": "wrong"})
    sign_in(client, "nurse")
    client.post("/api/login", json={"username": "nurse", "password": "wrong"})
    assert recent_failed_sign_ins(tmp_path / "review", "nurse") == 1


def test_old_failures_stop_counting(tmp_path):
    from datetime import UTC, datetime, timedelta

    client = _client(tmp_path, user=None)
    for _ in range(5):
        client.post("/api/login", json={"username": "nurse", "password": "wrong"})
    later = datetime.now(UTC) + timedelta(minutes=6)
    assert recent_failed_sign_ins(tmp_path / "review", "nurse", now=later) == 0


def test_the_case_list_is_not_rebuilt_until_a_case_changes(tmp_path, monkeypatch):
    from medextract import api

    client = _client(tmp_path)
    calls = []
    real = api.load_for_review

    def counting(case_id, **kwargs):
        calls.append(case_id)
        return real(case_id, **kwargs)

    monkeypatch.setattr(api, "load_for_review", counting)
    first = client.get("/api/cases").json()["cases"]
    again = client.get("/api/cases").json()["cases"]
    assert first == again
    # Read once for the first list, and not again for the second.
    assert calls == ["mini-case"]
    before = first[0]["unconfirmed"]

    medication_id = client.get("/api/cases/mini-case").json()["extraction"]["medications"][0]["id"]
    calls.clear()
    client.post(
        "/api/cases/mini-case/decisions",
        json={"medication_id": medication_id, "field": "dose", "action": "approve"},
    )
    calls.clear()
    changed = client.get("/api/cases").json()["cases"][0]
    # The review copy changed, so this one case is read again, once.
    assert calls == ["mini-case"]
    assert changed["unconfirmed"] == before - 1
    calls.clear()
    assert client.get("/api/cases").json()["cases"][0] == changed
    assert calls == []


def test_a_change_made_by_another_process_shows_in_the_case_list(tmp_path):
    client = _client(tmp_path)
    before = client.get("/api/cases").json()["cases"][0]["unconfirmed"]
    medication_id = client.get("/api/cases/mini-case").json()["extraction"]["medications"][0]["id"]
    # Written straight to the store, the way another worker would.
    apply_decision(
        "mini-case", medication_id=medication_id, field="dose", action="approve", value=None,
        page=None, reviewer="other", outputs=tmp_path / "outputs", reviews=tmp_path / "review",
    )  # fmt: skip
    assert client.get("/api/cases").json()["cases"][0]["unconfirmed"] == before - 1


def test_several_workers_need_a_shared_signing_key(monkeypatch, capsys):
    monkeypatch.delenv("MEDEXTRACT_SECRET", raising=False)
    monkeypatch.delenv("MEDEXTRACT_SECRET_FILE", raising=False)
    assert main(["serve", "--workers", "2"]) == 2
    assert "signing key they all share" in capsys.readouterr().err
    assert main(["serve", "--workers", "0"]) == 2


def _restarted(tmp):
    """A new server over the same folders, with nothing read again."""

    from fastapi.testclient import TestClient

    from medextract.api import create_app

    app = create_app(
        root=tmp, outputs=tmp / "outputs", reviews=tmp / "review",
        samples=tmp / "samples", inbox=tmp / "inbox",
    )  # fmt: skip
    return sign_in(TestClient(app), "nurse")


def test_case_list_counts_are_kept_across_a_restart_and_follow_a_review(tmp_path, monkeypatch):
    import medextract.api as api

    first = _client(tmp_path)
    before = next(c for c in first.get("/api/cases").json()["cases"] if c["case_id"] == "mini-case")
    saved = tmp_path / "outputs" / "mini-case" / "summary.json"
    assert saved.is_file()

    # A new server reads the saved counts and does not run the rules again.
    def refuse(*_args, **_kwargs):
        raise AssertionError("the rules ran again")

    monkeypatch.setattr(api, "evaluate_rules", refuse)
    second = _restarted(tmp_path)
    again = next(c for c in second.get("/api/cases").json()["cases"] if c["case_id"] == "mini-case")
    assert again == before
    monkeypatch.undo()

    # A review changes the counts, and the saved file with them.
    medication_id = second.get("/api/cases/mini-case").json()["extraction"]["medications"][0]["id"]
    apply_decision(
        "mini-case", medication_id=medication_id, field="dose", action="approve", value=None,
        page=None, reviewer="nurse", outputs=tmp_path / "outputs", reviews=tmp_path / "review",
    )  # fmt: skip
    after = next(c for c in second.get("/api/cases").json()["cases"] if c["case_id"] == "mini-case")
    assert after["unconfirmed"] == before["unconfirmed"] - 1

    # After a new version of the code the list still shows the saved line at
    # once, without running the rules in the person's request.
    monkeypatch.setattr(api, "_CODE_STAMP", "another-version")
    monkeypatch.setattr(api, "evaluate_rules", refuse)
    third = _restarted(tmp_path)
    shown = next(c for c in third.get("/api/cases").json()["cases"] if c["case_id"] == "mini-case")
    assert shown == after and third.app.state.outdated_summaries == {"mini-case"}
    monkeypatch.undo()
    # The background pass works it out again and saves it under the new version.
    monkeypatch.setattr(api, "_CODE_STAMP", "another-version")
    ran = []
    real = api.evaluate_rules
    monkeypatch.setattr(api, "evaluate_rules", lambda e: ran.append(1) or real(e))
    third.app.state.warm_summaries(rest=0)
    assert ran == [1] and third.app.state.outdated_summaries == set()
    assert json.loads(saved.read_text())["key"][2] == "another-version"
    third.app.state.warm_summaries(rest=0)
    assert ran == [1]


def test_page_check_answers_are_kept_and_each_caller_gets_its_own_copy():
    from medextract.packet import _check_pages, check_pages

    pages = [(1, "Metformin 500 mg twice daily\nLisinopril 10 mg daily\nAspirin 81 mg daily\n")] * 1
    pages = [*pages, (2, pages[0][1])]
    _check_pages.cache_clear()
    one = check_pages(pages)
    one["copies"].clear()
    two = check_pages(pages)
    assert two["copies"] and _check_pages.cache_info().hits == 1
