"""Per-page text for born-digital PDFs, and OCR for image-only pages.

An image-only page goes to Tesseract. A photo or scan saved as an image file
is opened the same way as a one-page PDF.
"""

from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import pymupdf
from PIL import Image

from medextract.paths import is_sealed_file, read_bytes

# A page with almost no letters is treated as an image even if a stray
# watermark character survived embedding.
_MIN_TEXT_CHARS = 20
_OCR_DPI = 200
_OCR_TIMEOUT = 30
_OCR_WORKERS_ENV = "MEDEXTRACT_OCR_WORKERS"
_MAX_OCR_WORKERS = 4


# Longest side, in pixels, of a page rendered for reading or for the screen.
# A phone photo opened as a page would otherwise render several times larger.
_MAX_RENDER_SIDE = 2400

IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".tif", ".tiff")
DOCUMENT_SUFFIXES = (".pdf", *IMAGE_SUFFIXES)


@dataclass(frozen=True)
class PageText:
    number: int
    kind: str  # "text" or "ocr"
    text: str
    # Fractional word boxes for scanned pages, filled once during extraction.
    words: tuple[dict, ...] = ()
    # What the reader noticed about the page, for the reviewer.
    notes: tuple[str, ...] = ()
    segments: tuple[dict, ...] = ()


def tesseract_available() -> bool:
    return shutil.which("tesseract") is not None


def open_document(path: Path):
    """Open a PDF or image. One stored encrypted is decrypted in memory only."""

    if is_sealed_file(path):
        return pymupdf.open(stream=read_bytes(path), filetype=path.suffix.lstrip(".").lower())
    return pymupdf.open(path)


def read_pdf(path: Path) -> list[PageText]:
    document = open_document(path)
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
                "This file has an image-only page and tesseract is not installed. "
                "Install the tesseract-ocr package and rerun."
            )
        scanned = [index for index, kind, _text in preliminary if kind == "ocr"]
        recognized = dict(zip(scanned, _ocr_pages(document, scanned), strict=True))
        for index, kind, text in preliminary:
            words: tuple[dict, ...] = ()
            notes: tuple[str, ...] = ()
            if kind == "ocr":
                kind, text, words, notes = recognized[index]
                text = _clean(text)
            pages.append(PageText(number=index, kind=kind, text=text, words=words, notes=notes))
        return pages
    finally:
        document.close()
        release_memory()


def release_memory() -> None:
    """Give back what reading a file left behind.

    MuPDF keeps up to 256 MB of rendered pages for reuse, and the C library
    holds on to freed memory. Neither helps once a file is done, and on a
    small server reading thousands of scans they add up to several hundred
    megabytes.
    """

    try:
        pymupdf.TOOLS.store_shrink(100)
    except Exception:  # noqa: BLE001 - tidying up must never fail a read
        pass
    trim_memory()


def trim_memory() -> None:
    """Hand freed memory back to the operating system, where the C library can."""

    try:
        import ctypes

        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        # Not glibc (macOS, Windows, Alpine). Nothing to trim.
        pass


def ocr_workers() -> int:
    """How many pages Tesseract reads at once. ``MEDEXTRACT_OCR_WORKERS`` overrides."""

    configured = os.environ.get(_OCR_WORKERS_ENV, "")
    if configured.isdigit() and int(configured) > 0:
        return int(configured)
    return max(1, min(_MAX_OCR_WORKERS, os.cpu_count() or 1))


def _ocr_pages(
    document: pymupdf.Document, numbers: list[int]
) -> Iterator[tuple[str, str, tuple[dict, ...], tuple[str, ...]]]:
    """Read the given 1-based image pages, in the order given.

    Yields each page's kind, text, word boxes and reader notes. Tesseract runs
    as its own process, so threads are enough to keep every core busy. Pages
    are rendered here, one batch at a time, because PyMuPDF is not thread-safe
    and a long scan should not sit in memory all at once.
    """

    if not numbers:
        return
    workers = min(ocr_workers(), len(numbers))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for start in range(0, len(numbers), workers):
            images = [
                _page_image(document[number - 1], dpi=_OCR_DPI)
                for number in numbers[start : start + workers]
            ]
            for turn, text, words, _confidence in pool.map(ocr_upright, images):
                yield "ocr", text, words, ((_TURN_NOTE,) if turn else ())


