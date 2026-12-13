from medextract.evalscore import score_case


def _field(value, page=1):
    return {
        "raw": value,
        "normalized": value,
        "page": page if value else None,
        "source_text": "snippet" if value else None,
        "validation_status": "accepted" if value else "needs_review",
        "review_required": value is None,
        "reasons": [],
        "human_status": "pending",
    }


def test_score_counts_mismatch_as_fp_and_fn_and_checks_pages():
    truth = {
        "case_id": "mini",
        "medications": [
            {
                "medication_name": "lisinopril",
                "dose": "10 mg",
                "frequency": "once daily",
                "start_date": "2024-01-15",
                "prescriber": "Dr. Elena Cho",
                "source_page": 2,
                "source_kind": "typed",
            },
            {
                "medication_name": "aspirin",
                "dose": "81 mg",
                "frequency": "once daily",
                "start_date": None,
                "prescriber": None,
                "source_page": 3,
                "source_kind": "scanned",
            },
        ],
    }
    extraction = {
        "case_id": "mini",
        "pages": [
            {"page": 1, "kind": "text"},
            {"page": 2, "kind": "text"},
            {"page": 3, "kind": "ocr"},
        ],
        "medications": [
            {
                "medication_name": _field("lisinopril", 2),
                "dose": _field("20 mg", 2),
                "frequency": _field("once daily", 2),
                "start_date": _field("2024-01-15", 2),
                "prescriber": _field("Dr. Elena Cho", 2),
                "source_page": 2,
            },
            {
                "medication_name": _field("melatonin", 1),
                "dose": _field("3 mg", 1),
                "frequency": _field(None),
                "start_date": _field(None),
                "prescriber": _field(None),
                "source_page": 1,
            },
        ],
        "usage": {"estimated_cost_usd": 0.01, "hypothetical": True},
    }
    scored = score_case(truth, extraction)
    typed = scored["counts"]["typed"]["dose"]
    # Wrong lisinopril dose (FP and FN) plus the extra medication's dose (FP).
    assert typed["fp"] == 2
    assert typed["fn"] == 1
    scanned = scored["counts"]["scanned"]["medication"]
    assert scanned["fn"] == 1
    assert scored["counts"]["typed"]["medication"]["fp"] == 1
    assert scored["page_hits"]["typed"]["correct"] == 1
    assert scored["exact"]["overall"]["exact"] == 0
