#!/usr/bin/env python3
"""Write the synthetic handwritten notes: two PDFs and one photo.

There is no real handwriting here. Each note is drawn with a free
handwriting-style font, word by word, with the size, baseline and slant
jittered, then skewed and speckled like a scan or a phone photo. That is
easier to read than a real clinician's hand, so the scores for this set are
an upper bound, not a forecast. The three hands go from neat to cursive so
the report shows where the reader starts to fail.

Fonts (Debian/Ubuntu packages, free licenses): fonts-femkeklaver,
fonts-dkg-handwriting, fonts-kristi, fonts-liberation.

    sudo apt-get install -y fonts-femkeklaver fonts-dkg-handwriting fonts-kristi fonts-liberation
    python scripts/generate_handwritten.py

The outputs are committed, so nobody needs the fonts to run the demo.
"""

from __future__ import annotations

import io
import json
import random
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "data" / "samples"
TRUTH = ROOT / "data" / "ground_truth"
DISCLAIMER = "SYNTHETIC FICTIONAL DOCUMENT — NOT A REAL PATIENT — NOT FOR CLINICAL USE"

FONTS = {
    "neat": "/usr/share/fonts/truetype/femkeklaver/femkeklaver.ttf",
    "casual": "/usr/share/fonts/truetype/fifthhorseman/dkg.ttf",
    "cursive": "/usr/share/fonts/truetype/kristi/Kristi.ttf",
    "print": "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
}

CASES = [
    {
        "case_id": "hand-reyes-note",
        "file": "hand-reyes-note.pdf",
        "title": "Handwritten clinic note, neat hand",
        "summary": "Handwritten: a typed cover page, then a clinic note in a neat printed hand.",
        "hand": "neat",
        "size": 58,
        "ink": (28, 36, 110),
        "ruled": True,
        "cover": [
            "Treatment request (fictional)",
            "Patient: Marisol Reyes. Member ID: SYN-48213.",
            "Requested: continued coverage of diabetes and blood pressure treatment.",
            "Attached: one handwritten clinic note from the treating office.",
        ],
        "lines": [
            "Clinic note 3/14/2025",
            "Ordering provider: Dr. Elena Park",
            "Pt seen for f/u DM2 and HTN. BP 148/92.",
            "Metformin 500 mg PO BID, start 3/14/2025",
            "Lisinopril 10 mg daily, start 1/8/2024",
            "Atorvastatin 40 mg at bedtime, start 1/8/2024",
            "Stopped ibuprofen 400 mg - GI upset",
            "RTC 6 wks",
        ],
        "medications": [
            ("metformin", "500 mg", "twice daily", "2025-03-14", "Dr. Elena Park"),
            ("lisinopril", "10 mg", "once daily", "2024-01-08", "Dr. Elena Park"),
            ("atorvastatin", "40 mg", "at bedtime", "2024-01-08", "Dr. Elena Park"),
        ],
    },
    {
        "case_id": "hand-brandt-rx",
        "file": "hand-brandt-rx.png",
        "title": "Prescription photo, casual hand",
        "summary": "Handwritten: a phone photo of a prescription pad, saved as an image file.",
        "hand": "casual",
        "size": 70,
        "ink": (20, 20, 24),
        "photo": True,
        "header": [
            "Brandt Family Medicine (fictional)",
            "Prescriber: Dr. Tomas Brandt",
        ],
        "lines": [
            "Pt: Colin Abara     2/3/2025",
            "Amlodipine 5 mg once daily, start 2/3/2025",
            "Levothyroxine 75 mcg every morning",
            "Refills: 3",
        ],
        "medications": [
            ("amlodipine", "5 mg", "once daily", "2025-02-03", "Dr. Tomas Brandt"),
            ("levothyroxine", "75 mcg", "once daily", None, "Dr. Tomas Brandt"),
        ],
    },
    {
        "case_id": "hand-quinn-cursive",
        "file": "hand-quinn-cursive.pdf",
        "title": "Handwritten orders, cursive",
        "summary": "Handwritten: joined-up cursive, the hardest of the three hands.",
        "hand": "cursive",
        "size": 84,
        "ink": (24, 30, 96),
        "lines": [
            "Prescriber: Dr. Nora Quinn",
            "Sertraline 50 mg daily, start 5/6/2025",
            "Gabapentin 300 mg TID, start 11/12/2024",
            "Warfarin 5 mg daily, start 9/9/2023",
        ],
        "medications": [
            ("sertraline", "50 mg", "once daily", "2025-05-06", "Dr. Nora Quinn"),
            ("gabapentin", "300 mg", "three times daily", "2024-11-12", "Dr. Nora Quinn"),
            ("warfarin", "5 mg", "once daily", "2023-09-09", "Dr. Nora Quinn"),
        ],
    },
]