def _capped_zoom(page: pymupdf.Page, zoom: float) -> float:
    longest = max(float(page.rect.width), float(page.rect.height)) or 1.0
    return min(zoom, _MAX_RENDER_SIDE / longest)


def _page_image(page: pymupdf.Page, *, dpi: int) -> Image.Image:
    zoom = _capped_zoom(page, dpi / 72)
    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    return Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)


# A page Tesseract is this unsure of may simply be sideways or upside down.
_TURN_BELOW = 60.0
# A turned page is kept only when it reads this much surer than the page as scanned.
_TURN_GAIN = 15.0
_TURN_NOTE = "this page was scanned at an angle and was turned before it was read"
_SKEW_SIDE = 500


def skew_angle(image: Image.Image) -> int:
    """Degrees to turn the page, counter-clockwise, so its lines run level.

    Between 0 and 179: it cannot tell a page from the same page upside down.
    Lines of print make the row-by-row amount of ink jump up and down. The
    angle where it jumps most is the one where the lines are level.
    """

    from PIL import ImageFilter

    small = image.convert("L")
    small.thumbnail((_SKEW_SIDE, _SKEW_SIDE))
    edges = small.filter(ImageFilter.FIND_EDGES).point(lambda value: 255 if value > 40 else 0)
    # The filter marks the picture's own border. It is not ink.
    edges = edges.crop((1, 1, edges.width - 1, edges.height - 1))

    def jumpiness(angle: int) -> float:
        turned = edges.rotate(angle, expand=True)
        rows = turned.resize((1, turned.height), Image.Resampling.BOX).tobytes()
        return sum((after - before) ** 2 for before, after in zip(rows, rows[1:], strict=False))

    best = max(range(0, 180, 3), key=jumpiness)
    return max((best - 2, best - 1, best, best + 1, best + 2), key=jumpiness) % 180


def _turned(image: Image.Image, angle: int) -> Image.Image:
    return image.rotate(angle, expand=True, fillcolor="white")


def _boxes_back(
    words: tuple[dict, ...], angle: int, size: tuple[int, int], turned: tuple[int, int]
) -> tuple[dict, ...]:
    """Word boxes found on a turned page, placed on the page as it was scanned."""

    import math

    cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    (width, height), (turned_width, turned_height) = size, turned
    placed = []
    for word in words:
        left, top = word["x"] * turned_width, word["y"] * turned_height
        right, bottom = left + word["w"] * turned_width, top + word["h"] * turned_height
        xs, ys = [], []
        for x, y in ((left, top), (right, top), (left, bottom), (right, bottom)):
            dx, dy = x - turned_width / 2, y - turned_height / 2
            xs.append(dx * cos - dy * sin + width / 2)
            ys.append(dx * sin + dy * cos + height / 2)
        x0, y0 = max(min(xs), 0.0), max(min(ys), 0.0)
        x1, y1 = min(max(xs), width), min(max(ys), height)
        placed.append(
            {
                **word,
                "x": x0 / width,
                "y": y0 / height,
                "w": max((x1 - x0) / width, 0.004),
                "h": max((y1 - y0) / height, 0.004),
            }
        )
    return tuple(placed)


def ocr_upright(image: Image.Image) -> tuple[int, str, tuple[dict, ...], float | None]:
    """Read a page, turning it first when it was scanned at an angle.

    Returns the angle it was turned by (0 for a page read as scanned), then
    what ``ocr_image`` returns, with the word boxes on the page as scanned.
    A page Tesseract reads surely is never turned, so an ordinary scan costs
    nothing extra. An unsure page is tried level and level upside down, and
    a turn is kept only when it reads much surer.
    """

    text, words, confidence = ocr_image(image)
    if confidence is not None and confidence >= _TURN_BELOW:
        return 0, text, words, confidence
    level = skew_angle(image)
    best = (0, text, words, confidence)
    for angle in (level, level + 180):
        if angle == 0:
            continue
        turned = _turned(image, angle)
        again = ocr_image(turned)
        if len(again[1]) < 5 or again[2] is None:
            continue
        if again[2] >= (best[3] or 0.0) + (_TURN_GAIN if best[0] == 0 else 0.0):
            boxes = _boxes_back(again[1], angle, image.size, turned.size)
            best = (angle, again[0], boxes, again[2])
    return best


