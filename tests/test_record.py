"""The review record: who decided what, when, what changed, and the page it rests on."""

import csv
import io
import json

from medextract.record import build_record, fingerprint, record_csv, record_pdf
from test_api_and_llm import _client, sign_in


def _decide(client, medication_id, field, action, value=None):
    response = client.post(
        "/api/cases/mini-case/decisions",
        json={"medication_id": medication_id, "field": field, "action": action, "value": value},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _record(tmp_path, **extra):
    return build_record(
        "mini-case", outputs=tmp_path / "outputs", reviews=tmp_path / "review", **extra
    )


def _row(record, field):
    return next(row for row in record["values"] if row["field"] == field)


def _med(client):
    return client.get("/api/cases/mini-case").json()["extraction"]["medications"][0]["id"]


def test_record_before_any_review_shows_every_value_with_its_page(tmp_path):
    _client(tmp_path)
    record = _record(tmp_path, title="Mini case", exported_by="nurse")
    assert record["summary"]["decisions"] == 0
    assert record["summary"]["people"] == []
    dose = _row(record, "dose")
    assert dose["read_value"] == dose["final_value"] == "10 mg"
    assert dose["standing"] == "as_read"
    assert dose["page"] == 1
    assert "Lisinopril" in dose["source_text"]
    assert dose["by"] is None
    assert record["log"] == []


def test_record_shows_who_confirmed_corrected_and_marked_wrong(tmp_path):
    client = _client(tmp_path)
    med = _med(client)
    _decide(client, med, "medication_name", "approve")
    _decide(client, med, "dose", "edit", "20 mg")
    _decide(client, med, "frequency", "reject")
    record = _record(tmp_path)

    name, dose, frequency = (_row(record, f) for f in ("medication_name", "dose", "frequency"))
    assert (name["standing"], name["by"]) == ("approved", "nurse")
    # The software's first reading stays beside the corrected value.
    assert (dose["read_value"], dose["final_value"], dose["standing"]) == (
        "10 mg",
        "20 mg",
        "edited",
    )
    assert dose["by"] == "nurse" and dose["at"]
    assert frequency["standing_label"] == "Marked wrong by a person"
    assert record["summary"]["approved"] == 1
    assert record["summary"]["edited"] == 1
    assert record["summary"]["rejected"] == 1
    assert record["summary"]["people"] == ["nurse"]
    assert [line["action_label"] for line in record["log"]] == [
        "confirmed",
        "corrected",
        "marked wrong",
    ]
    assert (record["log"][1]["from"], record["log"][1]["to"]) == ("10 mg", "20 mg")


def test_an_undone_decision_no_longer_stands_but_stays_in_the_log(tmp_path):
    client = _client(tmp_path)
    med = _med(client)
    _decide(client, med, "dose", "edit", "20 mg")
    _decide(client, med, "dose", "undo")
    record = _record(tmp_path)
    dose = _row(record, "dose")
    assert (dose["final_value"], dose["standing"], dose["by"]) == ("10 mg", "as_read", None)
    assert [line["action"] for line in record["log"]] == ["edit", "undo"]


def test_starting_over_voids_earlier_decisions_but_keeps_them_in_the_log(tmp_path):
    client = _client(tmp_path)
    med = _med(client)
    _decide(client, med, "dose", "approve")
    assert client.post("/api/cases/mini-case/reset").status_code == 200
    record = _record(tmp_path)
    assert _row(record, "dose")["standing"] == "as_read"
    assert _row(record, "dose")["by"] is None
    assert [line["action"] for line in record["log"]] == ["approve", "reset"]


def test_open_rule_flags_are_listed_with_their_pages(tmp_path):
    client = _client(tmp_path)
    _decide(client, _med(client), "dose", "edit", "100 mg")
    record = _record(tmp_path)
    kinds = {item["kind"] for item in record["open_items"]}
    assert "Medication rule" in kinds
    rule = next(item for item in record["open_items"] if item["kind"] == "Medication rule")
    assert rule["text"].startswith("MED-001")
    assert rule["pages"] == [1]


def test_fingerprints_change_when_the_record_or_the_reading_changes(tmp_path):
    client = _client(tmp_path)
    before = _record(tmp_path)
    assert before["record_fingerprint"] == fingerprint(before)
    assert len(before["machine_fingerprint"]) == 64

    _decide(client, _med(client), "dose", "approve")
    after = _record(tmp_path)
    # A decision changes the record, never the software's own reading.
    assert after["record_fingerprint"] != before["record_fingerprint"]
    assert after["machine_fingerprint"] == before["machine_fingerprint"]

    tampered = {**after, "values": [{**after["values"][0], "final_value": "changed"}]}
    assert fingerprint(tampered) != after["record_fingerprint"]


def test_csv_has_one_row_per_value_and_cannot_run_a_formula(tmp_path):
    client = _client(tmp_path)
    _decide(client, _med(client), "prescriber", "edit", "=HYPERLINK(1)")
    rows = list(csv.reader(io.StringIO(record_csv(_record(tmp_path)))))
    assert rows[0][:5] == ["Medication", "Value", "Read by the software", "Final", "Standing"]
    prescriber = next(row for row in rows if row[1] == "Prescriber")
    assert prescriber[3].startswith("'=")
    assert prescriber[4] == "Corrected by a person"


def test_pdf_is_a_pdf(tmp_path):
    _client(tmp_path)
    assert record_pdf(_record(tmp_path, title="Mini <case> & co")).startswith(b"%PDF")


def test_downloads_are_signed_in_only_logged_and_never_cached(tmp_path):
    client = _client(tmp_path)
    kinds = (("pdf", "application/pdf"), ("csv", "text/csv"), ("json", "application/json"))
    for kind, media in kinds:
        response = client.get(f"/api/cases/mini-case/record.{kind}")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith(media)
        assert "mini-case-review-record" in response.headers["content-disposition"]
        assert response.headers["cache-control"] == "private, no-store"
    record = client.get("/api/cases/mini-case/record.json").json()
    assert record["exported_by"] == "nurse"
    assert client.get("/api/cases/mini-case/record.docx").status_code == 404
    assert client.get("/api/cases/no-such-case/record.pdf").status_code == 404

    log = sign_in(client, "admin").get("/api/access-log").json()
    exports = [e for e in log["entries"] if e["action"] == "export"]
    assert exports and all(e["detail"] == "review record" for e in exports)

    client.post("/api/logout")
    assert client.get("/api/cases/mini-case/record.pdf").status_code == 401


def test_an_adjuster_can_download_the_record_but_it_names_them(tmp_path):
    client = _client(tmp_path, user="adjuster")
    record = client.get("/api/cases/mini-case/record.json").json()
    assert record["exported_by"] == "adjuster"
    assert json.dumps(record)
