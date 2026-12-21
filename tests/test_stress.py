"""The stress tests, on invented rows shaped like each public set."""

from __future__ import annotations

import io
import json
import zipfile

from medextract import stress
from medextract.cli import main


def _faers(case: int, said: str, amount: str, unit: str, code: str, name: str = "LISINOPRIL"):
    return {
        "primaryid": f"{case}1", "caseid": str(case), "drugname": name, "prod_ai": name,
        "dose_vbm": said, "dose_amt": amount, "dose_unit": unit, "dose_freq": code,
    }


def test_fda_reports_sort_each_wording_into_one_pile():
    rows = [
        _faers(10, "10 mg, bid", "10", "MG", "BID"),
        _faers(15, "150 mg, bid", "300", "MG", "QD"),
        _faers(20, "40 Milligram Daily;", "25", "MG", ""),
        _faers(25, "1-0-0", "1", "MG", "QD"),
        _faers(30, "20 units QD", "20", "IU", "QD", name="ZZNOTADRUG"),
    ]
    result = stress.score_faers(rows)
    study, held = result["study_part"], result["held_back_part"]
    assert study["drug_rows"] + held["drug_rows"] == 5
    total = {
        key: round(
            sum((part[key] or 0) * part["doses"] for part in (study, held))
        )
        for key in ("dose_same", "dose_daily_total", "dose_different", "dose_unread")
    }
    assert total == {
        "dose_same": 2, "dose_daily_total": 1, "dose_different": 1, "dose_unread": 1
    }
    assert "names_not_known" in study["commonest"]
    assert "commonest" not in held


def test_fda_once_a_day_code_beside_other_wording_is_not_called_a_misreading():
    result = stress.score_faers([_faers(10, "150 mg, bid", "300", "MG", "QD")])
    part = result["study_part"]
    assert part["frequency_fda_daily"] == 1.0
    assert part["frequency_different"] == 0.0


def test_the_study_part_is_fixed_by_the_id():
    assert stress._study("10") and stress._study("NDC 0002-1435")
    assert not stress._study("11")


def test_medicare_list_is_weighed_by_claims(tmp_path):
    path = tmp_path / "part_d.csv"
    path.write_text(
        "Brnd_Name,Gnrc_Name,Mftr_Name,Tot_Clms_2024\n"
        "Lisinopril,Lisinopril,Overall,900\n"
        "Lisinopril,Lisinopril,Some Maker,500\n"
        "Zzmadeup,Zzmadeupium,Overall,100\n"
        "Blank,Blank,Overall,\n",
        encoding="latin-1",
    )
    result = stress.score_part_d(stress.part_d_rows(path))
    assert result["drugs"] == 2
    assert result["drugs_known"] == 0.5
    assert result["claims_known"] == 0.9
    assert result["most_claimed_not_known"] == [["Zzmadeup (Zzmadeupium)", 100]]


def test_drug_directory_lines_are_written_like_a_medication_list(tmp_path):
    products = [
        {"product_ndc": "0001-0010", "product_type": "HUMAN PRESCRIPTION DRUG",
         "brand_name": "Lisinopril", "dosage_form": "TABLET",
         "active_ingredients": [{"name": "LISINOPRIL", "strength": "10 mg/1"}]},
        {"product_ndc": "0001-0011", "product_type": "HUMAN PRESCRIPTION DRUG",
         "brand_name": "Morphine Sulfate", "dosage_form": "SOLUTION",
         "active_ingredients": [{"name": "MORPHINE SULFATE", "strength": "10 mg/5mL"}]},
        {"product_ndc": "0001-0012", "product_type": "HUMAN OTC DRUG",
         "brand_name": "Aspirin", "dosage_form": "TABLET",
         "active_ingredients": [{"name": "ASPIRIN", "strength": "81 mg/1"}]},
        {"product_ndc": "0001-0013", "product_type": "HUMAN PRESCRIPTION DRUG",
         "brand_name": "Two Drugs", "dosage_form": "TABLET",
         "active_ingredients": [{"name": "A", "strength": "1 mg/1"},
                                {"name": "B", "strength": "2 mg/1"}]},
    ]
    path = tmp_path / "ndc.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("drug-ndc.json", json.dumps({"results": products}))
    lines = stress.directory_lines(path)
    assert [item["line"] for item in lines] == [
        "Lisinopril 10 mg Tablet", "Morphine Sulfate 10 mg/5mL Solution",
    ]
    result = stress.score_directory(lines)
    assert result["study_part"]["products"] + result["held_back_part"]["products"] == 2
    assert result["study_part"]["dose_right"] == 1.0  # 0001-0010 is in the study part


def test_typed_reports_get_their_line_breaks_back_and_count_plain_mentions():
    text = (
        "MEDICATIONS: , Lisinopril 10 mg daily.,ALLERGIES: , None.,"
        "PLAN:,1.  Continue metformin 500 mg twice daily.,2.  Follow up."
    )
    assert stress.named_with_dose(text) == [("lisinopril", "10 mg"), ("metformin", "500 mg")]
    result = stress.score_reports([("0", text), ("1", "No drugs here.")])
    assert result["reports"] == 2 and result["crashed"] == 0
    assert result["named_with_dose"] == 2
    assert result["rows"] >= 1


