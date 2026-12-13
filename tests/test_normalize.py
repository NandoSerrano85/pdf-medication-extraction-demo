from medextract.normalize import (
    normalize_date,
    normalize_dose,
    normalize_field,
    normalize_frequency,
    normalize_name,
    normalize_prescriber,
)


def test_doses():
    assert normalize_dose("10 mg") == "10 mg"
    assert normalize_dose("10mg") == "10 mg"
    assert normalize_dose("25 MG") == "25 mg"
    assert normalize_dose("18 mcg") == "18 mcg"
    assert normalize_dose("250/50 mcg") == "250/50 mcg"
    assert normalize_dose("20 mEq") == "20 mEq"
    assert normalize_dose("18 units") == "18 units"
    assert normalize_dose("0.5 mg") == "0.5 mg"
    assert normalize_dose("75 mcg") == "75 mcg"
    assert normalize_dose("twenty five mg") is None
    assert normalize_dose("") is None


def test_frequencies():
    assert normalize_frequency("QD") == "once daily"
    assert normalize_frequency("q.d.") == "once daily"
    assert normalize_frequency("daily") == "once daily"
    assert normalize_frequency("every morning") == "once daily"
    assert normalize_frequency("BID") == "twice daily"
    assert normalize_frequency("b.i.d.") == "twice daily"
    assert normalize_frequency("twice daily") == "twice daily"
    assert normalize_frequency("TID") == "three times daily"
    assert normalize_frequency("QID") == "four times daily"
    assert normalize_frequency("QHS") == "at bedtime"
    assert normalize_frequency("at bedtime") == "at bedtime"
    assert normalize_frequency("q6h") == "every 6 hours"
    assert normalize_frequency("every 6 hours") == "every 6 hours"
    assert normalize_frequency("q6h PRN") == "every 6 hours as needed"
    assert normalize_frequency("every 6 hours as needed") == "every 6 hours as needed"
    assert normalize_frequency("PRN") == "as needed"
    assert normalize_frequency("twice daily as needed") == "twice daily as needed"
    # "daily" inside "twice daily" must not collapse to once daily.
    assert normalize_frequency("by mouth twice daily. Start date: 2024-01-01") == "twice daily"


def test_dates_us_order():
    assert normalize_date("2024-01-15") == "2024-01-15"
    assert normalize_date("January 15, 2024") == "2024-01-15"
    assert normalize_date("1 Jun 2022") == "2022-06-01"
    assert normalize_date("03/02/2023") == "2023-03-02"
    assert normalize_date("November 2, 2025") == "2025-11-02"
    assert normalize_date("October 19, 2022") == "2022-10-19"
    assert normalize_date("12/01/2023") == "2023-12-01"
    assert normalize_date("February 1, 2026") == "2026-02-01"
    assert normalize_date("not a date") is None
    assert normalize_date("2024-02-31") is None
    # Start date wins over a nearby date of birth.
    text = "DOB: 1979-04-12. Start date: January 15, 2024."
    assert normalize_date(text) == "2024-01-15"


def test_names_and_prescribers():
    assert normalize_name("Lisinopril") == "lisinopril"
    assert normalize_name("HCTZ") == "hydrochlorothiazide"
    assert normalize_name("ASA") == "aspirin"
    assert normalize_name("Metoprolol succinate") == "metoprolol succinate"
    assert normalize_name("Fluticasone-salmeterol") == "fluticasone-salmeterol"
    assert normalize_name("Insulin glargine") == "insulin glargine"
    assert normalize_name("STOP Metoprolol tartrate") is None
    assert normalize_prescriber("Prescriber: Dr. Elena Cho.") == "Dr. Elena Cho"
    assert normalize_prescriber("Prescriber: Dr Elena Cho") == "Dr. Elena Cho"
    assert normalize_prescriber("prescriber: dr. andre wallace") == "Dr. Andre Wallace"
    assert normalize_field("dose", "81mg") == "81 mg"
