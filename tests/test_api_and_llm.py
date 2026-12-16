import json
from pathlib import Path

from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas

from medextract.api import create_app
from medextract.pipeline import extract_pdf, write_outputs


def write_mini_pdf(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pdf = canvas.Canvas(str(path), pagesize=(612, 792))
    pdf.setFont("Times-Roman", 11)
    pdf.drawString(48, 720, "SYNTHETIC FICTIONAL DOCUMENT — NOT A REAL PATIENT")
    pdf.drawString(48, 680, "1. Lisinopril 10 mg by mouth once daily.")
    pdf.drawString(48, 664, "Start date: January 15, 2024. Prescriber: Dr. Elena Cho.")
    pdf.save()


PASSWORDS = {"adjuster": "adjuster-demo", "nurse": "nurse-demo", "admin": "admin-demo"}


def sign_in(client: TestClient, username: str) -> TestClient:
    response = client.post(
        "/api/login", json={"username": username, "password": PASSWORDS[username]}
    )
    assert response.status_code == 200, response.text
    return client


def _client(tmp_path: Path, user: str | None = "nurse") -> TestClient:
    pdf = tmp_path / "samples" / "mini-case.pdf"
    write_mini_pdf(pdf)
    (tmp_path / "samples" / "manifest.json").write_text(
        json.dumps(
            {
                "synthetic": True,
                "cases": [
                    {
                        "case_id": "mini-case",
                        "file": "mini-case.pdf",
                        "title": "Mini case",
                        "summary": "One typed order.",
                        "synthetic": True,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    extraction = extract_pdf(pdf, provider="offline", case_id="mini-case")
    write_outputs(extraction, tmp_path / "outputs")
    app = create_app(
        root=tmp_path,
        outputs=tmp_path / "outputs",
        reviews=tmp_path / "review",
        samples=tmp_path / "samples",
        inbox=tmp_path / "inbox",
    )
    client = TestClient(app)
    return sign_in(client, user) if user else client


def test_review_edit_is_audited(tmp_path):
    client = _client(tmp_path)
    listed = client.get("/api/cases")
    assert listed.status_code == 200
    assert listed.json()["cases"][0]["case_id"] == "mini-case"
    detail = client.get("/api/cases/mini-case").json()
    med = detail["extraction"]["medications"][0]
    assert med["dose"]["normalized"] == "10 mg"
    assert med["dose"]["page"] == 1
    response = client.post(
        "/api/cases/mini-case/decisions",
        headers={"X-Reviewer": "someone-else"},
        json={
            "medication_id": med["id"],
            "field": "dose",
            "action": "edit",
            "value": "20 mg",
        },
    )
    assert response.status_code == 200
    body = response.json()
    updated = body["extraction"]["medications"][0]["dose"]
    assert updated["normalized"] == "20 mg"
    assert updated["human_status"] == "edited"
    assert updated["page"] == 1
    audit = body["audit"][-1]
    # The name comes from the session. A header cannot claim another one.
    assert audit["reviewer"] == "nurse"
    assert audit["action"] == "edit"
    assert audit["old_value"] == "10 mg"
    assert audit["new_value"] == "20 mg"
    assert (tmp_path / "review" / "audit.jsonl").is_file()

    approved = client.post(
        "/api/cases/mini-case/decisions",
        json={"medication_id": med["id"], "field": "dose", "action": "approve"},
    )
    assert approved.json()["extraction"]["medications"][0]["dose"]["human_status"] == "approved"
    rejected = client.post(
        "/api/cases/mini-case/decisions",
        json={"medication_id": med["id"], "field": "prescriber", "action": "reject"},
    )
    prescriber = rejected.json()["extraction"]["medications"][0]["prescriber"]
    assert prescriber["human_status"] == "rejected"

    reset = client.post("/api/cases/mini-case/reset")
    assert reset.status_code == 200
    assert reset.json()["extraction"]["medications"][0]["dose"]["normalized"] == "10 mg"
    assert reset.json()["audit"][-1]["action"] == "reset"


def test_undo_restores_the_machine_value_and_finish_count(tmp_path):
    client = _client(tmp_path)
    before = client.get("/api/cases/mini-case").json()["extraction"]["medications"][0]
    listed = client.get("/api/cases").json()["cases"][0]
    assert listed["unconfirmed"] == 5 * listed["medication_count"]

    def decide(action, **extra):
        response = client.post(
            "/api/cases/mini-case/decisions",
            json={"medication_id": before["id"], "field": "dose", "action": action, **extra},
        )
        assert response.status_code == 200
        return response.json()

    decide("edit", value="20 mg")
    assert client.get("/api/cases").json()["cases"][0]["unconfirmed"] == listed["unconfirmed"] - 1
    body = decide("undo")
    assert body["extraction"]["medications"][0]["dose"] == before["dose"]
    assert body["extraction"]["medications"][0]["review_required"] == before["review_required"]
    assert body["audit"][-1]["action"] == "undo"
    assert body["audit"][-1]["old_value"] == "20 mg"
    assert body["audit"][-1]["new_value"] == "10 mg"
    assert client.get("/api/cases").json()["cases"][0]["unconfirmed"] == listed["unconfirmed"]


def test_bad_case_id_is_rejected(tmp_path):
    client = _client(tmp_path)
    # Starlette collapses ".." before routing. A bad id that still matches the path.
    assert client.get("/api/cases/Not-A-Valid-Id").status_code == 400


def test_locate_returns_a_box(tmp_path):
    client = _client(tmp_path)
    located = client.post(
        "/api/cases/mini-case/locate", json={"page": 1, "text": "Lisinopril 10 mg"}
    )
    assert located.status_code == 200
    assert located.json()["page"] == 1
    assert located.json()["rects"]
    # The text is copied from the document. It must travel in the body, not
    # the URL, where server and proxy logs would keep it.
    assert located.request.url.path == "/api/cases/mini-case/locate"
    assert not located.request.url.query
    assert "Lisinopril" not in str(located.request.url)


def test_locate_refuses_text_in_the_url(tmp_path):
    client = _client(tmp_path)
    old_style = client.get(
        "/api/cases/mini-case/locate", params={"page": 1, "q": "Lisinopril 10 mg"}
    )
    assert old_style.status_code == 405
    # A POST that still puts the text in the query string finds nothing to
    # search for: the query string is not read at all.
    ignored = client.post("/api/cases/mini-case/locate?page=1&q=Lisinopril", json={})
    assert ignored.status_code == 422
    # Any signed-in role may look, as before.
    for user in ("adjuster", "admin"):
        other = _client(tmp_path, user=user)
        seen = other.post("/api/cases/mini-case/locate", json={"page": 1, "text": "Lisinopril"})
        assert seen.status_code == 200, user
    png = client.get("/api/cases/mini-case/pages/1.png")
    assert png.status_code == 200
    assert png.headers["content-type"] == "image/png"


def test_live_provider_is_mocked(tmp_path, monkeypatch):
    pdf = tmp_path / "mini-case.pdf"
    write_mini_pdf(pdf)

    def fake_call(_prompt: str):
        payload = {
            "medications": [
                {
                    "medication_name": "Lisinopril",
                    "dose": "10 mg",
                    "frequency": "once daily",
                    "start_date": "2024-01-15",
                    "prescriber": "Dr. Elena Cho",
                    "source_page": 1,
                    "source_text": "Lisinopril 10 mg by mouth once daily",
                    "field_pages": {
                        "medication_name": 1,
                        "dose": 1,
                        "frequency": 1,
                        "start_date": 1,
                        "prescriber": 1,
                    },
                }
            ]
        }
        return json.dumps(payload), 150, 60, "claude-sonnet-5-5"

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setattr("medextract.llm.call_anthropic", fake_call)
    extraction = extract_pdf(pdf, provider="anthropic", case_id="mini-case")
    assert extraction.mode == "anthropic"
    assert extraction.usage.hypothetical is False
    assert extraction.usage.input_tokens == 150
    assert extraction.usage.output_tokens == 60
    assert extraction.usage.estimated_cost_usd > 0
    assert extraction.medications[0].dose.normalized == "10 mg"
    assert extraction.medications[0].dose.validation_status == "accepted"


def test_fixture_replay_still_flags_a_missing_page(tmp_path, monkeypatch):
    pdf = tmp_path / "mini-case.pdf"
    write_mini_pdf(pdf)
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    (fixtures / "mini-case.json").write_text(
        json.dumps(
            {
                "medications": [
                    {
                        "medication_name": "Lisinopril",
                        "dose": "10 mg",
                        "frequency": "once daily",
                        "start_date": None,
                        "prescriber": None,
                        "source_page": None,
                        "source_text": "Lisinopril 10 mg",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("MEDEXTRACT_FIXTURES", str(fixtures))
    extraction = extract_pdf(pdf, provider="offline", case_id="mini-case")
    assert any("fixture" in warning.lower() for warning in extraction.warnings)
    name = extraction.medications[0].medication_name
    assert name.validation_status == "needs_review"
    assert "missing page citation" in name.reasons
