"""The split between what goes to the insurance and what goes to the pharmacy."""

import csv
import io
import json

from medextract.handoff import RECIPIENTS, build_handoff, handoff_csv
from test_api_and_llm import _client, sign_in


def _packets(payload: dict) -> dict:
    return {item["id"]: item for item in payload["recipients"]}


def _flag_start_date(tmp_path) -> str:
    """Blank out the start date so it waits for review. Returns the medication id."""

    path = tmp_path / "outputs" / "mini-case" / "extraction.json"
    data = json.loads(path.read_text())
    med = data["medications"][0]
    med["start_date"].update(
        {
            "raw": None,
            "normalized": None,
            "validation_status": "needs_review",
            "review_required": True,
            "reasons": ["start date not found"],
        }
    )
    med.update({"validation_status": "needs_review", "review_required": True})
    path.write_text(json.dumps(data))
    return med["id"]


def test_each_recipient_gets_only_its_fields(sample_extractions):
    by_id, _destination = sample_extractions
    packets = _packets(build_handoff(by_id["case-hale-htn"]))
    insurance, pharmacy = packets["insurance"], packets["pharmacy"]

    assert [field["key"] for field in insurance["fields"]] == [
        "medication_name",
        "dose",
        "frequency",
        "start_date",
        "prescriber",
    ]
    assert [field["key"] for field in pharmacy["fields"]] == [
        "medication_name",
        "dose",
        "frequency",
        "prescriber",
    ]
    # The insurer gets the evidence: a start date and a page for every row.
    assert insurance["ready"] and all(item["page"] for item in insurance["ready"])
    assert all(item["values"]["start_date"] for item in insurance["ready"])
    # The pharmacy gets neither, and none of the claim's header lines.
    assert pharmacy["ready"]
    assert all(item["page"] is None for item in pharmacy["ready"])
    assert all("start_date" not in item["values"] for item in pharmacy["ready"])
    assert {fact["label"] for fact in pharmacy["facts"]} == {"Patient", "Date of birth"}
    assert "Record number" in {fact["label"] for fact in insurance["facts"]}
    # A header line the packet does not carry is named, not guessed.
    assert "Diagnosis" in insurance["missing_facts"]


def test_a_value_waiting_for_review_holds_back_only_who_needs_it(sample_extractions):
    by_id, _destination = sample_extractions
    # Two medications with no start date written. The pharmacy does not need
    # one, so it can have both. The insurer waits.
    packets = _packets(build_handoff(by_id["holdout-okafor-mixed"]))
    assert len(packets["pharmacy"]["ready"]) == 2 and packets["pharmacy"]["complete"]
    assert packets["insurance"]["ready"] == []
    assert not packets["insurance"]["complete"]
    assert all(
        item["reasons"] == ["Start date is waiting for review"]
        for item in packets["insurance"]["held"]
    )


def test_coverage_rules_go_to_the_insurance_only(sample_extractions):
    by_id, _destination = sample_extractions
    # The incomplete-order rule is about the request, not about dispensing.
    packets = _packets(build_handoff(by_id["case-adler-thyroid"]))
    assert "MED-005" in {flag["rule_id"] for flag in packets["insurance"]["flags"]}
    assert packets["pharmacy"]["flags"] == []
    # An interaction matters to both.
    scan = _packets(build_handoff(by_id["case-singh-scan"]))
    assert {flag["rule_id"] for flag in scan["insurance"]["flags"]} == {"MED-003"}
    assert {flag["rule_id"] for flag in scan["pharmacy"]["flags"]} == {"MED-003"}
    assert "step_therapy" not in RECIPIENTS["pharmacy"]["rule_types"]


def test_the_case_payload_carries_the_split_and_follows_review(tmp_path):
    client = _client(tmp_path)
    med_id = _flag_start_date(tmp_path)
    packets = _packets(client.get("/api/cases/mini-case").json()["handoff"])
    assert packets["insurance"]["held"][0]["reasons"] == ["Start date is waiting for review"]
    assert len(packets["pharmacy"]["ready"]) == 1

    # The reviewer says the date is not in the document. The insurer's row
    # goes out with the date blank. It is optional there.
    saved = client.post(
        "/api/cases/mini-case/decisions",
        json={"medication_id": med_id, "field": "start_date", "action": "reject"},
    ).json()
    insurance = _packets(saved["handoff"])["insurance"]
    assert insurance["held"] == [] and insurance["complete"]
    assert insurance["ready"][0]["values"]["start_date"] is None

    # A dose marked wrong is a required value gone, for both recipients.
    saved = client.post(
        "/api/cases/mini-case/decisions",
        json={"medication_id": med_id, "field": "dose", "action": "reject"},
    ).json()
    for packet in saved["handoff"]["recipients"]:
        assert packet["ready"] == []
        assert packet["held"][0]["reasons"] == ["Dose is missing"]

    # A medication marked wrong is not sent to anyone, and not held either.
    saved = client.post(
        "/api/cases/mini-case/decisions",
        json={"medication_id": med_id, "field": "medication_name", "action": "reject"},
    ).json()
    for packet in saved["handoff"]["recipients"]:
        assert packet["ready"] == [] and packet["held"] == []
        assert packet["removed"] == ["lisinopril"]
        assert not packet["complete"]