def ocr_image(image: Image.Image) -> tuple[str, tuple[dict, ...], float | None]:
    """Text, word boxes and mean word confidence. The API must not call Tesseract."""

    image = image.convert("L")
    text, data = _tesseract_text_and_boxes(image)
    width, height = image.size
    grouped: dict[tuple, list[dict]] = {}
    confidences: list[float] = []
    for index, word in enumerate(data["text"]):
        if not str(word).strip():
            continue
        try:
            confidence = float(data["conf"][index])
        except (TypeError, ValueError):
            confidence = -1
        if confidence < 0:
            continue
        confidences.append(confidence)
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
    mean = sum(confidences) / len(confidences) if confidences else None
    return text, tuple(words), mean


_LIMIT_LOCK = threading.Lock()
_limit_users = 0
_limit_is_ours = False


@contextmanager
def _one_thread_per_page() -> Iterator[None]:
    """Hold Tesseract to one OpenMP thread, only while Tesseract is running.

    Tesseract's own threads make a page slower, not faster, and they fight
    each other when several pages run at once. The limit reaches Tesseract
    through the environment, which every other library in this process also
    reads, so it is taken away again once the last page is done.
    """

    global _limit_users, _limit_is_ours
    with _LIMIT_LOCK:
        if _limit_users == 0 and not os.environ.get("OMP_THREAD_LIMIT"):
            os.environ["OMP_THREAD_LIMIT"] = "1"
            _limit_is_ours = True
        _limit_users += 1
    try:
        yield
    finally:
        with _LIMIT_LOCK:
            _limit_users -= 1
            if _limit_users == 0 and _limit_is_ours:
                os.environ.pop("OMP_THREAD_LIMIT", None)
                _limit_is_ours = False


def _tesseract_text_and_boxes(image: Image.Image) -> tuple[str, dict]:
    """Run Tesseract once and read both the page text and the word table.

    Asking for the text and the boxes separately recognizes the page twice.
    """

    from pytesseract import pytesseract as engine

    # The page goes to Tesseract on a pipe and its answer comes back on a
    # pipe. No copy of the page or of its text is written to disk, not even
    # to a temporary folder.
    prepared, extension = engine.prepare(image)
    encoded = io.BytesIO()
    prepared.save(encoded, format=prepared.format or extension)
    with _one_thread_per_page():
        output = _run_tesseract(encoded.getvalue())
    text, table = _split_tesseract_output(output.decode("utf-8"))
    return text, engine.file_to_dict(table, "\t", -1)


def _run_tesseract(image: bytes) -> bytes:
    from pytesseract import pytesseract as engine

    command = [
        engine.tesseract_cmd, "stdin", "stdout", "-l", "eng",
        "--psm", "6", "-c", "tessedit_create_tsv=1", "txt", "tsv",
    ]  # fmt: skip
    try:
        done = subprocess.run(
            command, input=image, capture_output=True, timeout=_OCR_TIMEOUT, check=False
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Tesseract took too long on a page.") from exc
    except OSError as exc:
        raise engine.TesseractNotFoundError() from exc
    if done.returncode != 0:
        raise engine.TesseractError(done.returncode, engine.get_errors(done.stderr))
    return done.stdout


_TSV_HEADER = "level\tpage_num\tblock_num\t"


def _split_tesseract_output(output: str) -> tuple[str, str]:
    """Separate the page text from the word table, which arrive on one pipe.

    Every row of the table has twelve tab-separated columns and starts with
    the header row. Page text never looks like that.
    """

    match = re.search(r"(?:^|(?<=[\n\x0c]))" + re.escape(_TSV_HEADER), output)
    if match is None:
        raise RuntimeError("Tesseract returned no word table.")
    before, rest = output[: match.start()], output[match.start() :]
    rows = rest.split("\n")
    end = 0
    while end < len(rows) and rows[end].count("\t") == 11:
        end += 1
    table = "\n".join(rows[:end]) + "\n"
    text = before + "\n".join(rows[end:])
    return text, table


def render_page_png(path: Path, page_number: int, *, zoom: float = 1.8) -> bytes:
    document = open_document(path)
    try:
        page = document[page_number - 1]
        zoom = _capped_zoom(page, zoom)
        pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        return pixmap.tobytes("png")
    finally:
        document.close()


def text_search_rects(path: Path, page_number: int, needle: str) -> list[dict]:
    """Normalized highlight boxes for a digital text page. Empty if not found."""

    if not needle.strip():
        return []
    document = open_document(path)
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
