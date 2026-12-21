"""The drug name guard: similar names and the dose, beside a handwritten or dictated name."""

import pytest

from medextract.dictionary import drug_names
from medextract.nameguard import check_name, dose_fit, dose_in_mg, dose_ranges, likeness
from medextract.record import build_record
from test_api_and_llm import _client


def _names(check: dict) -> list[str]:
    return [item["name"] for item in check["candidates"]]


def test_a_misread_name_is_offered_the_listed_name_the_dose_fits():
    check = check_name("Wanfakin", "5 mg")
    assert check["on_list"] is False
    assert check["level"] == "warn"
    assert _names(check)[0] == "warfarin"
    assert check["candidates"][0]["dose"] == "fits"
    assert "It may be warfarin." in check["message"]
    # The other look-alike is still shown, marked as ruled out by the dose.
    assert {"name": "venlafaxine", "likeness": 0.65, "dose": "outside"} in check["candidates"]


def test_the_dose_changes_which_name_is_suggested():
    assert "It may be venlafaxine." in check_name("Wanfakin", "75 mg")["message"]


def test_a_dose_that_fits_a_similar_drug_but_not_this_one_is_a_warning():
    check = check_name("clonazepam", "4 mg")
    assert check["level"] == "warn"
    assert check["dose_fit"] == "outside"
    assert "usual dose of lorazepam" in check["message"]
    check = check_name("amlodipine", "200 mg")
    assert "usual dose of amiodarone" in check["message"]


def test_a_dose_far_outside_the_range_is_a_warning_even_with_no_other_name():
    check = check_name("methotrexate", "500 mg")
    assert check["level"] == "warn"
    assert "Check the name and the dose." in check["message"]


def test_near_twins_are_pointed_out_when_the_dose_cannot_tell_them_apart():
    check = check_name("glipizide", "4 mg")
    assert check["level"] == "look"
    assert _names(check) == ["glimepiride"]


def test_a_clear_name_with_a_usual_dose_is_quiet_and_says_what_was_ruled_out():
    assert check_name("sertraline", "50 mg")["level"] == "ok"
    check = check_name("amlodipine", "5 mg")
    assert check["level"] == "ok"
    assert "amiodarone" in check["message"] and "do not fit this dose" in check["message"]


def test_the_guard_never_guesses_when_it_has_nothing_to_go_on():
    unknown = check_name("zzzdrop", "1 drop")
    assert unknown["level"] == "look"
    assert unknown["candidates"] == []
    assert "could not be checked" in unknown["message"]
    assert "No dose in mg was read" in check_name("metformin", None)["message"]
    assert check_name("tiotropium", "18 mcg")["dose_fit"] == "unknown"


def test_spelling_by_sound_still_finds_the_name():
    assert likeness("sertralene", "sertraline") > 0.9
    assert _names(check_name("Lysinopril", "10 mg"))[0] == "lisinopril"
    assert _names(check_name("Gabapenton", "300 mg"))[0] == "gabapentin"


@pytest.mark.parametrize(
    ("dose", "mg"),
    [("5 mg", 5.0), ("75 mcg", 0.075), ("1 g", 1000.0), ("5/325 mg", 5.0), ("2 puffs", None)],
)
def test_dose_units(dose, mg):
    assert dose_in_mg(dose) == pytest.approx(mg) if mg is not None else dose_in_mg(dose) is None


def test_levothyroxine_in_micrograms_fits_and_in_milligrams_does_not():
    assert dose_fit("levothyroxine", "75 mcg") == "fits"
    assert dose_fit("levothyroxine", "75 mg") == "outside"


def test_every_dose_range_is_for_a_listed_drug_and_runs_low_to_high():
    ranges = dose_ranges()
    assert set(ranges) <= set(drug_names())
    assert all(0 < low < high for low, high in ranges.values())


def test_api_sends_the_guard_and_the_record_lists_an_open_name_warning(tmp_path):
    client = _client(tmp_path)
    detail = client.get("/api/cases/mini-case").json()
    # A typed packet has nothing for the guard to check.
    assert detail["name_guard"] == {**detail["name_guard"], "checks": [], "attention": 0}
    assert (tmp_path / "outputs" / "mini-case" / "name_guard.json").is_file()
    record = build_record("mini-case", outputs=tmp_path / "outputs", reviews=tmp_path / "review")
    assert all(item["kind"] != "Drug name check" for item in record["open_items"])
