"""Per-page text for born-digital PDFs, and Tesseract for image-only pages."""

from __future__ import annotations

import io
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

import pymupdf
from PIL import Image

# A page with almost no letters is treated as an image even if a stray
# watermark character survived embedding.
_MIN_TEXT_CHARS = 20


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
        for index, kind, text in preliminary:
            words: tuple[dict, ...] = ()
            if kind == "ocr":
                text, words = ocr_page_content(document[index - 1])
                text = _clean(text)
            pages.append(PageText(number=index, kind=kind, text=text, words=words))
        return pages
    finally:
        document.close()


def ocr_page_content(page: pymupdf.Page) -> tuple[str, tuple[dict, ...]]:
    """One render, then text plus word boxes. The API must not call Tesseract."""

    import pytesseract

    zoom = 200 / 72
    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    image = Image.open(io.BytesIO(pixmap.tobytes("png"))).convert("L")
    text = pytesseract.image_to_string(image, lang="eng", config="--psm 6", timeout=30)
    data = pytesseract.image_to_data(
        image,
        lang="eng",
        config="--psm 6",
        timeout=30,
        output_type=pytesseract.Output.DICT,
    )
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
