"""Read handwritten pages with a small open model that runs on this machine.

Tesseract is built for print and does badly on handwriting. RapidOCR ships
its PP-OCR models inside the pip package, so there is no download step, no
account and no network call. It is still a general reader, not one trained on
clinical handwriting: it confuses look-alike characters (``O`` and ``0``,
``g`` and ``q``) and misspells drug names. ``tidy_line`` repairs the handful
of confusions that are safe to repair and reports each one, and the pipeline
sends every value read from handwriting to a person.
"""

from __future__ import annotations

import difflib
import logging
import re
from dataclasses import dataclass
from functools import lru_cache

from PIL import Image

from medextract.paths import config_dir

_UNIT_AFTER_NUMBER = re.compile(r"(?<=\d)(\s*)(mcq|mcy|mq|my)\b", re.IGNORECASE)
_UNIT_FIX = {"mq": "mg", "my": "mg", "mcq": "mcg", "mcy": "mcg"}
# A number written with letter look-alikes: "5OO", "1O", "I0". At least one
# real digit is required, so a word such as "IO" or "lol" is left alone.
_DIGITISH = re.compile(r"(?<![A-Za-z0-9])(?=[OoIl]*\d)[\dOoIl]{2,}(?![A-Za-z0-9])")
# Two look-alike letters and nothing else, straight before a unit: "IO mg".
_LETTERS_BEFORE_UNIT = re.compile(
    r"(?<![A-Za-z0-9])([Il][Oo]|[Oo][Il]|[Il]{2})(?=\s*(?:mg|mcg|ml|units?|meq|mq|my|mcq|mcy)\b)",
    re.IGNORECASE,
)
_SIG_FIX = (
    (re.compile(r"\bB[1Il]D\b"), "BID"),
    (re.compile(r"\bT[1Il]D\b"), "TID"),
    (re.compile(r"\bQ[1Il]D\b"), "QID"),
    (re.compile(r"\b[pP][0O]\b"), "PO"),
)
# A word of five or more letters followed by a number sits where a drug name
# sits in an order ("Lisincpril 10 mg"). Only such a word is spell-checked.
_NAME_SLOT = re.compile(r"\b([A-Za-z]{5,})(?=\s+\d)")
_NAME_CUTOFF = 0.8
# "POBID" and "Amlodipine5 mg": the reader drops a space now and then.
_GLUED_SIG = re.compile(r"\bPO(BID|TID|QID|QD|QHS|QAM)\b")
_GLUED_DOSE = re.compile(r"(?<=[A-Za-z]{4})(?=\d+(?:\.\d+)?\s*(?:mg|mcg|ml|units?|meq)\b)", re.I)
# A line the reader scores below this is treated as not read at all.
_UNCLEAR_BELOW = 0.5


@dataclass(frozen=True)
class HandwritingRead:
    text: str
    words: tuple[dict, ...]
    notes: tuple[str, ...]
    # Lowest line score from the reader, 0 to 1. None when nothing was read.
    lowest_score: float | None


def reader_available() -> bool:
    try:
        import rapidocr  # noqa: F401
    except ImportError:
        return False
    return True


@lru_cache(maxsize=1)
def _engine():
    from rapidocr import RapidOCR

    # use_cls off: the direction step sometimes turns an upright handwritten
    # line upside down and reads nonsense. text_score 0: the reader would
    # otherwise drop an unclear line without a word, and a dropped line can
    # be a missing medication. Unclear lines are reported instead.
    engine = RapidOCR(
        params={
            "Global.use_cls": False,
            "Global.text_score": 0.0,
            "Global.log_level": "error",
        }
    )
    logging.getLogger("RapidOCR").setLevel(logging.ERROR)
    return engine


@lru_cache(maxsize=1)
def drug_names() -> tuple[str, ...]:
    path = config_dir() / "drug_names.txt"
    if not path.is_file():
        return ()
    names = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip().lower()
        if line and not line.startswith("#"):
            names.append(line)
    return tuple(names)