def main() -> None:
    for name, path in FONTS.items():
        if not Path(path).is_file():
            raise SystemExit(f"Missing the {name} font at {path}. See this file's docstring.")
    for index, case in enumerate(CASES):
        rng = random.Random(4100 + index)
        sheet = _note(case, rng)
        dest = SAMPLES / case["file"]
        if case.get("photo"):
            sheet.save(dest, format="PNG", optimize=True)
        else:
            _write_pdf(case, sheet, dest)
        page = 2 if case.get("cover") else 1
        truth = {
            "case_id": case["case_id"],
            "synthetic": True,
            "medications": [
                {
                    "medication_name": name,
                    "dose": dose,
                    "frequency": frequency,
                    "start_date": start,
                    "prescriber": prescriber,
                    "source_page": page,
                    "source_kind": "handwritten",
                }
                for name, dose, frequency, start, prescriber in case["medications"]
            ],
        }
        (TRUTH / f"{case['case_id']}.json").write_text(
            json.dumps(truth, indent=2) + "\n", encoding="utf-8"
        )
    manifest_path = SAMPLES / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    ours = {case["case_id"] for case in CASES}
    kept = [case for case in manifest["cases"] if case["case_id"] not in ours]
    kept.extend(
        {
            "case_id": case["case_id"],
            "file": case["file"],
            "title": case["title"],
            "summary": case["summary"],
            "synthetic": True,
            "set": "handwritten",
        }
        for case in CASES
    )
    manifest["cases"] = kept
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {len(CASES)} handwritten notes in {SAMPLES}")


def _note(case: dict, rng: random.Random) -> Image.Image:
    photo = bool(case.get("photo"))
    width, height = (1500, 1150) if photo else (1700, 2200)
    paper = (252, 250, 243) if not photo else (247, 245, 238)
    sheet = Image.new("RGB", (width, height), paper)
    draw = ImageDraw.Draw(sheet)
    label = ImageFont.truetype(FONTS["print"], 24)
    draw.text((60, 36), DISCLAIMER, font=label, fill=(150, 42, 42))
    y = 120
    head = ImageFont.truetype(FONTS["print"], 34)
    for line in case.get("header", []):
        draw.text((60, y), line, font=head, fill=(40, 40, 40))
        y += 52
    if case.get("header"):
        draw.line((60, y + 8, width - 60, y + 8), fill=(90, 90, 90), width=3)
        y += 40
    step = int(case["size"] * 2.0)
    y += 30
    for line in case["lines"]:
        if case.get("ruled"):
            rule_y = y + int(case["size"] * 1.25)
            draw.line((40, rule_y, width - 40, rule_y), fill=(176, 200, 226), width=2)
        _write_line(sheet, line, (90 + rng.randint(-14, 30), y), case, rng)
        y += step + rng.randint(-8, 8)
    sheet = sheet.rotate(
        rng.uniform(1.6, 2.4) if photo else rng.uniform(-1.0, 1.0),
        resample=Image.Resampling.BICUBIC,
        fillcolor=(96, 90, 84) if photo else paper,
        expand=photo,
    )
    if photo:
        sheet = _shade(sheet)
    sheet = sheet.filter(ImageFilter.GaussianBlur(0.6))
    _speckle(sheet, rng)
    return sheet


def _write_line(sheet: Image.Image, line: str, origin: tuple[int, int], case: dict, rng) -> None:
    """Draw one line word by word so no two words sit quite alike."""

    x, y = origin
    for word in line.split(" "):
        if not word:
            x += int(case["size"] * 0.35)
            continue
        size = case["size"] + rng.randint(-3, 3)
        font = ImageFont.truetype(FONTS[case["hand"]], size)
        box = font.getbbox(word)
        layer = Image.new("RGBA", (box[2] + 40, int(size * 2.2)), (0, 0, 0, 0))
        shade = rng.randint(-12, 14)
        ink = tuple(max(0, min(255, channel + shade)) for channel in case["ink"])
        ImageDraw.Draw(layer).text((20, int(size * 0.4)), word, font=font, fill=(*ink, 235))
        layer = layer.rotate(rng.uniform(-1.6, 1.6), resample=Image.Resampling.BICUBIC, expand=False)
        sheet.paste(layer, (x - 20, y - int(size * 0.4) + rng.randint(-4, 4)), layer)
        x += box[2] + int(size * 0.32) + rng.randint(-4, 6)


def _shade(sheet: Image.Image) -> Image.Image:
    """Uneven light across a phone photo: darker toward one corner."""

    width, height = sheet.size
    gradient = Image.linear_gradient("L").resize((width, height)).rotate(35, expand=False)
    dark = Image.new("RGB", sheet.size, (70, 66, 60))
    return Image.composite(sheet, dark, gradient.point(lambda value: 205 + value // 5))


def _speckle(sheet: Image.Image, rng: random.Random) -> None:
    pixels = sheet.load()
    width, height = sheet.size
    for _ in range((width * height) // 110):
        x = rng.randrange(width)
        y = rng.randrange(height)
        delta = rng.randint(-34, 34)
        pixels[x, y] = tuple(max(0, min(255, channel + delta)) for channel in pixels[x, y])


def _write_pdf(case: dict, sheet: Image.Image, dest: Path) -> None:
    document = pymupdf.open()
    try:
        if case.get("cover"):
            page = document.new_page(width=612, height=792)
            page.insert_text((48, 40), DISCLAIMER, fontsize=8, fontname="hebo")
            y = 96
            for index, line in enumerate(case["cover"]):
                page.insert_text(
                    (48, y), line, fontsize=14 if index == 0 else 11, fontname="tiro"
                )
                y += 30 if index == 0 else 20
        blob = io.BytesIO()
        sheet.save(blob, format="JPEG", quality=80)
        page = document.new_page(width=612, height=792)
        page.insert_image(pymupdf.Rect(0, 0, 612, 792), stream=blob.getvalue())
        document.set_metadata(
            {
                "title": "SYNTHETIC fictional case",
                "author": "synthetic-demo",
                "subject": "SYNTHETIC — not a real patient",
            }
        )
        document.save(dest, deflate=True)
    finally:
        document.close()


if __name__ == "__main__":
    main()
