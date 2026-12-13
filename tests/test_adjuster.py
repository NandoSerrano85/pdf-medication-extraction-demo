"""The adjuster screen's data: request facts, routing, and who may route."""

import json

from medextract.facts import case_facts
from test_api_and_llm import _client, sign_in


def _med(client) -> dict:
    return client.get("/api/cases/mini-case").json()["extraction"]["medications"][0]


def test_request_facts_cite_their_page(sample_extractions):
    by_id, _destination = sample_extractions
    facts = {item["label"]: item for item in case_facts(by_id["case-hale-htn"])}
    assert facts["Patient"]["value"] == "Morgan Hale"
    assert facts["Requesting provider"]["value"] == "Dr. Elena Cho"
    assert facts["Request date"]["value"] == "November 2, 2025"
    assert all(item["page"] == 1 and item["source_text"] for item in facts.values())
    # Read from OCR text on a packet with no text layer.
    scanned = {item["label"]: item["value"] for item in case_facts(by_id["case-singh-scan"])}
    assert scanned["Patient"] == "Noel Singh"
    # A label the packet does not carry is absent, not guessed.
    assert "Diagnosis" not in facts


def test_a_new_case_is_not_routed(tmp_path):
    client = _client(tmp_path, user="adjuster")
    detail = client.get("/api/cases/mini-case").json()
    assert detail["route"]["status"] == "new"
    assert detail["facts"] == []
    assert client.get("/api/cases").json()["cases"][0]["route"] == "new"


def test_adjuster_routes_a_case_and_it_is_audited(tmp_path):
    client = _client(tmp_path, user="adjuster")
    sent = client.post(
        "/api/cases/mini-case/route",
        json={"status": "clinical_review", "note": "  Please confirm   the dose. "},
    )
    assert sent.status_code == 200
    route = sent.json()["route"]
    assert route["status"] == "clinical_review"
    assert route["note"] == "Please confirm the dose."
    assert route["by"] == "adjuster"
    event = sent.json()["audit"][-1]
    assert event["action"] == "route"
    assert event["reviewer"] == "adjuster"
    assert event["old_value"] == "new"
    assert event["new_value"] == "clinical_review: Please confirm the dose."
    assert client.get("/api/cases").json()["cases"][0]["route"] == "clinical_review"

    ready = client.post("/api/cases/mini-case/route", json={"status": "ready"})
    assert ready.status_code == 200
    assert ready.json()["audit"][-1]["old_value"] == "clinical_review"


def test_only_the_adjuster_role_can_route(tmp_path):
    client = _client(tmp_path, user="nurse")
    refused = client.post("/api/cases/mini-case/route", json={"status": "clinical_review"})
    assert refused.status_code == 403
    assert sign_in(client, "admin").post(
        "/api/cases/mini-case/route", json={"status": "ready"}
    ).status_code == 403
    assert client.get("/api/cases/mini-case").json()["route"]["status"] == "new"


def test_route_rejects_unknown_status_and_long_notes(tmp_path):
    client = _client(tmp_path, user="adjuster")
    assert client.post(
        "/api/cases/mini-case/route", json={"status": "approved"}
    ).status_code == 422
    assert client.post(
        "/api/cases/mini-case/route", json={"status": "ready", "note": "x" * 5000}
    ).status_code == 422
    assert client.post(
        "/api/cases/no-such-case/route", json={"status": "ready"}
    ).status_code == 404


def test_evidence_cannot_be_marked_ready_while_values_wait_for_review(tmp_path):
    # Blank out the start date so the medication is flagged for review.
    path = tmp_path / "outputs" / "mini-case" / "extraction.json"
    client = _client(tmp_path, user="adjuster")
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

    blocked = client.post("/api/cases/mini-case/route", json={"status": "ready"})
    assert blocked.status_code == 409
    assert "waiting for clinical review" in blocked.json()["detail"]
    assert client.post(
        "/api/cases/mini-case/route", json={"status": "clinical_review"}
    ).status_code == 200

    nurse = sign_in(client, "nurse")
    nurse.post(
        "/api/cases/mini-case/decisions",
        json={"medication_id": med["id"], "field": "start_date", "action": "reject"},
    )
    adjuster = sign_in(client, "adjuster")
    assert adjuster.post("/api/cases/mini-case/route", json={"status": "ready"}).status_code == 200


def test_reset_keeps_the_route(tmp_path):
    client = _client(tmp_path, user="adjuster")
    client.post("/api/cases/mini-case/route", json={"status": "clinical_review"})
    nurse = sign_in(client, "nurse")
    assert nurse.post("/api/cases/mini-case/reset").json()["route"]["status"] == "clinical_review"
