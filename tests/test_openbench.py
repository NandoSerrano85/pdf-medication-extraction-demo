"""The visit conversations and patient summaries on the scorecard."""

from pathlib import Path

from medextract.openbench import (
    load_summaries,
    render_more,
    score_more,
    score_summaries,
    summary_medications,
)
from medextract.scorecard import build_scorecard, render, write_scorecard

# Invented in the sets' file formats. Nothing here is from the real sets.
SUMMARY = """<?xml version="1.0"?>
<ClinicalDocument xmlns="urn:hl7-org:v3">
  <title>Patient Record: Test Person</title>
  <component><structuredBody>
    <component><section>
      <title>Medications</title>
      <text><table>
        <thead><tr><th>Start</th><th>Stop</th><th>Description</th><th>Code</th></tr></thead>
        <tbody>
          <tr><td>2020-03-01T08:00:00-05:00</td><td></td>
              <td>Simvastatin 20 MG Oral Tablet</td><td>rxnorm 312961</td></tr>
          <tr><td>2021-03-01T08:00:00-05:00</td><td></td>
              <td>Simvastatin 20 MG Oral Tablet</td><td>rxnorm 312961</td></tr>
          <tr><td>2021-06-01T08:00:00-05:00</td><td></td>
              <td>Zzzpack 28 Day Pack</td><td>rxnorm 1</td></tr>
        </tbody>
      </table></text>
      {entries}
    </section></component>
    <component><section>
      <title>Vital Signs</title>
      <text><table><tbody><tr><td>Metformin 500 MG never printed</td></tr></tbody></table></text>
    </section></component>
  </structuredBody></component>
</ClinicalDocument>
"""
ENTRY = """<entry><substanceAdministration>
  <effectiveTime><low value="{low}"/></effectiveTime>
  <consumable><manufacturedProduct><manufacturedMaterial>
    <name>{name}</name>
  </manufacturedMaterial></manufacturedProduct></consumable>
</substanceAdministration></entry>"""



def _summary(folder: Path, name: str = "one.xml") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    entries = "".join(
        ENTRY.format(low=low, name=drug)
        for low, drug in (
            ("20200301080000", "Simvastatin 20 MG Oral Tablet"),
            ("20210301080000", "Simvastatin 20 MG Oral Tablet"),
            ("20210601080000", "Zzzpack 28 Day Pack"),
        )
    )
    path = folder / name
    path.write_text(SUMMARY.format(entries=entries), encoding="utf-8")
    return path


def test_summary_list_keeps_every_start_date(tmp_path):
    assert summary_medications(_summary(tmp_path)) == {
        "Simvastatin 20 MG Oral Tablet": {"2020-03-01", "2021-03-01"},
        "Zzzpack 28 Day Pack": {"2021-06-01"},
    }


def test_a_summary_is_printed_and_read_like_any_document(tmp_path):
    score = score_summaries([_summary(tmp_path / "set")], tmp_path / "printed")
    assert (score["patients"], score["medications"]) == (1, 2)
    assert score["name_found"] == 1
    assert score["row_reported"] == 1
    assert score["dose"] == {"labeled": 1, "right": 1, "wrong": 0, "rate": 1.0}
    assert score["page_right"] == 1
    # A section that is not printed cannot add a row.
    assert score["rows_not_in_the_list"] == 0
    assert score["most_missed"] == [["Zzzpack 28 Day Pack", 1]]


def test_scorecard_scores_the_summaries_and_carries_them_forward(tmp_path):
    bench, reports = tmp_path / "bench", tmp_path / "reports"
    for index in range(5):
        _summary(bench / "summaries", f"{index}.xml")
    assert len(load_summaries(bench)) == 5
    card = build_scorecard(
        outputs=tmp_path / "outputs", reports=reports, benchmarks=bench,
        labels=tmp_path / "labels",
    )
    more = card["more_open_data"]
    assert more["summaries"]["study_part"]["patients"] == 1
    assert more["summaries"]["held_back_part"]["patients"] == 4
    # Mistakes are listed only for the part open for study.
    assert "most_missed" not in more["summaries"]["held_back_part"]
    write_scorecard(card, reports)
    text = (reports / "scorecard.md").read_text()
    assert "Synthea patient summaries" in text

    again = build_scorecard(
        outputs=tmp_path / "outputs", reports=reports, benchmarks=tmp_path / "missing",
        labels=tmp_path / "labels",
    )
    assert again["more_open_data"]["summaries"]["carried_forward"] is True
    assert (
        again["more_open_data"]["summaries"]["held_back_part"]
        == more["summaries"]["held_back_part"]
    )
    assert render(again).count("carried forward") == 1


def test_nothing_on_the_machine_scores_nothing(tmp_path):
    assert score_more(tmp_path) == {}
    assert render_more({}) == []
