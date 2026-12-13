"""Local review API. No authentication. Do not put real patient files here."""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from medextract import __version__
from medextract.clinical import evaluate_rules, load_rules
from medextract.models import FIELDS, FieldName
from medextract.paths import output_dir, repo_root, review_dir, samples_dir
from medextract.pdftext import match_word_boxes, render_page_png, text_search_rects
from medextract.pipeline import load_extraction
from medextract.review import (
    apply_decision,
    load_for_review,
    read_audit,
    reset_review,
    reviewer_name,
)

_CASE_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,80}$")
_PAGE_ZOOM = 1.8


# Field values are short. The caps keep a pasted blob out of the normalizers
# and out of the review file.
_MAX_TEXT = 500


class DecisionBody(BaseModel):
    medication_id: str = Field(max_length=200)
    field: FieldName
    action: str = Field(pattern="^(edit|approve|reject)$")
    value: str | None = Field(default=None, max_length=_MAX_TEXT)
    page: int | None = None
    reviewer: str | None = Field(default=None, max_length=200)


def create_app(
    *,
    root: Path | None = None,
    outputs: Path | None = None,
    reviews: Path | None = None,
    samples: Path | None = None,
) -> FastAPI:
    app = FastAPI(title="MedExtract review", version=__version__)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://127.0.0.1:5173",
            "http://localhost:5173",
            "http://127.0.0.1:8000",
            "http://localhost:8000",
        ],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.outputs = outputs or output_dir()
    app.state.reviews = reviews or review_dir()
    app.state.samples = samples or samples_dir()

    @app.get("/api/health")
    def health() -> dict:
        return {"ok": True, "synthetic": True, "version": __version__}

    @app.get("/api/cases")
    def list_cases() -> dict:
        cases = []
        for case in _manifest(app.state.samples):
            case_id = case["case_id"]
            extracted = (app.state.outputs / case_id / "extraction.json").is_file()
            summary = {
                "case_id": case_id,
                "title": case.get("title") or case_id,
                "summary": case.get("summary") or "",
                "synthetic": True,
                "extracted": extracted,
                "medication_count": 0,
                "needs_review": 0,
                "rule_flags": 0,
                "mode": None,
                "estimated_cost_usd": None,
                "hypothetical": None,
            }
            if extracted:
                try:
                    extraction, _stale = load_for_review(
                        case_id, outputs=app.state.outputs, reviews=app.state.reviews
                    )
                except FileNotFoundError:
                    extraction = None
                if extraction is not None:
                    summary["medication_count"] = len(extraction.medications)
                    summary["needs_review"] = sum(
                        1 for item in extraction.medications if item.review_required
                    )
                    summary["rule_flags"] = evaluate_rules(extraction)["flag_count"]
                    summary["mode"] = extraction.mode
                    summary["estimated_cost_usd"] = extraction.usage.estimated_cost_usd
                    summary["hypothetical"] = extraction.usage.hypothetical
            cases.append(summary)
        return {"synthetic": True, "cases": cases}

    @app.get("/api/cases/{case_id}")
    def get_case(case_id: str) -> dict:
        _check_id(case_id)
        meta = _case_meta(app.state.samples, case_id)
        try:
            extraction, stale = load_for_review(
                case_id, outputs=app.state.outputs, reviews=app.state.reviews
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {
            "title": meta.get("title") or case_id,
            "summary": meta.get("summary") or "",
            "review_stale": stale,
            "audit": _audit_payload(case_id, app.state.reviews),
            "findings": evaluate_rules(extraction),
            "extraction": extraction.model_dump(mode="json"),
        }

    @app.get("/api/rules")
    def rules() -> dict:
        book = load_rules()
        return {
            "version": book["version"],
            "note": "Illustrative rules on synthetic records. Not clinical guidance.",
            "rules": [
                {
                    "id": rule["id"],
                    "type": rule["type"],
                    "title": rule["title"],
                    "severity": rule.get("severity", "medium"),
                    "text": " ".join(str(rule.get("text", "")).split()),
                }
                for rule in book["rules"]
            ],
        }

    @app.get("/api/cases/{case_id}/pages/{page_number}.png")
    def page_png(case_id: str, page_number: int) -> Response:
        _check_id(case_id)
        pdf = _pdf_for(app.state.samples, case_id)
        _check_page(case_id, page_number, app.state.outputs)
        try:
            blob = _cached_png(str(pdf), page_number, pdf.stat().st_mtime)
        except (IndexError, ValueError) as exc:
            raise HTTPException(status_code=404, detail="Page not found") from exc
        return Response(content=blob, media_type="image/png")

    @app.get("/api/cases/{case_id}/locate")
    def locate(case_id: str, page: int, q: str = Query("", max_length=_MAX_TEXT)) -> dict:
        _check_id(case_id)
        pdf = _pdf_for(app.state.samples, case_id)
        _check_page(case_id, page, app.state.outputs)
        kind = _page_kind(case_id, page, app.state.outputs)
        if kind == "ocr":
            rects = _cached_ocr_rects(case_id, page, q, app.state.outputs)
        else:
            try:
                rects = text_search_rects(pdf, page, q)
            except (IndexError, ValueError) as exc:
                raise HTTPException(status_code=404, detail="Page not found") from exc
        return {"page": page, "rects": rects}

    @app.post("/api/cases/{case_id}/decisions")
    def decide(
        case_id: str,
        body: DecisionBody,
        x_reviewer: str | None = Header(default=None),
    ) -> dict:
        _check_id(case_id)
        if body.field not in FIELDS:
            raise HTTPException(status_code=400, detail="Unknown field")
        reviewer = reviewer_name(body.reviewer or x_reviewer)
        try:
            extraction, event = apply_decision(
                case_id,
                medication_id=body.medication_id,
                field=body.field,
                action=body.action,
                value=body.value,
                page=body.page,
                reviewer=reviewer,
                outputs=app.state.outputs,
                reviews=app.state.reviews,
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        meta = _case_meta(app.state.samples, case_id)
        return {
            "title": meta.get("title") or case_id,
            "summary": meta.get("summary") or "",
            "review_stale": False,
            "audit": _audit_payload(case_id, app.state.reviews),
            "event": event.model_dump(mode="json"),
            "findings": evaluate_rules(extraction),
            "extraction": extraction.model_dump(mode="json"),
        }

    @app.post("/api/cases/{case_id}/reset")
    def reset(case_id: str, x_reviewer: str | None = Header(default=None)) -> dict:
        _check_id(case_id)
        try:
            extraction = reset_review(
                case_id,
                reviewer=reviewer_name(x_reviewer),
                outputs=app.state.outputs,
                reviews=app.state.reviews,
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        meta = _case_meta(app.state.samples, case_id)
        return {
            "title": meta.get("title") or case_id,
            "summary": meta.get("summary") or "",
            "review_stale": False,
            "audit": _audit_payload(case_id, app.state.reviews),
            "findings": evaluate_rules(extraction),
            "extraction": extraction.model_dump(mode="json"),
        }

    dist = (root or repo_root()) / "frontend" / "dist"
    if dist.is_dir():
        app.mount("/", StaticFiles(directory=dist, html=True), name="ui")
    return app


def _audit_payload(case_id: str, reviews: Path) -> list[dict]:
    events = read_audit(case_id, reviews=reviews)
    return [event.model_dump(mode="json") for event in events]


def _check_id(case_id: str) -> None:
    if not _CASE_ID.match(case_id):
        raise HTTPException(status_code=400, detail="Invalid case id")


def _cached_png(path: str, page_number: int, mtime: float) -> bytes:
    return _png_cache(path, page_number, mtime)


@lru_cache(maxsize=64)
def _png_cache(path: str, page_number: int, mtime: float) -> bytes:
    del mtime
    return render_page_png(Path(path), page_number, zoom=_PAGE_ZOOM)


def _cached_ocr_rects(case_id: str, page: int, query: str, outputs: Path) -> list[dict]:
    path = outputs / case_id / "ocr_boxes.json"
    if not path.is_file():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    words = (payload.get("pages") or {}).get(str(page)) or []
    return match_word_boxes(words, query)


def _manifest(samples: Path) -> list[dict]:
    path = samples / "manifest.json"
    if not path.is_file():
        return [
            {"case_id": pdf.stem, "file": pdf.name, "title": pdf.stem, "summary": ""}
            for pdf in sorted(samples.glob("*.pdf"))
        ]
    data = json.loads(path.read_text(encoding="utf-8"))
    return list(data["cases"] if isinstance(data, dict) else data)


def _case_meta(samples: Path, case_id: str) -> dict:
    for case in _manifest(samples):
        if case["case_id"] == case_id:
            return case
    return {"case_id": case_id, "title": case_id, "summary": ""}


def _pdf_for(samples: Path, case_id: str) -> Path:
    meta = _case_meta(samples, case_id)
    name = meta.get("file") or f"{case_id}.pdf"
    path = samples / name
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Sample PDF not found")
    return path


def _check_page(case_id: str, page_number: int, outputs: Path) -> None:
    if page_number < 1:
        raise HTTPException(status_code=404, detail="Page not found")
    path = outputs / case_id / "extraction.json"
    if not path.is_file():
        return
    extraction = load_extraction(case_id, outputs)
    if page_number > extraction.page_count:
        raise HTTPException(status_code=404, detail="Page not found")


def _page_kind(case_id: str, page_number: int, outputs: Path) -> str:
    path = outputs / case_id / "extraction.json"
    if not path.is_file():
        return "text"
    extraction = load_extraction(case_id, outputs)
    for page in extraction.pages:
        if page.page == page_number:
            return page.kind
    return "text"


app = create_app()
