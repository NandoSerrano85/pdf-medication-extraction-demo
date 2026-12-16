"""Per-page text for born-digital PDFs, and Tesseract for image-only pages."""

from __future__ import annotations

import os
import re
import shutil
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import pymupdf
from PIL import Image

# A page with almost no letters is treated as an image even if a stray
# watermark character survived embedding.
_MIN_TEXT_CHARS = 20
_OCR_DPI = 200
_OCR_TIMEOUT = 30
_OCR_WORKERS_ENV = "MEDEXTRACT_OCR_WORKERS"
_MAX_OCR_WORKERS = 4


@dataclass(frozen=True)
class PageText:
    number: int
    kind: str  # "text" or "ocr"
    text: str
    # Fractional word boxes for scanned pages, filled once during extraction.
    words: tuple[dict, ...] = ()


def tesseract_available() -> bool:
    return shutil.which("tesseract") is not None


def read_pdf(path: Path) -> list[PageText]:
    document = pymupdf.open(path)
    try:
        pages: list[PageText] = []
        needs_ocr = False
        preliminary: list[tuple[int, str, str]] = []
        for index, page in enumerate(document, start=1):
            text = page.get_text("text") or ""
            letters = sum(1 for char in text if char.isalnum())
            if letters >= _MIN_TEXT_CHARS:
                preliminary.append((index, "text", _clean(text)))
            else:
                needs_ocr = True
                preliminary.append((index, "ocr", ""))
        if needs_ocr and not tesseract_available():
            raise RuntimeError(
                "This PDF has an image-only page and tesseract is not installed. "
                "Install the tesseract-ocr package and rerun."
            )
        scanned = [index for index, kind, _text in preliminary if kind == "ocr"]
        recognized = dict(zip(scanned, _ocr_pages(document, scanned), strict=True))
        for index, kind, text in preliminary:
            words: tuple[dict, ...] = ()
            if kind == "ocr":
                text, words = recognized[index]
                text = _clean(text)
            pages.append(PageText(number=index, kind=kind, text=text, words=words))
        return pages
    finally:
        document.close()


def ocr_workers() -> int:
    """How many pages Tesseract reads at once. ``MEDEXTRACT_OCR_WORKERS`` overrides."""

    configured = os.environ.get(_OCR_WORKERS_ENV, "")
    if configured.isdigit() and int(configured) > 0:
        return int(configured)
    return max(1, min(_MAX_OCR_WORKERS, os.cpu_count() or 1))


def _ocr_pages(
    document: pymupdf.Document, numbers: list[int]
) -> Iterator[tuple[str, tuple[dict, ...]]]:
    """OCR the given 1-based pages, several at a time, in the order given.

    Tesseract runs as its own process, so threads are enough to keep every
    core busy. Pages are rendered here, one batch at a time, because PyMuPDF
    is not thread-safe and a long scan should not sit in memory all at once.
    """

    workers = min(ocr_workers(), len(numbers))
    if workers <= 1:
        for number in numbers:
            yield ocr_page_content(document[number - 1])
        return
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for start in range(0, len(numbers), workers):
            images = [_render_for_ocr(document[n - 1]) for n in numbers[start : start + workers]]
            yield from pool.map(_ocr_image, images)


def ocr_page_content(page: pymupdf.Page) -> tuple[str, tuple[dict, ...]]:
    """One render, then text plus word boxes. The API must not call Tesseract."""

    return _ocr_image(_render_for_ocr(page))


def _render_for_ocr(page: pymupdf.Page) -> Image.Image:
    zoom = _OCR_DPI / 72
    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    return Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples).convert("L")


def _ocr_image(image: Image.Image) -> tuple[str, tuple[dict, ...]]:
    text, data = _tesseract_text_and_boxes(image)
    width, height = image.size
    grouped: dict[tuple, list[dict]] = {}
    for index, word in enumerate(data["text"]):
        if not str(word).strip():
            continue
        try:
            confidence = float(data["conf"][index])
        except (TypeError, ValueError):
            confidence = -1
        if confidence < 0:
            continue
        key = (data["block_num"][index], data["par_num"][index], data["line_num"][index])
        grouped.setdefault(key, []).append(
            {
                "text": str(word),
                "x": int(data["left"][index]) / width,
                "y": int(data["top"][index]) / height,
                "w": max(int(data["width"][index]) / width, 0.004),
                "h": max(int(data["height"][index]) / height, 0.004),
            }
        )
    words: list[dict] = []
    for line_words in grouped.values():
        words.extend(line_words)
    return text, tuple(words)


