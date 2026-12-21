"""Route, form, quantity, refills, days supply and NDC, read from the order's line."""

import pytest

from medextract.orderdetails import order_details, read_line
from test_clinical_rules import _case, _line
from test_history import _history_client


def _said(text):
    return {name: value for name, value in read_line(text).items() if value}


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        (
            "Oxycodone 5 mg tab PO q6h PRN #30 RF 0",
            {"route": "by mouth", "form": "tablet", "quantity": "30", "refills": "0"},
        ),
        (
            "Disp: 90 tablets, Refills: 3, 30 day supply NDC 0093-7146-56",
            {
                "form": "tablet",
                "quantity": "90 tablets",
                "refills": "3",
                "days_supply": "30",
                "ndc": "0093-7146-56",
            },
        ),
        (
            "Fentanyl 25 mcg/hr patch apply q72h, no refills",
            {"route": "skin patch", "form": "patch", "refills": "0"},
        ),
        (
            "Latanoprost 0.005% 1 drop OU qhs Qty 2.5 mL",
            {"route": "eye", "form": "drops", "quantity": "2.5 ml"},
        ),
        ("Insulin glargine 18 units subcutaneously at bedtime", {"route": "subcutaneous"}),
        ("Tiotropium 18 mcg inhaled once daily", {"route": "inhaled"}),
        ("Nitroglycerin 0.4 mg SL as needed", {"route": "sublingual"}),
    ],
)
def test_what_a_line_says(line, expected):
    assert _said(line) == expected


@pytest.mark.parametrize(
    "line",
    [
        # Nothing about route or supply is written, so nothing is guessed.
        "Lisinopril 10 mg daily. Start date: 2024-01-15",
        # "Pr" in a name is not the route PR, and a page counter is not a quantity.
        "Prescriber: Dr. Pr Shah, page #2 of 3",
        # A phone number or a date is not an NDC.
        "Call 555-0142 before 01-15-2024",
    ],
)
def test_a_line_that_does_not_say_is_left_blank(line):
    assert _said(line) == {}


def test_each_medication_gets_what_its_own_line_says():
    case = _case(
        _line("Metformin 1000 mg tab by mouth twice daily #180 RF 3.")
        + _line("Insulin glargine 18 units subcutaneously at bedtime.")
        + _line("Lisinopril 10 mg once daily.")
    )
    details = order_details(case)["items"]
    by_name = {
        med.medication_name.normalized: details.get(med.id) for med in case.medications
    }
    assert by_name["metformin"]["route"] == "by mouth"
    assert by_name["metformin"]["quantity"] == "180"
    assert by_name["metformin"]["refills"] == "3"
    assert by_name["insulin glargine"]["route"] == "subcutaneous"
    assert by_name["insulin glargine"]["refills"] is None
    # A line that says nothing extra has no entry at all.
    assert by_name["lisinopril"] is None


def test_the_case_carries_order_details_and_extraction_writes_them(tmp_path, sample_extractions):
    _by_id, destination = sample_extractions
    assert (destination / "case-vega-copd" / "order_details.json").is_file()
    client = _history_client(tmp_path, destination)
    detail = client.get("/api/cases/case-vega-copd").json()
    items = detail["order_details"]["items"]
    assert {item["route"] for item in items.values()} == {"by mouth", "inhaled"}
    # They sit beside the medication. The medication itself is unchanged.
    assert all("route" not in med for med in detail["extraction"]["medications"])