def test_download_has_the_recipients_columns_and_is_logged(tmp_path):
    client = _client(tmp_path, user="adjuster")
    insurance = client.get("/api/cases/mini-case/handoff/insurance.csv")
    assert insurance.status_code == 200
    assert insurance.headers["content-type"].startswith("text/csv")
    assert 'filename="mini-case-insurance.csv"' in insurance.headers["content-disposition"]
    assert insurance.headers["cache-control"] == "private, no-store"
    rows = list(csv.DictReader(io.StringIO(insurance.text)))
    assert rows == [
        {
            "case_id": "mini-case",
            "patient": "",
            "record_number": "",
            "date_of_birth": "",
            "diagnosis": "",
            "requesting_provider": "",
            "request_date": "",
            "medication": "lisinopril",
            "dose": "10 mg",
            "frequency": "once daily",
            "start_date": "2024-01-15",
            "prescriber": "Dr. Elena Cho",
            "source_page": "1",
        }
    ]
    pharmacy = list(
        csv.DictReader(io.StringIO(client.get("/api/cases/mini-case/handoff/pharmacy.csv").text))
    )
    assert list(pharmacy[0]) == [
        "case_id",
        "patient",
        "date_of_birth",
        "medication",
        "dose",
        "frequency",
        "prescriber",
    ]

    log = sign_in(client, "admin").get("/api/access-log").json()["entries"]
    exports = [(item["user"], item["detail"]) for item in log if item["action"] == "export"]
    assert exports == [("adjuster", "insurance"), ("adjuster", "pharmacy")]


def test_download_needs_a_session_and_a_known_recipient(tmp_path):
    client = _client(tmp_path, user=None)
    assert client.get("/api/cases/mini-case/handoff/insurance.csv").status_code == 401
    sign_in(client, "nurse")
    assert client.get("/api/cases/mini-case/handoff/employer.csv").status_code == 404
    assert client.get("/api/cases/no-such-case/handoff/pharmacy.csv").status_code == 404


def test_download_leaves_out_what_is_held_and_defuses_formulas(sample_extractions):
    by_id, _destination = sample_extractions
    # Nothing is ready for the insurer on this case, so only the header is written.
    assert len(handoff_csv(by_id["holdout-okafor-mixed"], "insurance").splitlines()) == 1
    assert len(handoff_csv(by_id["holdout-okafor-mixed"], "pharmacy").splitlines()) == 3

    extraction = by_id["case-hale-htn"]
    med = extraction.medications[0]
    risky = med.prescriber.model_copy(update={"normalized": '=HYPERLINK("http://x")', "raw": None})
    tampered = extraction.model_copy(
        update={
            "medications": [
                med.model_copy(update={"prescriber": risky}),
                *extraction.medications[1:],
            ]
        }
    )
    first = next(csv.DictReader(io.StringIO(handoff_csv(tampered, "pharmacy"))))
    assert first["prescriber"].startswith("'=")


def test_copying_a_list_is_logged_like_a_download(tmp_path):
    client = _client(tmp_path, user="adjuster")
    assert client.post("/api/cases/mini-case/handoff/pharmacy/copied").json() == {"ok": True}
    assert client.post("/api/cases/mini-case/handoff/employer/copied").status_code == 404
    assert client.post("/api/cases/no-such-case/handoff/pharmacy/copied").status_code == 404

    log = sign_in(client, "admin").get("/api/access-log").json()["entries"]
    copies = [
        (item["user"], item["case_id"], item["detail"]) for item in log if item["action"] == "copy"
    ]
    assert copies == [("adjuster", "mini-case", "pharmacy")]

    signed_out = _client(tmp_path, user=None)
    assert signed_out.post("/api/cases/mini-case/handoff/pharmacy/copied").status_code == 401


def test_preview_matches_what_a_save_stores(tmp_path):
    client = _client(tmp_path, user="nurse")

    def preview(field: str, value: str):
        response = client.post("/api/normalize", json={"field": field, "value": value})
        assert response.status_code == 200
        return response.json()["normalized"]

    # Numeric dates are read month first.
    assert preview("start_date", "3/4/2024") == "2024-03-04"
    assert preview("start_date", "soon") is None
    assert preview("dose", "10mg") == "10 mg"

    medication = client.get("/api/cases/mini-case").json()["extraction"]["medications"][0]
    saved = client.post(
        "/api/cases/mini-case/decisions",
        json={
            "medication_id": medication["id"],
            "field": "start_date",
            "action": "edit",
            "value": "3/4/2024",
        },
    ).json()
    assert saved["extraction"]["medications"][0]["start_date"]["normalized"] == preview(
        "start_date", "3/4/2024"
    )

    assert client.post("/api/normalize", json={"field": "color", "value": "x"}).status_code == 422
    too_long = client.post("/api/normalize", json={"field": "dose", "value": "9" * 501})
    assert too_long.status_code == 422
    # The typed text must not travel in the URL, where server logs would keep it.
    assert client.get("/api/normalize", params={"field": "dose", "value": "1"}).status_code == 405
    # Only a role that can change values may ask.
    adjuster = _client(tmp_path, user="adjuster")
    assert adjuster.post("/api/normalize", json={"field": "dose", "value": "1"}).status_code == 403
