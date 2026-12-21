"""The reading gaps the stress tests showed, each on invented text."""

from __future__ import annotations

import pytest
from PIL import Image, ImageDraw

from medextract import pdftext
from medextract.dictionary import is_known
from medextract.normalize import drug_of, normalize_dose, normalize_frequency, normalize_name
from medextract.pdftext import PageText
from medextract.rules import extract_rules


def _rows(text: str) -> list[tuple[str, str, str | None]]:
    page = PageText(number=1, kind="text", text=text)
    found = extract_rules([page])
    return [(row["medication_name"], row["dose"], row["frequency"]) for row in found]


@pytest.mark.parametrize(
    ("said", "read"),
    [
        ("300 mg, QW", "weekly"),
        ("18 gram, 1/week", "weekly"),
        ("once a week", "weekly"),
        ("every 2 weeks", "every 2 weeks"),
        ("every other week", "every 2 weeks"),
        ("1 every 1 Days", "once daily"),
        ("every 3 months", "every 3 months"),
        ("qod", "every other day"),
        ("6000 IU, biw", "twice weekly"),
        ("monthly", "monthly"),
        ("1-0-0", "once daily"),
        ("1-0-1", "twice daily"),
        ("1-1-1-1", "four times daily"),
        ("q.4-6h. p.r.n. pain", "every 4 to 6 hours as needed"),
        ("q.6h.", "every 6 hours"),
    ],
)
def test_frequency_wordings_from_the_fda_reports(said, read):
    assert normalize_frequency(said) == read


@pytest.mark.parametrize(
    "said", ["0-0-0", "call 555-1-0-0", "1-2-2024", "2 to 3 times", "360 mg, single"]
)
def test_wordings_that_are_not_a_schedule_stay_unread(said):
    assert normalize_frequency(said) is None


@pytest.mark.parametrize(
    ("said", "read"),
    [
        ("20?g/day", "20 mcg"),
        ("48 \ufffdg, qid", "48 mcg"),
        ("250 per 50 microgram", "250/50 mcg"),
        ("0.64ml 6mg", "6 mg"),
        ("5 mL (250 mg)", "250 mg"),
        ("10 mg/5mL", "10 mg"),
        ("5 mL twice daily", "5 mL"),
        ("1 per 1 day", None),
    ],
)
def test_dose_wordings_from_the_fda_reports(said, read):
    assert normalize_dose(said) == read


def test_drugs_listed_in_one_sentence_each_get_a_row():
    rows = _rows(
        "MEDICATIONS: Crestor 20 mg p.o. daily, hydrochlorothiazide 25 mg p.o. daily, "
        "Zzunknown spray 27.5 mcg twice a day and ibuprofen as needed.\n"
    )
    assert ("Crestor", "20 mg", "once daily") in rows
    # The unknown drug's "twice a day" is not taken for the one before it.
    assert ("hydrochlorothiazide", "25 mg", "once daily") in rows
    assert len(rows) == 2


def test_a_sentence_that_says_the_drug_is_not_taken_gives_no_row():
    assert _rows("She is allergic to amoxicillin 500 mg.\n") == []
    assert _rows("D/C'd: glipizide 5 mg daily on 2025-06-17\n") == []
    assert _rows("We stopped her lisinopril 10 mg last week.\n") == []
    assert _rows("He was previously on metoprolol 50 mg.\n") == []


def test_half_of_a_hyphenated_pair_is_not_a_second_drug():
    rows = _rows("3. Fluticasone-salmeterol 250/50 mcg inhaled BID.\n")
    assert [name for name, _, _ in rows] == ["Fluticasone-salmeterol"]


def test_how_a_tablet_releases_stays_with_the_name():
    rows = _rows("Metformin ER 500 mg twice daily\nBupropion Hydrochloride (XL) 150 mg daily\n")
    assert rows == [
        ("Metformin ER", "500 mg", "twice daily"),
        ("Bupropion Hydrochloride (XL)", "150 mg", "once daily"),
    ]
    # The row keeps the "er". A rule that asks which drug it is gets metformin.
    assert normalize_name("Metformin ER") == "metformin er"
    assert drug_of("metformin er") == "metformin"
    assert drug_of("toprol xl") == "metoprolol"
    assert drug_of("lisinopril") == "lisinopril"


def test_words_that_are_not_drugs_are_not_rows():
    assert _rows("less than 5 mg was given\napproximately 20 mL of fluid\n") == []


def test_specialty_drugs_from_the_fda_file_are_known():
    for name in ("Dupixent", "pembrolizumab", "Keytruda", "lenalidomide", "Shingrix"):
        assert is_known(name), name
    assert normalize_name("Skyrizi") == "risankizumab"
    for word in ("iron", "calcium", "oxygen", "vitamins", "alcohol"):
        assert not is_known(word), word


def _striped_page() -> Image.Image:
    page = Image.new("RGB", (400, 520), "white")
    draw = ImageDraw.Draw(page)
    for top in range(40, 480, 24):
        draw.rectangle((40, top, 360, top + 8), fill="black")
    return page


@pytest.mark.parametrize("angle", [0, 30, 90, 145])
def test_skew_angle_finds_how_far_a_page_was_turned(angle):
    turned = _striped_page().rotate(angle, expand=True, fillcolor="white")
    found = pdftext.skew_angle(turned)
    # Turning by what it found leaves the lines level, either way up.
    assert min((found + angle) % 180, 180 - (found + angle) % 180) <= 2


def test_boxes_go_back_onto_the_page_as_scanned():
    size, turned = (400, 200), (200, 400)
    word = {"text": "x", "x": 0.0, "y": 0.0, "w": 0.1, "h": 0.05}
    # The page was turned a quarter counter-clockwise, so the turned page's
    # top left corner was the scan's top right.
    (back,) = pdftext._boxes_back((word,), 90, size, turned)
    assert back["x"] + back["w"] == pytest.approx(1.0)
    assert back["y"] == pytest.approx(0.0)
    assert back["w"] == pytest.approx(0.05) and back["h"] == pytest.approx(0.1)
    (same,) = pdftext._boxes_back((word,), 0, size, size)
    assert same == word


def test_a_page_read_surely_is_never_turned(monkeypatch):
    calls = []

    def sure(image):
        calls.append(image.size)
        return "text", ({"text": "a", "x": 0, "y": 0, "w": 0.1, "h": 0.1},), 95.0

    monkeypatch.setattr(pdftext, "ocr_image", sure)
    turn, text, _, confidence = pdftext.ocr_upright(_striped_page())
    assert (turn, text, confidence) == (0, "text", 95.0)
    assert len(calls) == 1


def test_an_unsure_page_is_turned_only_when_that_reads_much_surer(monkeypatch):
    page = _striped_page().rotate(90, expand=True, fillcolor="white")
    words = tuple({"text": "a", "x": 0.1, "y": 0.1, "w": 0.1, "h": 0.1} for _ in range(6))

    def by_shape(image):
        # Upright again (taller than wide) reads well; sideways reads badly.
        return ("good", words, 92.0) if image.height > image.width else ("bad", words, 30.0)

    monkeypatch.setattr(pdftext, "ocr_image", by_shape)
    turn, text, back, confidence = pdftext.ocr_upright(page)
    assert turn in (90, 270) and text == "good" and confidence == 92.0
    assert len(back) == 6

    monkeypatch.setattr(pdftext, "ocr_image", lambda image: ("bad", words, 35.0))
    assert pdftext.ocr_upright(page)[0] == 0
