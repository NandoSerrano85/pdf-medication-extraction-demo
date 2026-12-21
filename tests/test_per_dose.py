"""Tablets per dose are read from the line and multiplied into the opioid daily total."""

from __future__ import annotations

import pytest

from medextract.opioids import daily_mme, opioid_rules
from medextract.perdose import dose_is_whole, units_per_dose

FACTORS = opioid_rules()["factors"]


@pytest.mark.parametrize(
    ("line", "units", "at_most"),
    [
        ("Take 2 tablets by mouth every 6 hours as needed.", 2.0, False),
        ("Take 1-2 tablets by mouth every 4 hours as needed for Pain.", 2.0, True),
        ("TAKE ONE TO TWO TABLETS BY MOUTH EVERY 6 HOURS AS NEEDED", 2.0, True),
        ("1 TO 2 TABS EVERY 4 TO 6 HOURS PRN", 2.0, True),
        ("1-2 PO TID", 2.0, True),
        ("1 po q4h prn", 1.0, False),
        ("Take 0.5 tablets by mouth every 6 hours as needed.", 0.5, False),
        ("Take 1/2 tablet nightly", 0.5, False),
        ("Take one and a half tablets nightly", 1.5, False),
        ("Take 1 1/2 tablets twice daily", 1.5, False),
        ("Place 2 patches to skin every 72 hours", 2.0, False),
        ("Oxycodone 5 mg tablets, take 2 tablets every 6 hours", 2.0, False),
        ("Norco 10/325 mg tabs 1-2 PO q4-6h prn, disp 60 tablets", 2.0, True),
        ("Take 1-2 tablets every 6 hours as needed. Not to exceed 8 tablets per day", 2.0, True),
        ("Take 1 tablet every 6 hours as needed. Max 4 tablets in 24 hours.", 1.0, False),
    ],
)
def test_the_count_one_dose_is_made_of(line: str, units: float, at_most: bool) -> None:
    found = units_per_dose(line)
    assert found is not None
    assert found["units"] == pytest.approx(units)
    assert found["at_most"] is at_most


@pytest.mark.parametrize(
    "line",
    [
        "Morphine ER 30 mg tablet every 12 hours",
        "Oxycodone 5 mg tablet every 6 hours #120 tablets",
        "Oxycodone 5 mg tablets, quantity 30 tablets, 2 refills",
        "Lisinopril 10 mg daily",
        "Take 10 mg by mouth every 6 hours",
        "",
    ],
)
def test_a_strength_or_a_bottle_count_is_not_a_dose_count(line: str) -> None:
    assert units_per_dose(line) is None


@pytest.mark.parametrize(
    "line",
    [
        "Take 1 tablet in the morning and 2 tablets at bedtime",
        "Take one tablet every 4 hours as needed for pain. May take two tablets if needed.",
    ],
)
def test_two_different_counts_are_unclear_not_guessed(line: str) -> None:
    assert units_per_dose(line) == {"units": None, "at_most": False, "form": "tablet"}


def test_two_tablets_double_the_total() -> None:
    line = "Oxycodone 5 mg tablets, take 2 tablets every 6 hours"
    worked = daily_mme("oxycodone", "5 mg", "every 6 hours", FACTORS, line)
    assert worked["mme"] == 60.0
    assert worked["per_dose"] == 2.0
    assert worked["working"] == "2 tablets of 5 mg = 10 mg x 4 a day x 1.5"
    assert daily_mme("oxycodone", "5 mg", "every 6 hours", FACTORS)["mme"] == 30.0


def test_a_range_of_tablets_counts_at_the_most() -> None:
    line = "Norco 10/325 mg tabs 1-2 PO q4-6h prn"
    worked = daily_mme(
        "hydrocodone/acetaminophen", "10/325 mg", "every 4 to 6 hours as needed", FACTORS, line
    )
    assert worked["mme"] == 120.0
    assert worked["at_most"] is True
    assert "the most the line allows" in worked["working"]


def test_half_a_tablet_halves_the_total() -> None:
    line = "Oxycodone 5 mg take 1/2 tablet every 6 hours"
    assert daily_mme("oxycodone", "5 mg", "every 6 hours", FACTORS, line)["mme"] == 15.0


@pytest.mark.parametrize(
    ("dose", "line"),
    [
        ("10 mg", "Hydrocodone 5 mg, 2 tablets (10 mg) twice daily"),
        ("10 mg", "Hydrocodone, 2 tablets (10 mg) twice daily"),
        ("5 mg", "Hydrocodone 5 mg, 2 tablets (10 mg) twice daily"),
        ("10 mg", "Hydrocodone 5 mg tablets, take 2 tablets twice daily"),
    ],
)
def test_a_dose_that_is_already_whole_is_not_doubled(dose: str, line: str) -> None:
    assert daily_mme("hydrocodone", dose, "twice daily", FACTORS, line)["mme"] == 20.0


def test_dose_is_whole() -> None:
    assert dose_is_whole("2 tablets (10 mg)", 10, 2)
    assert dose_is_whole("5 mg tablets, take 2", 10, 2)
    assert not dose_is_whole("5 mg tablets, take 2", 5, 2)


def test_two_counts_are_counted_as_one_and_said_so() -> None:
    line = "Tramadol 50 mg 1 tablet in AM and 2 tablets at bedtime"
    worked = daily_mme("tramadol", "50 mg", "twice daily", FACTORS, line)
    assert worked["mme"] == 20.0
    assert worked["per_dose_unclear"] is True
    assert "more than one count per dose" in worked["working"]


def test_two_patches_double_a_fentanyl_line() -> None:
    line = "Fentanyl 25 mcg/hr patch, place 2 patches every 72 hours"
    worked = daily_mme("fentanyl", "25 mcg", "every 72 hours", FACTORS, line)
    single = daily_mme("fentanyl", "25 mcg", "every 72 hours", FACTORS)
    assert worked["mme"] == single["mme"] * 2


def test_a_liquid_is_still_counted_by_volume() -> None:
    line = "Morphine 10 mg/5 mL solution, take 5 mL every 4 hours"
    worked = daily_mme("morphine", "10 mg", "every 4 hours", FACTORS, line)
    assert worked["mme"] == 60.0