def read_handwriting(image: Image.Image) -> HandwritingRead:
    """Read one page image. Lines come back top to bottom, left to right."""

    import numpy

    result = _engine()(numpy.asarray(image.convert("RGB")))
    boxes = result.boxes if result.boxes is not None else []
    texts = result.txts or ()
    scores = result.scores or ()
    width, height = image.size
    pieces = []
    for box, text, score in zip(boxes, texts, scores, strict=False):
        if not str(text).strip():
            continue
        xs = [float(point[0]) for point in box]
        ys = [float(point[1]) for point in box]
        pieces.append(
            {
                "text": str(text).strip(),
                "score": float(score),
                "x0": min(xs),
                "x1": max(xs),
                "y0": min(ys),
                "y1": max(ys),
            }
        )
    lines: list[str] = []
    words: list[dict] = []
    notes: list[str] = []
    unclear = [piece for piece in pieces if piece["score"] < _UNCLEAR_BELOW]
    if unclear:
        count = len(unclear)
        notes.append(
            f"{count} line{'s' if count != 1 else ''} could not be read, so look over "
            "the page for anything that is not listed"
        )
    pieces = [piece for piece in pieces if piece["score"] >= _UNCLEAR_BELOW]
    for row in _rows(pieces):
        tidied: list[str] = []
        for piece in row:
            clean, changed = tidy_line(piece["text"])
            notes.extend(changed)
            tidied.append(clean)
            words.extend(_word_boxes(piece, clean, width, height))
        lines.append(" ".join(tidied))
    lowest = min((piece["score"] for piece in pieces), default=None)
    return HandwritingRead(
        text="\n".join(lines),
        words=tuple(words),
        notes=tuple(dict.fromkeys(notes)),
        lowest_score=lowest,
    )


def tidy_line(text: str) -> tuple[str, list[str]]:
    """Repair look-alike characters. Returns the line and what was changed."""

    notes: list[str] = []

    def swap(pattern: re.Pattern, replace) -> None:
        nonlocal text

        def note(match: re.Match) -> str:
            new = replace(match)
            if new != match.group(0):
                notes.append(f"read '{match.group(0).strip()}' as '{new.strip()}'")
            return new

        text = pattern.sub(note, text)

    digits = str.maketrans({"O": "0", "o": "0", "I": "1", "l": "1"})
    swap(_DIGITISH, lambda match: match.group(0).translate(digits))
    swap(_LETTERS_BEFORE_UNIT, lambda match: match.group(0).translate(digits))
    swap(
        _UNIT_AFTER_NUMBER,
        lambda match: match.group(1) + _UNIT_FIX[match.group(2).lower()],
    )
    for pattern, fixed in _SIG_FIX:
        swap(pattern, lambda match, fixed=fixed: fixed)
    # Putting a lost space back changes no character, so it is not reported.
    text = _GLUED_SIG.sub(r"PO \1", text)
    text = _GLUED_DOSE.sub(" ", text)
    swap(_NAME_SLOT, lambda match: closest_drug_name(match.group(1)) or match.group(1))
    return text, notes


def closest_drug_name(word: str) -> str | None:
    """The listed drug name a misread word most likely is, or None.

    A word that is already a listed name, or is not close to one, is left as
    it is. The first letter must match so "morning" never becomes a drug.
    """

    names = drug_names()
    lowered = word.lower()
    if not names or lowered in names:
        return None
    close = difflib.get_close_matches(lowered, names, n=2, cutoff=_NAME_CUTOFF)
    if not close or close[0][0] != lowered[0]:
        return None
    if len(close) == 2:
        first = difflib.SequenceMatcher(None, lowered, close[0]).ratio()
        second = difflib.SequenceMatcher(None, lowered, close[1]).ratio()
        if first - second < 0.05:
            # Two listed names fit about equally. Guessing between two drugs
            # is worse than leaving the misspelling for the reviewer.
            return None
    return close[0].capitalize() if word[:1].isupper() else close[0]


def _rows(pieces: list[dict]) -> list[list[dict]]:
    """Group reader boxes that share a line of writing."""

    rows: list[list[dict]] = []
    for piece in sorted(pieces, key=lambda item: (item["y0"] + item["y1"]) / 2):
        middle = (piece["y0"] + piece["y1"]) / 2
        if rows:
            last = rows[-1][-1]
            if last["y0"] < middle < last["y1"]:
                rows[-1].append(piece)
                continue
        rows.append([piece])
    for row in rows:
        row.sort(key=lambda item: item["x0"])
    return rows


def _word_boxes(piece: dict, text: str, width: int, height: int) -> list[dict]:
    """Split a line box into word boxes by letter count.

    The reader gives one box per line. Splitting it in proportion to each
    word's length is close enough for a highlight on the page.
    """

    tokens = text.split()
    if not tokens:
        return []
    total = sum(len(token) for token in tokens) + len(tokens) - 1
    span = piece["x1"] - piece["x0"]
    out = []
    cursor = 0
    for token in tokens:
        out.append(
            {
                "text": token,
                "x": (piece["x0"] + span * cursor / total) / width,
                "y": piece["y0"] / height,
                "w": max(span * len(token) / total / width, 0.004),
                "h": max((piece["y1"] - piece["y0"]) / height, 0.004),
            }
        )
        cursor += len(token) + 1
    return out
