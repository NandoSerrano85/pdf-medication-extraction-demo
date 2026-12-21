"""Day-first dates, liquid opioids and buprenorphine.

Three ways the tool used to be quietly wrong: 15/01/2024 was dropped, a
liquid's strength was counted as the dose, and buprenorphine was not shown
as an opioid at all.
"""

import pytest

from medextract.clinical import evaluate_rules
from medextract.normalize import (
    date_order,
    either_order_readings,
    find_dates,
    normalize_date,
    reading_dates_of,
)
from medextract.opioids import daily_mme, liquid_strength, opioid_rules, opioid_view
from medextract.pipeline import _flag_date_order, _flag_liquid_strength
from test_clinical_rules import _case, _flags, _line

FACTORS = opioid_rules()["factors"]


def test_a_date_that_can_only_be_day_first_is_read_not_dropped():
    assert normalize_date("Start date: 15/01/2024") == "2024-01-15"
    assert normalize_date("Start date: 15.01.2024") == "2024-01-15"
    # Month first still reads as before.
    assert normalize_date("Start date: 01/15/2024") == "2024-01-15"


def test_a_date_that_could_be_either_stays_month_first_without_a_sign():
    assert normalize_date("Start date: 03/04/2025") == "2025-03-04"
    assert either_order_readings("03/04/2025") == {"2025-03-04", "2025-04-03"}
    # Same day and month, or only one possible order, is not in doubt.
    assert either_order_readings("04/04/2025 and 15/01/2024") == set()


@pytest.mark.parametrize(
    ("texts", "expected"),
    [
        (["Seen 01/15/2024.", "Start 03/04/2025"], "month_first"),
        (["Seen 15/01/2024.", "Start 03/04/2025"], "day_first"),
        (["Seen 15/01/2024.", "Faxed 01/15/2024"], "mixed"),
        (["Start 03/04/2025", "No other dates"], "month_first"),
    ],
)
def test_the_document_shows_how_it_writes_dates(texts, expected):
    assert date_order(texts) == expected


def test_inside_a_day_first_document_the_doubtful_date_is_read_day_first():
    pages = ["Date of visit: 21/03/2025", "Start date: 03/04/2025"]
    with reading_dates_of(pages) as written:
        assert written == "day_first"
        assert normalize_date("Start date: 03/04/2025") == "2025-04-03"
        assert [iso for _at, iso in find_dates("seen 21/03/2025")] == ["2025-03-21"]
    # Outside the block the default is back.
    assert normalize_date("Start date: 03/04/2025") == "2025-03-04"


def test_a_mixed_document_is_read_month_first():
    with reading_dates_of(["15/01/2024", "01/15/2024"]) as written:
        assert written == "mixed"
        assert normalize_date("03/04/2025") == "2025-03-04"


def test_a_doubtful_start_date_goes_to_a_person_in_a_day_first_document():
    order = "Lisinopril 10 mg by mouth daily. Start date: 03/04/2025. Prescriber: Dr. Elena Cho.\n"
    case = _case(order)
    assert case.medications[0].start_date.review_required is False
    for written in ("day_first", "mixed"):
        flagged = _flag_date_order(case.medications, written)[0]
        assert flagged.start_date.review_required is True
        assert flagged.review_required is True
        assert "check the date" in flagged.start_date.reasons[-1]
    # A plainly US document changes nothing.
    assert _flag_date_order(case.medications, "month_first") == case.medications
    # A date with a month name is never in doubt.
    named = _case(_line("Lisinopril 10 mg by mouth daily."))
    assert _flag_date_order(named.medications, "day_first") == named.medications


def test_a_day_first_page_is_read_day_first_from_end_to_end():
    text = (
        "Clinic note\nDate of visit: 21/03/2025\n"
        "Lisinopril 10 mg by mouth daily. Start date: 03/04/2025. Prescriber: Dr. Elena Cho.\n"
    )
    with reading_dates_of([text]):
        case = _case(text)
    assert case.medications[0].start_date.normalized == "2025-04-03"


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("Morphine oral solution 10 mg/5 mL, take 2.5 mL", {"mg": 10, "per_ml": 5, "volume": 2.5}),
        ("Morphine 20 mg/mL concentrate 0.5 mL", {"mg": 20, "per_ml": 1, "volume": 0.5}),
        ("Hycet 7.5/325 mg per 15 mL, 15 mL", {"mg": 7.5, "per_ml": 15, "volume": 15}),
        # A strength with no volume, or with two, has no clear volume.
        ("Morphine solution 10 mg/5 mL every 4 hours", {"mg": 10, "per_ml": 5, "volume": None}),
        ("Morphine 10 mg/5 mL, 2.5 mL or 5 mL", {"mg": 10, "per_ml": 5, "volume": None}),
    ],
)
def test_reading_a_liquid_strength(line, expected):
    assert liquid_strength(line) == expected


def test_a_tablet_line_has_no_liquid_strength():
    assert liquid_strength("Oxycodone 10 mg by mouth every 12 hours") is None
    assert liquid_strength("Morphine 5 mL by mouth twice daily") is None


def test_a_liquid_is_counted_from_the_volume_taken_not_the_strength():
    line = "Morphine oral solution 10 mg/5 mL, take 2.5 mL by mouth every 4 hours."
    # The dose field holds the strength. Counting it would double the total.
    worked = daily_mme("morphine", "10 mg", "every 4 hours", FACTORS, line)
    assert worked["mme"] == 30.0
    assert worked["working"] == "2.5 mL at 10 mg in 5 mL = 5 mg x 6 a day x 1"
    view = opioid_view(_case(_line(line)))
    assert view["total_mme"] == 30.0


def test_a_liquid_with_no_clear_volume_is_listed_never_guessed():
    for order in (
        "Morphine oral solution 10 mg/5 mL by mouth every 4 hours.",
        "Morphine 5 mL by mouth twice daily.",
    ):
        view = opioid_view(_case(_line(order)))
        assert view["lines"] == [] and view["total_mme"] == 0
        assert len(view["uncounted"]) == 1
    assert "mg per mL" in daily_mme("morphine", "5 mL", "twice daily", FACTORS)["reason"]


def test_a_dose_beside_a_strength_per_ml_goes_to_a_person():
    liquid = _case(_line("Morphine oral solution 10 mg/5 mL, take 2.5 mL by mouth every 4 hours."))
    flagged = _flag_liquid_strength(liquid.medications)[0]
    assert flagged.dose.review_required is True
    assert "strength" in flagged.dose.reasons[-1]
    tablet = _case(_line("Oxycodone 10 mg by mouth every 12 hours."))
    assert _flag_liquid_strength(tablet.medications) == tablet.medications


@pytest.mark.parametrize(
    "order",
    ["Buprenorphine 8 mg sublingual daily.", "Buprenorphine-naloxone 8/2 mg SL film daily."],
)
def test_buprenorphine_is_shown_as_an_opioid_and_never_added_to_the_total(order):
    case = _case(_line(order) + _line("Lorazepam 1 mg by mouth at bedtime."))
    view = opioid_view(case)
    assert view["applies"] is True
    assert view["total_mme"] == 0 and view["lines"] == []
    assert "no conversion factor" in view["uncounted"][0]["reason"]
    # It still counts as an opioid beside a sedative.
    assert view["overlap"] is True
    assert len(_flags(evaluate_rules(case), "MED-007")) == 1
    assert _flags(evaluate_rules(case), "MED-006") == []
