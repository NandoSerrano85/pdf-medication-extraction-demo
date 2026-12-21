"""The written medication rules: each type, its page evidence, and the API."""

from datetime import UTC, datetime

import pytest
import yaml

from medextract.clinical import doses_per_day, evaluate_rules, load_rules, parse_dose
from medextract.models import Extraction, UsageRecord
from medextract.pdftext import PageText
from medextract.pipeline import _medications_from_raw
from medextract.review import apply_decision
from medextract.rules import extract_rules
from test_api_and_llm import _client


def _case(text: str, *, extra_page: str = "") -> Extraction:
    pages = [PageText(number=1, kind="text", text=text)]
    if extra_page:
        pages.append(PageText(number=2, kind="text", text=extra_page))
    medications = _medications_from_raw(extract_rules(pages), page_count=len(pages))
    return Extraction(
        case_id="rule-case",
        source_file="rule-case.pdf",
        mode="offline",
        model="offline-rules",
        extracted_at=datetime.now(UTC).isoformat(),
        page_count=len(pages),
        pages=[
            {"page": page.number, "kind": "text", "char_count": len(page.text), "text": page.text}
            for page in pages
        ],
        medications=medications,
        usage=UsageRecord(
            provider="offline",
            model="offline-rules",
            priced_model="claude-sonnet-5-5",
            input_tokens=10,
            output_tokens=10,
            token_source="char_estimate",
            estimated_cost_usd=0.0,
            hypothetical=True,
            pricing_note="test",
        ),
    )


def _line(order: str) -> str:
    return f"{order} Start date: January 15, 2024. Prescriber: Dr. Elena Cho.\n"


def _flags(result: dict, rule_id: str) -> list[dict]:
    return [
        item
        for item in result["findings"]
        if item["rule_id"] == rule_id and item["status"] == "flag"
    ]


def test_frequency_and_dose_arithmetic():
    assert doses_per_day("twice daily") == 2
    assert doses_per_day("every 6 hours as needed") == 4
    assert doses_per_day("at bedtime") == 1
    assert doses_per_day("weekly") is None
    assert doses_per_day(None) is None
    assert parse_dose("1000 mg") == (1000.0, "mg")
    assert parse_dose("0.5 mg") == (0.5, "mg")
    # A combination strength has no single amount to multiply.
    assert parse_dose("250/50 mcg") is None


def test_daily_dose_over_the_maximum_is_flagged_with_its_page():
    result = evaluate_rules(_case(_line("1. Metformin 1000 mg by mouth three times daily.")))
    flags = _flags(result, "MED-001")
    assert len(flags) == 1
    assert "3000 mg a day" in flags[0]["message"]
    assert "2550 mg" in flags[0]["message"]
    assert flags[0]["evidence"][0]["page"] == 1
    assert "Metformin 1000 mg" in flags[0]["evidence"][0]["source_text"]
    assert flags[0]["severity"] == "high"


def test_daily_dose_at_the_maximum_is_not_flagged():
    result = evaluate_rules(_case(_line("1. Atorvastatin 80 mg by mouth at bedtime.")))
    assert _flags(result, "MED-001") == []


def test_as_needed_dose_is_counted_at_its_ceiling():
    result = evaluate_rules(
        _case(_line("1. Acetaminophen 1000 mg by mouth every 4 hours as needed."))
    )
    assert "6000 mg a day" in _flags(result, "MED-001")[0]["message"]


def test_two_drugs_in_one_class_are_flagged_once_and_cite_both_pages():
    result = evaluate_rules(
        _case(
            _line("1. Atorvastatin 20 mg by mouth at bedtime."),
            extra_page=_line("1. Simvastatin 40 mg by mouth at bedtime."),
        )
    )
    flags = _flags(result, "MED-002")
    assert len(flags) == 1
    assert sorted(item["page"] for item in flags[0]["evidence"]) == [1, 2]


def test_the_same_drug_listed_twice_is_not_a_class_duplicate():
    result = evaluate_rules(
        _case(
            _line("1. Atorvastatin 20 mg by mouth at bedtime."),
            extra_page=_line("1. Atorvastatin 20 mg by mouth at bedtime."),
        )
    )
    assert _flags(result, "MED-002") == []


def test_interaction_matches_a_class_in_either_order():
    chart = _line("1. Aspirin 81 mg by mouth once daily.") + _line(
        "2. Warfarin 5 mg by mouth once daily."
    )
    flags = _flags(evaluate_rules(_case(chart)), "MED-003")
    assert len(flags) == 1
    assert "bleeding" in flags[0]["message"]
    assert {item["medication_name"] for item in flags[0]["evidence"]} == {"aspirin", "warfarin"}


