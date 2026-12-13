from medextract.fields import build_field
from medextract.pdftext import PageText
from medextract.pipeline import _medications_from_raw
from medextract.rules import extract_rules

CHART = """
Ordering provider: Dr. Elena Cho
1. Lisinopril 10 mg by mouth once daily. Start date: January 15, 2024. Prescriber: Dr. Elena Cho.
STOP Metoprolol tartrate 50 mg twice daily. Discontinued 2024-08-01. Do not restart.
ASA 81 mg daily. Start date: 2022-06-01. Prescriber: Dr. Elena Cho.
Ibuprofen 200 mg by mouth as needed. Not prescribed by this clinic.
Started amlodipine 5 mg by mouth once daily on November 2, 2025. Prescriber: Dr. Elena Cho.
"""


def test_rules_skip_discontinued_and_alias_aspirin():
    from medextract.normalize import normalize_name

    meds = extract_rules([PageText(number=1, kind="text", text=CHART)])
    normalized = [normalize_name(item["medication_name"]) for item in meds]
    assert "lisinopril" in normalized
    assert "aspirin" in normalized
    assert "amlodipine" in normalized
    joined = " ".join(name or "" for name in normalized)
    assert "metoprolol" not in joined
    assert "ibuprofen" not in joined
    lisinopril = next(
        item for item in meds if normalize_name(item["medication_name"]) == "lisinopril"
    )
    assert lisinopril["field_pages"]["dose"] == 1
    assert lisinopril["start_date"] == "2024-01-15"


def test_missing_page_is_not_accepted():
    raw = [
        {
            "medication_name": "Lisinopril",
            "dose": "10 mg",
            "frequency": "once daily",
            "start_date": "2024-01-15",
            "prescriber": "Dr. Elena Cho",
            "source_page": None,
            "source_text": "Lisinopril 10 mg once daily",
            "field_pages": {
                "medication_name": None,
                "dose": None,
                "frequency": None,
                "start_date": None,
                "prescriber": None,
            },
            "field_sources": {
                "medication_name": "Lisinopril 10 mg once daily",
                "dose": "Lisinopril 10 mg once daily",
                "frequency": "Lisinopril 10 mg once daily",
                "start_date": "Lisinopril 10 mg once daily",
                "prescriber": "Lisinopril 10 mg once daily",
            },
        }
    ]
    meds = _medications_from_raw(raw, page_count=2)
    assert len(meds) == 1
    assert meds[0].medication_name.validation_status == "needs_review"
    assert meds[0].review_required is True
    assert "missing page citation" in meds[0].medication_name.reasons
    assert meds[0].validation_status == "needs_review"


def test_accepted_field_requires_page_and_snippet():
    field = build_field(
        "dose",
        "10 mg",
        page=2,
        source_text="Lisinopril 10 mg",
        page_count=3,
    )
    assert field.validation_status == "accepted"
    assert field.page == 2
    assert field.normalized == "10 mg"

    uncited = build_field("dose", "10 mg", page=None, source_text="Lisinopril 10 mg", page_count=3)
    assert uncited.validation_status == "needs_review"
    assert uncited.review_required is True
