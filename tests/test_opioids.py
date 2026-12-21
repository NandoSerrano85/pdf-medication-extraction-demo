"""Opioid and sedative safety: the daily total, overlap, duration, and what is left out."""

import pytest

from medextract.clinical import evaluate_rules
from medextract.opioids import daily_mme, opioid_rules, opioid_view
from medextract.packet import check_packet
from test_api_and_llm import _client
from test_clinical_rules import _case, _flags, _line

FACTORS = opioid_rules()["factors"]


@pytest.mark.parametrize(
    ("name", "dose", "frequency", "expected"),
    [
        ("codeine", "30 mg", "every 6 hours", 18.0),
        ("hydrocodone", "10 mg", "every 6 hours", 40.0),
        ("hydromorphone", "2 mg", "every 6 hours", 40.0),
        ("methadone", "5 mg", "twice daily", 47.0),
        ("morphine", "15 mg", "twice daily", 30.0),
        ("oxycodone", "10 mg", "every 12 hours", 30.0),
        ("oxymorphone", "5 mg", "twice daily", 30.0),
        ("tapentadol", "50 mg", "every 6 hours", 80.0),
        ("tramadol", "50 mg", "every 6 hours", 40.0),
        # A patch is counted by its hourly rate. The factor covers the day.
        ("fentanyl", "25 mcg", "every 72 hours", 60.0),
        # The opioid part of a combination product is the first strength.
        ("hydrocodone-acetaminophen", "5/325 mg", "every 6 hours", 20.0),
    ],
)
def test_daily_total_for_each_factor(name, dose, frequency, expected):
    assert daily_mme(name, dose, frequency, FACTORS)["mme"] == expected


def test_an_order_that_cannot_be_counted_says_why_and_is_never_guessed():
    assert "frequency" in daily_mme("oxycodone", "5 mg", None, FACTORS)["reason"]
    assert "number" in daily_mme("oxycodone", None, "twice daily", FACTORS)["reason"]
    assert "mcg" in daily_mme("fentanyl", "1 mg", "daily", FACTORS)["reason"]
    assert "ml" in daily_mme("morphine", "5 mL", "twice daily", FACTORS)["reason"]
    assert daily_mme("ibuprofen", "400 mg", "twice daily", FACTORS)["mme"] is None


def test_as_needed_is_counted_at_the_most_it_allows_and_says_so():
    case = _case(_line("Oxycodone 10 mg by mouth every 6 hours as needed."))
    view = opioid_view(case)
    assert view["total_mme"] == 60.0
    assert view["as_needed_counted"] is True
    assert view["level"] == "caution"
    assert view["lines"][0]["working"] == "10 mg x 4 a day x 1.5"
    flag = _flags(evaluate_rules(case), "MED-006")[0]
    assert flag["severity"] == "medium"
    assert "most it allows" in flag["message"]


def test_total_adds_every_opioid_and_goes_high_above_ninety():
    case = _case(
        _line("Oxycodone 20 mg by mouth every 12 hours.")
        + _line("Morphine 15 mg by mouth three times daily.")
    )
    view = opioid_view(case)
    assert [(line["medication_name"], line["mme"]) for line in view["lines"]] == [
        ("morphine", 45.0),
        ("oxycodone", 60.0),
    ]
    assert view["total_mme"] == 105.0
    assert view["level"] == "high"
    flag = _flags(evaluate_rules(case), "MED-006")[0]
    assert flag["severity"] == "high"
    assert {item["page"] for item in flag["evidence"]} == {1}


def test_below_fifty_raises_no_total_flag():
    case = _case(_line("Tramadol 50 mg by mouth twice daily."))
    assert opioid_view(case)["level"] == "below"
    assert _flags(evaluate_rules(case), "MED-006") == []


def test_no_opioid_means_the_view_does_not_apply():
    case = _case(_line("Lorazepam 0.5 mg by mouth at bedtime."))
    view = opioid_view(case)
    assert view["applies"] is False
    assert view["overlap"] is False
    assert [_flags(evaluate_rules(case), rule) for rule in ("MED-006", "MED-007", "MED-008")] == [
        [],
        [],
        [],
    ]


