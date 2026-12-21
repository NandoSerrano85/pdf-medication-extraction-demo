"""Combination opioid lines, five and six times a day, and ranges counted at their most."""

from __future__ import annotations

import pytest

from medextract.clinical import doses_per_day, is_range
from medextract.normalize import combination_strengths, normalize_dose, normalize_frequency
from medextract.opioids import daily_mme, opioid_in, opioid_rules, sedative_in
from medextract.pdftext import PageText
from medextract.rules import extract_rules

FACTORS = opioid_rules()["factors"]


def _rows(line: str) -> list[dict]:
    return extract_rules([PageText(number=1, kind="text", text=line)])


@pytest.mark.parametrize(
    ("line", "dose"),
    [
        ("HYDROCODONE-ACETAMINOPHEN 5-325 MG PO TABS", "5/325 mg"),
        ("ACETAMINOPHEN-CODEINE 300-60 MG PO TABS", "300/60 mg"),
        ("BUPRENORPHINE-NALOXONE 8-2 MG SL FILM", "8/2 mg"),
        ("HYDROCODONE-ACETAMINOPHEN 7.5-325 MG/15 ML PO SOLN", "7.5/325 mg"),
        ("BUTALBITAL-ACETAMINOP-CAF-COD 50-325-40-30 MG PO CAPS", "50/325/40/30 mg"),
        ("NORCO 10-325 MG PO TABS", "10/325 mg"),
        ("Suboxone 12-3 mg SL film", "12/3 mg"),
    ],
)
def test_combination_line_gives_a_row_with_both_strengths(line: str, dose: str) -> None:
    rows = _rows(line)
    assert len(rows) == 1
    assert normalize_dose(rows[0]["dose"]) == dose


@pytest.mark.parametrize(
    "line",
    [
        "Lorazepam 1-2 mg every 6 hours as needed",
        "Morphine 2-4 mg IV every 2 hours prn",
        "Hydrocodone 5-10 mg every 6 hours",
    ],
)
def test_a_dose_range_is_not_read_as_a_combination(line: str) -> None:
    assert combination_strengths(line) == line
    assert _rows(line) == []


def test_the_source_words_stay_as_written() -> None:
    row = _rows("OXYCODONE-ACETAMINOPHEN 5-325 MG PO TABS")[0]
    assert "5-325" in row["source_text"]


@pytest.mark.parametrize(
    ("said", "read", "a_day"),
    [
        ("Take 1 tablet by mouth 5 times daily.", "five times daily", 5.0),
        ("1 by mouth 6 times per day", "six times daily", 6.0),
        ("1 PO Q 4-6 HRS PRN PAIN", "every 4 to 6 hours as needed", 6.0),
        ("1 PO Q-4-6 hours prn pain", "every 4 to 6 hours as needed", 6.0),
        ("1-2 Q 6-8 HRS PRN", "every 6 to 8 hours as needed", 4.0),
        ("TAKE ONE TABLET BY MOUTH EVERY SIX HOURS WHEN NEEDED", "every 6 hours as needed", 4.0),
        ("every four to six hours", "every 4 to 6 hours", 6.0),
        ("1 PO BID-TID prn pain", "2 to 3 times daily as needed", 3.0),
        ("2-3 times a day", "2 to 3 times daily", 3.0),
        ("Take 1-2 tablets 3 times daily", "three times daily", 3.0),
    ],
)
def test_frequency_and_the_most_it_allows(said: str, read: str, a_day: float) -> None:
    assert normalize_frequency(said) == read
    assert doses_per_day(read) == a_day


def test_a_range_with_no_day_is_still_left_alone() -> None:
    assert normalize_frequency("2 to 3 times") is None
    assert is_range("every 4 to 6 hours as needed")
    assert not is_range("every 6 hours as needed")


@pytest.mark.parametrize(
    ("name", "dose", "frequency", "mme"),
    [
        # The opioid's own strength, wherever it stands in the pair.
        ("acetaminophen-codeine", "300/60 mg", "four times daily", 36.0),
        ("hydrocodone-acetaminophen", "5/325 mg", "every 4 to 6 hours as needed", 30.0),
        ("norco", "10/325 mg", "2 to 3 times daily", 30.0),
        ("percocet", "5/325 mg", "five times daily", 37.5),
    ],
)
def test_opioid_total_uses_the_opioid_strength(name, dose, frequency, mme) -> None:
    assert daily_mme(name, dose, frequency, FACTORS)["mme"] == mme


def test_a_range_says_it_was_counted_at_its_most() -> None:
    worked = daily_mme("oxycodone", "5 mg", "every 4 to 6 hours", FACTORS)
    assert worked["at_most"] is True
    assert "the most the range allows" in worked["working"]
    assert daily_mme("oxycodone", "5 mg", "every 6 hours", FACTORS)["at_most"] is False


def test_a_liquid_pair_uses_the_opioid_strength() -> None:
    line = "ACETAMINOPHEN-CODEINE 120-12 MG/5 ML PO SOLN, 10 mL four times daily"
    worked = daily_mme("acetaminophen-codeine", None, "four times daily", FACTORS, line)
    assert worked["mme"] == 14.4


def test_brands_are_known_by_what_is_in_them() -> None:
    assert opioid_in("norco", FACTORS) == "hydrocodone"
    assert opioid_in("suboxone", FACTORS) == "buprenorphine"
    assert opioid_in("oxycodone hcl", FACTORS) == "oxycodone"
    assert sedative_in("fioricet", opioid_rules()["sedatives"]) == "butalbital"
