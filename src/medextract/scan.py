"""Render a PDF page to a skewed, noisy image and embed it with no text layer.

Used by the sample generator. The point of the noise is to make a page look
like a scan, not to destroy the type.
"""

from __future__ import annotations

import io
import random
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw, ImageFont

_STAMP_FONT = "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"


def rasterize_page(page: pymupdf.Page, *, seed: int, skew_degrees: float) -> bytes:
    zoom = 160 / 72
    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    image = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
    paper = Image.new("RGB", image.size, (250, 245, 232))
    image = Image.blend(image, paper, 0.14)
    image = image.rotate(
        skew_degrees,
        resample=Image.Resampling.BICUBIC,
        expand=True,
        fillcolor=(236, 232, 223),
    )
    encoded = io.BytesIO()
    image.save(encoded, format="JPEG", quality=74)
    image = Image.open(io.BytesIO(encoded.getvalue())).convert("RGB")
    _sprinkle_noise(image, seed)
    _stamp(image)
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def write_image_pdf(images: list[bytes], dest: Path) -> None:
    document = pymupdf.open()
    try:
        for blob in images:
            page = document.new_page(width=612, height=792)
            page.insert_image(pymupdf.Rect(18, 18, 594, 774), stream=blob)
        document.set_metadata(
            {
                "title": "SYNTHETIC fictional case",
                "author": "synthetic-demo",
                "subject": "SYNTHETIC — not a real patient",
            }
        )
        document.save(dest)
    finally:
        document.close()


def replace_pages_with_scans(
    src: Path,
    dest: Path,
    page_indexes: set[int],
    *,
    seed: int,
    skews: list[float],
) -> None:
    """Copy ``src`` and swap selected pages (0-based) for image-only scans."""

    original = pymupdf.open(src)
    output = pymupdf.open()
    try:
        for index, page in enumerate(original):
            if index not in page_indexes:
                output.insert_pdf(original, from_page=index, to_page=index)
                continue
            blob = rasterize_page(
                page,
                seed=seed + index,
                skew_degrees=skews[index % len(skews)],
            )
            scanned = output.new_page(width=612, height=792)
            scanned.insert_image(pymupdf.Rect(18, 18, 594, 774), stream=blob)
        output.set_metadata(
            {
                "title": "SYNTHETIC fictional case",
                "author": "synthetic-demo",
                "subject": "SYNTHETIC — not a real patient",
            }
        )
        output.save(dest)
    finally:
        output.close()
        original.close()


def _sprinkle_noise(image: Image.Image, seed: int) -> None:
    rng = random.Random(seed)
    pixels = image.load()
    width, height = image.size
    for _ in range((width * height) // 90):
        x = rng.randrange(width)
        y = rng.randrange(height)
        red, green, blue = pixels[x, y]
        delta = rng.randint(-40, 40)
        pixels[x, y] = (
            _clamp(red + delta),
            _clamp(green + delta),
            _clamp(blue + delta),
        )


def _stamp(image: Image.Image) -> None:
    draw = ImageDraw.Draw(image, "RGBA")
    try:
        font = ImageFont.truetype(_STAMP_FONT, 34)
    except OSError:
        font = ImageFont.load_default()
    label = "SCANNED COPY"
    draw.text((image.width - 310, image.height - 72), label, fill=(150, 42, 42, 150), font=font)


def _clamp(value: int) -> int:
    return max(0, min(255, value))