def _tesseract_text_and_boxes(image: Image.Image) -> tuple[str, dict]:
    """Run Tesseract once and read both the page text and the word table.

    Asking for the text and the boxes separately recognizes the page twice.
    """

    from pytesseract import pytesseract as engine

    # Tesseract's own OpenMP threads make a page slower, not faster, and they
    # fight each other when several pages run at once. One thread per page.
    if not os.environ.get("OMP_THREAD_LIMIT"):
        os.environ["OMP_THREAD_LIMIT"] = "1"
    with engine.save(image) as (base, source):
        engine.run_tesseract(
            source,
            base,
            "txt tsv",
            "eng",
            config="--psm 6 -c tessedit_create_tsv=1",
            timeout=_OCR_TIMEOUT,
        )
        text = Path(f"{base}.txt").read_text(encoding="utf-8")
        table = Path(f"{base}.tsv").read_text(encoding="utf-8")
    return text, engine.file_to_dict(table, "\t", -1)


def render_page_png(path: Path, page_number: int, *, zoom: float = 1.8) -> bytes:
    document = pymupdf.open(path)
    try:
        page = document[page_number - 1]
        pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        return pixmap.tobytes("png")
    finally:
        document.close()


def text_search_rects(path: Path, page_number: int, needle: str) -> list[dict]:
    """Normalized highlight boxes for a digital text page. Empty if not found."""

    if not needle.strip():
        return []
    document = pymupdf.open(path)
    try:
        page = document[page_number - 1]
        rects = _search(page, needle)
        if not rects:
            return []
        width = float(page.rect.width) or 1.0
        height = float(page.rect.height) or 1.0
        boxes = []
        for rect in rects:
            boxes.append(
                {
                    "x": rect.x0 / width,
                    "y": rect.y0 / height,
                    "w": max(rect.width / width, 0.01),
                    "h": max(rect.height / height, 0.01),
                }
            )
        return boxes
    finally:
        document.close()


def _search(page: pymupdf.Page, needle: str) -> list[pymupdf.Rect]:
    candidates = [needle.strip()]
    short = " ".join(needle.split())[:80]
    if short and short not in candidates:
        candidates.append(short)
    # First handful of words, which is usually "name dose".
    words = needle.split()
    if len(words) >= 2:
        candidates.append(" ".join(words[:4]))
    seen: list[pymupdf.Rect] = []
    for candidate in candidates:
        found = page.search_for(candidate)
        if found:
            seen.extend(found)
            break
    return seen


def match_word_boxes(words: list[dict], needle: str) -> list[dict]:
    """Pick the line whose words best cover the citation, as fractional boxes."""

    wanted = [token.lower() for token in re.findall(r"[A-Za-z0-9]{2,}", needle)][:6]
    if not wanted or not words:
        return []
    # Words were stored in reading order. Group into lines by a shared top.
    lines: list[list[dict]] = []
    for word in words:
        if lines and abs(word["y"] - lines[-1][0]["y"]) < 0.012:
            lines[-1].append(word)
        else:
            lines.append([word])
    best: list[dict] = []
    best_score = 1  # require at least two hits so a stray word is not a highlight
    for line in lines:
        blob = " ".join(str(item["text"]).lower() for item in line)
        score = sum(1 for token in wanted if token in blob)
        if score > best_score:
            best_score = score
            best = [
                item
                for item in line
                if any(token in str(item["text"]).lower() for token in wanted)
            ]
    return [
        {"x": item["x"], "y": item["y"], "w": item["w"], "h": item["h"]}
        for item in best
    ]


def _clean(text: str) -> str:
    text = text.replace("\u00ad", "")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in text.split("\n")]
    cleaned: list[str] = []
    blank = 0
    for line in lines:
        if not line.strip():
            blank += 1
            if blank <= 1:
                cleaned.append("")
            continue
        blank = 0
        cleaned.append(line.strip())
    return "\n".join(cleaned).strip()
