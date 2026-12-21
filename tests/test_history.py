"""The medication history: one dated line of events per drug across a file."""

from pathlib import Path

from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas

from medextract.api import create_app
from medextract.history import build_history
from medextract.pipeline import extract_pdf, write_outputs
from test_api_and_llm import sign_in


def _pdf(path: Path, pages: list[list[str]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    pdf = canvas.Canvas(str(path), pagesize=(612, 792))
    for lines in pages:
        pdf.setFont("Times-Roman", 11)
        y = 720
        for line in ["SYNTHETIC FICTIONAL DOCUMENT — NOT A REAL PATIENT", *lines]:
            pdf.drawString(48, y, line)
            y -= 16
        pdf.showPage()
    pdf.save()
    return path


def _history(tmp_path: Path, pages: list[list[str]]) -> dict:
    extraction = extract_pdf(_pdf(tmp_path / "h.pdf", pages), provider="offline", case_id="h")
    return build_history(extraction)


def _drug(history: dict, name: str) -> dict:
    return next(drug for drug in history["drugs"] if drug["name"] == name)


def _kinds(drug: dict) -> list[str]:
    return [event["kind"] for event in drug["events"]]


def test_sample_packet_history(sample_extractions):
    by_id, _destination = sample_extractions
    history = build_history(by_id["history-moreno-back"])
    assert {drug["name"] for drug in history["drugs"]} == {
        "oxycodone",
        "gabapentin",
        "lorazepam",
        "cyclobenzaprine",
        "ibuprofen",
    }

    oxycodone = _drug(history, "oxycodone")
    assert [(e["kind"], e["date"], e["dose"], e["page"]) for e in oxycodone["events"]] == [
        ("started", "2025-03-10", "5 mg", 2),
        ("raised", "2025-04-21", "10 mg", 3),
        ("lowered", "2025-06-09", "5 mg", 4),
        ("lowered", "2025-09-15", "5 mg", 6),
    ]
    assert [e["basis"] for e in oxycodone["events"]] == [
        "stated",
        "stated",
        "stated",
        "worked_out",
    ]
    # Only the change no page states carries a check.
    assert [bool(e["check"]) for e in oxycodone["events"]] == [False, False, False, True]
    assert oxycodone["current"] == {"dose": "5 mg", "frequency": "every 12 hours as needed"}
    assert oxycodone["events"][2]["prescriber"] == "Dr. Marcus Webb"
    # The same order seen again on a later page is not a new event.
    assert [also["page"] for also in oxycodone["events"][2]["also"]] == [5]

    gabapentin = _drug(history, "gabapentin")
    assert _kinds(gabapentin) == ["started", "raised", "differs"]
    assert gabapentin["current"]["dose"] == "600 mg"
    assert len(gabapentin["conflicts"]) == 1
    assert "Dr. Marcus Webb" in gabapentin["conflicts"][0]
    assert "Dr. Priya Nair" in gabapentin["conflicts"][0]

    # A stop written without a dose beside it still ends the line.
    cyclobenzaprine = _drug(history, "cyclobenzaprine")
    assert _kinds(cyclobenzaprine) == ["started", "stopped"]
    assert cyclobenzaprine["status"] == "stopped"
    assert cyclobenzaprine["events"][1]["date"] == "2025-06-09"
    assert _drug(history, "ibuprofen")["status"] == "stopped"

    lorazepam = _drug(history, "lorazepam")
    assert _kinds(lorazepam) == ["started"]
    assert "different start dates" in lorazepam["conflicts"][0]

    # What needs a person comes first.
    flags = [drug["needs_check"] for drug in history["drugs"]]
    assert flags == sorted(flags, reverse=True)
    assert history["check_count"] == 3


def test_history_flags_stopped_and_replaced_rows_for_a_person(sample_extractions):
    by_id, _destination = sample_extractions
    medications = {med.id: med for med in by_id["history-moreno-back"].medications}
    stopped = medications["cyclobenzaprine-p2"]
    assert stopped.review_required
    assert any("says this was stopped" in reason for reason in stopped.medication_name.reasons)
    earlier = medications["gabapentin-p3"]
    assert any("latest dose" in reason for reason in earlier.dose.reasons)
    current = medications["gabapentin-p6"]
    assert not any("latest dose" in reason for reason in current.dose.reasons)
    assert not medications["lorazepam-p6"].review_required


def test_one_dose_everywhere_is_one_line(sample_extractions):
    by_id, _destination = sample_extractions
    history = build_history(by_id["case-okonkwo-dm"])
    metformin = _drug(history, "metformin")
    assert metformin["events"][0]["kind"] == "started"
    assert metformin["events"][0]["date"] == "2023-03-02"
    assert metformin["events"][0]["dose"] == "1000 mg"
    assert [also["page"] for also in metformin["events"][0]["also"]] == [3]
    # "HOLD metformin this week if vomiting" is an instruction, not a hold.
    assert metformin["status"] == "active"
    assert metformin["changes"] == 0
    ibuprofen = _drug(history, "ibuprofen")
    assert ibuprofen["status"] == "mentioned"
    assert "not prescribed" in ibuprofen["events"][0]["note"]


def test_stops_and_changes_in_other_layouts(sample_extractions):
    by_id, _destination = sample_extractions
    ito = build_history(by_id["messy-ito-discharge"])
    furosemide = _drug(ito, "furosemide")
    assert _kinds(furosemide) == ["raised"]
    assert furosemide["events"][0]["earlier_dose"] == "40 mg"
    assert furosemide["events"][0]["basis"] == "stated"
    assert _drug(ito, "aspirin")["status"] == "stopped"
    # "replaced by apixaban" does not stop apixaban.
    assert _drug(ito, "apixaban")["status"] == "active"

    # A table whose cells come out one per line still gives one line per drug.
    ruiz = build_history(by_id["messy-ruiz-table"])
    assert _drug(ruiz, "gabapentin")["events"][0]["date"] == "2025-11-20"
    assert _drug(ruiz, "duloxetine")["status"] == "stopped"

    hale = build_history(by_id["case-hale-htn"])
    metoprolol = _drug(hale, "metoprolol")
    assert metoprolol["status"] == "stopped"
    assert metoprolol["events"][0]["date"] == "2024-08-01"
    # The fax copy of the aspirin line is the same order, not a second event.
    assert _kinds(_drug(hale, "aspirin")) == ["started"]


def test_unstated_change_by_the_same_provider_is_worked_out(tmp_path):
    history = _history(
        tmp_path,
        [
            ["Date of service: January 5, 2025", "Lisinopril 10 mg by mouth once daily."],
            ["Date of service: March 9, 2025", "Lisinopril 20 mg by mouth once daily."],
        ],
    )
    lisinopril = _drug(history, "lisinopril")
    assert _kinds(lisinopril) == ["listed", "raised"]
    raised = lisinopril["events"][1]
    assert raised["basis"] == "worked_out"
    assert raised["earlier_dose"] == "10 mg"
    assert "pages 1 and 2" in raised["check"][0]
    assert lisinopril["needs_check"]


def test_wording_that_disagrees_with_the_numbers_is_flagged(tmp_path):
    history = _history(
        tmp_path,
        [
            ["Date of service: January 5, 2025", "Started sertraline 100 mg by mouth once daily."],
            ["Date of service: March 9, 2025", "Increased sertraline to 50 mg once daily."],
        ],
    )
    event = _drug(history, "sertraline")["events"][1]
    assert event["kind"] == "lowered"
    assert "says the dose was raised" in event["check"][0]


def test_drug_seen_after_a_stop_asks_which_page_is_later(tmp_path):
    history = _history(
        tmp_path,
        [
            ["Date of service: January 5, 2025", "Stopped ibuprofen."],
            ["Ibuprofen 400 mg by mouth three times daily."],
        ],
    )
    ibuprofen = _drug(history, "ibuprofen")
    assert _kinds(ibuprofen) == ["stopped", "restarted"]
    assert any("order is a guess" in reason for reason in ibuprofen["events"][1]["check"])


def test_a_drug_named_without_a_dose_or_a_stop_is_not_an_event(tmp_path):
    history = _history(
        tmp_path,
        [["She has taken metformin for two years.", "Lisinopril 10 mg by mouth once daily."]],
    )
    assert [drug["name"] for drug in history["drugs"]] == ["lisinopril"]


def test_history_follows_a_corrected_name_and_is_served(tmp_path):
    pdf = _pdf(
        tmp_path / "samples" / "h.pdf",
        [
            ["Date of service: January 5, 2025", "Started zolpidem 5 mg by mouth at bedtime."],
            ["Date of service: March 9, 2025", "Increased zolpidem to 10 mg at bedtime."],
        ],
    )
    write_outputs(extract_pdf(pdf, provider="offline", case_id="h"), tmp_path / "outputs")
    assert (tmp_path / "outputs" / "h" / "history.json").is_file()
    client = sign_in(
        TestClient(
            create_app(
                root=tmp_path,
                outputs=tmp_path / "outputs",
                reviews=tmp_path / "review",
                samples=tmp_path / "samples",
                inbox=tmp_path / "inbox",
            )
        ),
        "nurse",
    )
    body = client.get("/api/cases/h").json()
    drug = body["history"]["drugs"][0]
    assert drug["name"] == "zolpidem"
    assert [event["kind"] for event in drug["events"]] == ["started", "raised"]
    assert drug["medication_ids"]

    saved = client.post(
        "/api/cases/h/decisions",
        json={
            "medication_id": drug["medication_ids"][0],
            "field": "medication_name",
            "action": "edit",
            "value": "trazodone",
        },
    ).json()
    renamed = saved["history"]["drugs"][0]
    assert renamed["name"] == "trazodone"
    assert [event["kind"] for event in renamed["events"]] == ["started", "raised"]


# The next two tests reproduce a failure a clinician reported in another tool:
# an AI draft said "held" where the signed note said "discontinued".


def test_held_is_never_reworded_as_stopped(tmp_path):
    history = _history(
        tmp_path,
        [
            [
                "Date of service: January 5, 2025",
                "Warfarin 5 mg by mouth once daily.",
                "Held warfarin.",
            ]
        ],
    )
    warfarin = _drug(history, "warfarin")
    assert _kinds(warfarin) == ["listed", "held"]
    assert warfarin["status"] == "on_hold"
    assert warfarin["events"][1]["label"] == "On hold"
    assert warfarin["events"][1]["wording"] == "held"


def test_draft_that_says_held_does_not_outrank_final_that_says_discontinued(tmp_path):
    history = _history(
        tmp_path,
        [
            ["Date of service: January 5, 2025", "Warfarin 5 mg by mouth once daily."],
            # The final note comes first in the file, the draft after it.
            ["Date of service: February 2, 2025", "Warfarin was discontinued."],
            ["DRAFT - not yet signed", "Date of service: February 2, 2025", "Held warfarin."],
        ],
    )
    warfarin = _drug(history, "warfarin")
    assert warfarin["status"] == "stopped"
    held = next(event for event in warfarin["events"] if event["kind"] == "held")
    stopped = next(event for event in warfarin["events"] if event["kind"] == "stopped")
    assert held["draft"] and not stopped["draft"]
    assert stopped["wording"] == "discontinued"
    assert any("marked as a draft" in reason for reason in held["check"])
    assert any("not the same" in conflict for conflict in warfarin["conflicts"])
    assert warfarin["needs_check"]


# -- confirming a history check ------------------------------------------------


def _history_client(tmp_path, destination, user="nurse"):
    from fastapi.testclient import TestClient

    from medextract.api import create_app
    from test_api_and_llm import sign_in

    app = create_app(
        root=tmp_path, outputs=destination, reviews=tmp_path / "review", inbox=tmp_path / "inbox"
    )
    return sign_in(TestClient(app), user)


def _open_checks(history):
    return [
        (drug["name"], check)
        for drug in history["drugs"]
        for check in drug["checks"]
        if not check["settled"]
    ]


def test_every_history_check_has_a_key_and_starts_open(tmp_path, sample_extractions):
    _by_id, destination = sample_extractions
    history = _history_client(tmp_path, destination).get("/api/cases/history-moreno-back").json()[
        "history"
    ]
    checks = [check for drug in history["drugs"] for check in drug["checks"]]
    assert checks and all(not check["settled"] for check in checks)
    assert len({check["key"] for check in checks}) == len(checks)
    assert history["open_checks"] == len(checks)
    assert history["settled_checks"] == 0
    # A disagreement between two providers is a check like any other.
    gabapentin = next(drug for drug in history["drugs"] if drug["name"] == "gabapentin")
    assert any("Two providers give different doses" in c["text"] for c in gabapentin["checks"])
    # A drug with nothing to check has an empty list and no flag.
    quiet = [drug for drug in history["drugs"] if not drug["checks"]]
    assert quiet and all(not drug["needs_check"] for drug in quiet)


def test_confirming_each_check_clears_the_drug_and_names_the_person(tmp_path, sample_extractions):
    _by_id, destination = sample_extractions
    client = _history_client(tmp_path, destination)
    url = "/api/cases/history-moreno-back"
    history = client.get(url).json()["history"]
    before = history["check_count"]
    name, _check = _open_checks(history)[0]
    mine = [check for drug, check in _open_checks(history) if drug == name]
    for index, check in enumerate(mine):
        body = client.post(
            f"{url}/history-checks", json={"key": check["key"], "action": "confirm"}
        ).json()
        drug = next(item for item in body["history"]["drugs"] if item["name"] == name)
        # The drug keeps its flag until its last check is settled.
        assert drug["needs_check"] is (index < len(mine) - 1)
        assert body["event"]["action"] == "confirm_check"
    settled = next(item for item in body["history"]["drugs"] if item["name"] == name)["checks"]
    assert all(c["settled"] and c["settled_by"] == "nurse" and c["settled_at"] for c in settled)
    assert body["history"]["check_count"] == before - 1
    # Nothing was removed: the events and their check wording are still there.
    assert client.get(url).json()["history"]["settled_checks"] == len(mine)


def test_a_confirmed_check_can_be_reopened_and_a_reset_reopens_all(tmp_path, sample_extractions):
    _by_id, destination = sample_extractions
    client = _history_client(tmp_path, destination)
    url = "/api/cases/history-moreno-back"
    checks = _open_checks(client.get(url).json()["history"])
    total = len(checks)
    for _name, check in checks[:2]:
        client.post(f"{url}/history-checks", json={"key": check["key"], "action": "confirm"})
    body = client.post(
        f"{url}/history-checks", json={"key": checks[0][1]["key"], "action": "reopen"}
    ).json()
    assert body["history"]["open_checks"] == total - 1
    assert body["event"]["action"] == "reopen_check"
    # Starting the review over reopens every check, like every other decision.
    assert client.post(f"{url}/reset").json()["history"]["open_checks"] == total


def test_only_a_reviewer_can_confirm_and_an_unknown_check_is_refused(
    tmp_path, sample_extractions
):
    _by_id, destination = sample_extractions
    url = "/api/cases/history-moreno-back"
    nurse = _history_client(tmp_path, destination)
    key = _open_checks(nurse.get(url).json()["history"])[0][1]["key"]
    adjuster = _history_client(tmp_path, destination, "adjuster")
    refused = adjuster.post(f"{url}/history-checks", json={"key": key, "action": "confirm"})
    assert refused.status_code == 403
    gone = nurse.post(f"{url}/history-checks", json={"key": "0" * 16, "action": "confirm"})
    assert gone.status_code == 409
    malformed = nurse.post(f"{url}/history-checks", json={"key": "x", "action": "confirm"})
    assert malformed.status_code == 422
    assert nurse.get(url).json()["history"]["settled_checks"] == 0


def test_the_review_record_lists_only_open_checks_and_logs_the_confirmation(
    tmp_path, sample_extractions
):
    from medextract.record import build_record, record_pdf

    _by_id, destination = sample_extractions
    client = _history_client(tmp_path, destination)
    url = "/api/cases/history-moreno-back"
    name, check = _open_checks(client.get(url).json()["history"])[0]

    def open_history_items():
        record = build_record(
            "history-moreno-back", outputs=destination, reviews=tmp_path / "review"
        )
        items = [i for i in record["open_items"] if i["kind"] == "Medication history"]
        return record, [item["text"] for item in items]

    _record, before = open_history_items()
    assert f"{name}: {check['text']}" in before
    client.post(f"{url}/history-checks", json={"key": check["key"], "action": "confirm"})
    record, after = open_history_items()
    assert f"{name}: {check['text']}" not in after
    assert len(after) == len(before) - 1
    line = record["log"][-1]
    assert line["by"] == "nurse"
    assert line["action_label"] == "checked an item against its page"
    assert line["to"] == f"{name}: {check['text']}"
    assert record_pdf(record).startswith(b"%PDF")