@pytest.mark.parametrize(
    ("sedative", "kind"),
    [
        ("Lorazepam 0.5 mg by mouth at bedtime.", "benzodiazepine"),
        ("Zolpidem 10 mg by mouth at bedtime.", "sleep medicine"),
        ("Carisoprodol 350 mg by mouth three times daily.", "other sedative"),
    ],
)
def test_opioid_with_a_sedative_is_flagged(sedative, kind):
    case = _case(_line("Oxycodone 5 mg by mouth twice daily.") + _line(sedative))
    view = opioid_view(case)
    assert view["overlap"] is True
    assert view["sedatives"][0]["kind"] == kind
    flags = _flags(evaluate_rules(case), "MED-007")
    assert len(flags) == 1
    assert "oxycodone with" in flags[0]["message"]


def test_overlap_is_flagged_even_when_the_opioid_cannot_be_counted():
    case = _case(
        "Oxycodone 5 mg by mouth. Start date: January 15, 2024. Prescriber: Dr. Elena Cho.\n"
        + _line("Diazepam 5 mg by mouth twice daily.")
    )
    view = opioid_view(case)
    assert view["lines"] == []
    assert "frequency" in view["uncounted"][0]["reason"]
    assert view["overlap"] is True


def test_a_rejected_opioid_row_leaves_the_total():
    case = _case(
        _line("Oxycodone 20 mg by mouth every 12 hours.")
        + _line("Morphine 15 mg by mouth three times daily.")
    )
    morphine = next(med for med in case.medications if "morphine" in med.id)
    morphine.medication_name.human_status = "rejected"
    assert opioid_view(case)["total_mme"] == 60.0


def test_an_old_dose_beside_the_new_one_is_not_counted_twice(sample_extractions):
    by_id, _destination = sample_extractions
    view = opioid_view(by_id["history-moreno-back"])
    # Oxycodone is on four pages at three doses. Only the current one counts.
    assert [line["medication_id"] for line in view["lines"]] == ["oxycodone-p6"]
    assert view["total_mme"] == 15.0
    assert view["level"] == "below"


def test_sample_packet_overlap_duration_and_peak(sample_extractions):
    by_id, _destination = sample_extractions
    case = by_id["history-moreno-back"]
    view = opioid_view(case)
    assert view["overlap"] is True
    assert [item["medication_name"] for item in view["sedatives"]] == ["lorazepam"]
    assert view["duration"] == {
        "first_date": "2025-03-10",
        "first_page": 2,
        "last_date": "2025-09-15",
        "still_taking": True,
        "days": 189,
        "threshold": 90,
        "over": True,
    }
    assert [(step["date"], step["total_mme"]) for step in view["over_time"]] == [
        ("2025-03-10", 30.0),
        ("2025-04-21", 60.0),
        ("2025-06-09", 22.5),
        ("2025-09-15", 15.0),
    ]
    # Today's total is low, but the file shows it was once over the reassess mark.
    assert view["peak"] == {"date": "2025-04-21", "total_mme": 60.0, "pages": [3]}
    result = evaluate_rules(case)
    assert _flags(result, "MED-006") == []
    assert len(_flags(result, "MED-007")) == 1
    assert "189 days" in _flags(result, "MED-008")[0]["message"]


def test_a_page_for_another_patient_never_adds_to_the_total(sample_extractions):
    by_id, _destination = sample_extractions
    case = by_id["dupes-chen-knee"].model_copy(deep=True)
    view = opioid_view(case)
    assert view["total_mme"] == 80.0
    # Pretend the tramadol row was read from the misfiled page.
    other_page = check_packet(case)["other_patient"][0]["page"]
    for medication in case.medications:
        if "tramadol" in medication.id:
            medication.source_page = other_page
    moved = opioid_view(case)
    assert moved["total_mme"] == 0.0
    assert "another patient" in moved["uncounted"][0]["reason"]


def test_short_use_is_not_flagged_for_duration():
    case = _case(_line("Oxycodone 5 mg by mouth twice daily."))
    assert _flags(evaluate_rules(case), "MED-008") == []


def test_api_sends_the_view_and_the_file_is_written(tmp_path):
    client = _client(tmp_path)
    detail = client.get("/api/cases/mini-case").json()
    assert detail["opioids"]["applies"] is False
    assert (tmp_path / "outputs" / "mini-case" / "opioids.json").is_file()