def test_words_recovered_counts_each_true_word_once_per_use():
    truth = "Aspirin daily, aspirin nightly"
    assert stress.words_recovered("Take aspirin aspirin daily", truth) == (3, 4)
    assert stress.words_recovered("", "one two") == (0, 2)


def test_build_keeps_the_last_result_for_sets_not_on_this_machine(tmp_path, monkeypatch):
    reports = tmp_path / "reports"
    reports.mkdir()
    kept = {"name": "Old", "source": "https://example.org", "license": "x",
            "run_on": "2026-01-01", "result": {"study_part": {}, "held_back_part": {}}}
    (reports / "stress.json").write_text(json.dumps({"results": {"faers": kept}}))
    monkeypatch.setattr(stress, "reports_dir", lambda: reports)
    data = tmp_path / "data"
    data.mkdir()
    (data / "part_d.csv").write_text(
        "Brnd_Name,Gnrc_Name,Mftr_Name,Tot_Clms_2024\nLisinopril,Lisinopril,Overall,9\n"
    )
    card = stress.build(data)
    assert card["results"]["faers"] == kept
    assert card["results"]["part_d"]["result"]["claims_known"] == 1.0
    text = stress.render({**card, "results": {"part_d": card["results"]["part_d"]}})
    assert "Medicare" in text and "100.0%" in text


def test_command_refuses_an_unknown_test(capsys):
    assert main(["stress", "--only", "nonsense"]) == 2
    assert "Unknown test" in capsys.readouterr().out


def test_fetch_reports_what_it_could_not_download(tmp_path, monkeypatch):
    def refuse(url, timeout=0):
        raise OSError("blocked")

    monkeypatch.setattr(stress.urllib.request, "urlopen", refuse)
    failed = stress.fetch(tmp_path)
    assert len(failed) == 5 + 10  # the generated patients have no download
    assert io.StringIO(failed[0]).read().endswith("blocked")


def _workbook(path, rows):
    """A tiny .xlsx with shared strings for text and plain numbers."""

    words: list[str] = []
    sheet = []
    for number, row in enumerate(rows, start=1):
        cells = []
        for column, value in zip("ABCDE", row, strict=True):
            if value == "":
                continue
            if isinstance(value, str):
                if value not in words:
                    words.append(value)
                cells.append(f'<c r="{column}{number}" t="s"><v>{words.index(value)}</v></c>')
            else:
                cells.append(f'<c r="{column}{number}"><v>{value}</v></c>')
        sheet.append(f'<row r="{number}">{"".join(cells)}</row>')
    space = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    with zipfile.ZipFile(path, "w") as book:
        book.writestr(
            "xl/sharedStrings.xml",
            f"<sst {space}>{''.join(f'<si><t>{word}</t></si>' for word in words)}</sst>",
        )
        book.writestr(
            "xl/worksheets/sheet1.xml",
            f"<worksheet {space}><sheetData>{''.join(sheet)}</sheetData></worksheet>",
        )


def test_opioid_instructions_are_scored_against_the_authors_doses_a_day(tmp_path):
    path = tmp_path / "opioid_sigs.xlsx"
    header = ("ID", "DESCRIPTION", "SIG", "DOSES_PER_DAY_DISCRETE", "DOSES_PER_DAY_FT")
    _workbook(path, [
        header,
        (10, "OXYCODONE 5 MG PO TABS", "Take 1 tablet by mouth every 6 hours as needed.", 4, ""),
        (20, "OXYCODONE 5 MG PO TABS", "Take 1 tablet by mouth 2 times daily.", 2, ""),
        (30, "ZZMADEUP 5-325 MG PO TABS", "Take 1 tablet by mouth as needed.", "", 6),
        (40, "OXYCODONE 5 MG PO TABS", "Take 1 tablet by mouth once for 1 dose.", 1, ""),
        (50, "OXYCODONE 5 MG PO TABS", "Take 1 tablet by mouth nightly.", 3, ""),
        (60, "OXYCODONE 5 MG PO TABS", "Use as directed.", "", ""),
    ])
    rows = list(stress.sig_rows(path))
    assert rows[0]["SIG"].startswith("Take 1 tablet") and rows[0]["DOSES_PER_DAY_FT"] == ""
    study = stress.score_sigs(rows)["study_part"]
    assert study["prescriptions"] == 6 and study["with_count"] == 5
    assert (study["same"], study["no_count"], study["unread"], study["different"]) == (
        0.4, 0.2, 0.2, 0.2
    )
    assert study["products"] == 2
    assert study["product_known"] == 0.5 and study["product_row"] == 0.5
    assert study["commonest"]["no_row"] == [("ZZMADEUP 5-325 MG PO TABS", 1)]


def test_generated_patients_with_no_files_score_nothing(tmp_path):
    result = stress.score_patients(tmp_path, tmp_path / "printed")
    assert result["files"] == 0 and result["patients"] == 0