def test_step_therapy_is_flagged_when_no_first_line_drug_is_in_the_packet():
    result = evaluate_rules(_case(_line("1. Empagliflozin 10 mg by mouth once daily.")))
    assert len(_flags(result, "MED-004")) == 1


def test_step_therapy_is_met_by_a_mention_that_is_not_on_the_list():
    result = evaluate_rules(
        _case(
            _line("1. Empagliflozin 10 mg by mouth once daily."),
            extra_page="She has taken metformin for two years.",
        )
    )
    met = [item for item in result["findings"] if item["rule_id"] == "MED-004"]
    assert [item["status"] for item in met] == ["met"]
    mention = met[0]["evidence"][-1]
    assert mention["page"] == 2
    assert mention["medication_id"] is None
    assert "metformin" in mention["source_text"]


def test_incomplete_order_is_flagged_and_marked_unreviewed():
    result = evaluate_rules(_case("1. Melatonin 3 mg by mouth at bedtime.\n"))
    flags = _flags(result, "MED-005")
    assert len(flags) == 1
    assert "start date" in flags[0]["message"]
    assert flags[0]["unreviewed"] is True


def test_sample_cases_produce_the_documented_flags(sample_extractions):
    by_id, _destination = sample_extractions
    flagged = {
        case_id: sorted(
            item["rule_id"]
            for item in evaluate_rules(extraction)["findings"]
            if item["status"] == "flag"
        )
        for case_id, extraction in by_id.items()
        # Handwritten and voice notes have their own checks: what they flag
        # depends on what the reader or the speech model could make out.
        if not case_id.startswith(("holdout-", "hand-", "voice-"))
    }
    assert flagged == {
        "case-hale-htn": [],
        "case-okonkwo-dm": [],
        "case-vega-copd": ["MED-002"],
        "case-adler-thyroid": ["MED-005"],
        "case-singh-scan": ["MED-003"],
        "messy-ruiz-table": ["MED-002"],
        "messy-park-sig": ["MED-001", "MED-003"],
        "messy-ito-discharge": ["MED-005"],
        # Oxycodone with lorazepam, and opioid use over 189 days.
            "history-moreno-back": ["MED-007", "MED-008"],
        # Warfarin is on a page for another patient. The flag rests on that
        # unreviewed value and goes once a reviewer marks the row wrong.
        # Tramadol as needed adds up to 80 morphine equivalents a day (MED-006).
            "dupes-chen-knee": ["MED-003", "MED-006"],
    }
    for extraction in by_id.values():
        for finding in evaluate_rules(extraction)["findings"]:
            assert finding["evidence"]
            assert all(item["page"] for item in finding["evidence"])


def test_a_rejected_medication_drops_out_of_the_rules(tmp_path):
    client = _client(tmp_path)
    detail = client.get("/api/cases/mini-case").json()
    assert detail["findings"]["medications_checked"] == 1
    med_id = detail["extraction"]["medications"][0]["id"]
    saved = client.post(
        "/api/cases/mini-case/decisions",
        json={"medication_id": med_id, "field": "medication_name", "action": "reject"},
    ).json()
    assert saved["findings"]["medications_checked"] == 0


def test_an_edit_changes_the_findings(tmp_path):
    client = _client(tmp_path)
    detail = client.get("/api/cases/mini-case").json()
    assert detail["findings"]["flag_count"] == 0
    med_id = detail["extraction"]["medications"][0]["id"]
    extraction, _event = apply_decision(
        "mini-case", medication_id=med_id, field="dose", action="edit", value="100 mg",
        page=None, reviewer="r", outputs=tmp_path / "outputs", reviews=tmp_path / "review",
    )
    result = evaluate_rules(extraction)
    assert [item["rule_id"] for item in result["findings"]] == ["MED-001"]
    assert client.get("/api/cases").json()["cases"][0]["rule_flags"] == 1


def test_rules_endpoint_and_findings_file(tmp_path):
    client = _client(tmp_path)
    book = client.get("/api/rules").json()
    assert [rule["id"] for rule in book["rules"]] == [
        "MED-001", "MED-002", "MED-003", "MED-004", "MED-005",
        "MED-006", "MED-007", "MED-008",
    ]
    assert all(rule["text"] for rule in book["rules"])
    assert (tmp_path / "outputs" / "mini-case" / "findings.json").is_file()


def test_a_rule_file_with_an_unknown_type_is_refused(tmp_path):
    path = tmp_path / "rules.yaml"
    path.write_text(
        yaml.safe_dump({"rules": [{"id": "X-1", "type": "guess", "title": "t"}]}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="unknown type"):
        load_rules(path)
