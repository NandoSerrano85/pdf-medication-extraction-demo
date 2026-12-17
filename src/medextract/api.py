"""Local review API with sign-in, roles, and an access log.

Every route except health and sign-in needs a session. The demo accounts and
their limits are described in ``medextract.auth``. Do not put real patient
files here.
"""

from __future__ import annotations

import json
import os
import re
from functools import lru_cache
from pathlib import Path

from fastapi import Cookie, Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from medextract import __version__
from medextract.auth import (
    COOKIE,
    SESSION_SECONDS,
    User,
    UserStore,
    issue_session,
    log_access,
    read_access_log,
    read_session,
    session_secret,
)
from medextract.clinical import evaluate_rules, load_rules
from medextract.facts import case_facts
from medextract.handoff import RECIPIENTS, build_handoff, handoff_csv
from medextract.models import FIELDS, FieldName
from medextract.normalize import normalize_field
from medextract.paths import inbox_dir, output_dir, repo_root, review_dir, samples_dir
from medextract.pdftext import match_word_boxes, render_page_png, text_search_rects
from medextract.pipeline import case_id_for, load_extraction
from medextract.review import (
    apply_decision,
    extraction_path,
    load_for_review,
    read_audit,
    read_route,
    reset_review,
    route_case,
)

_CASE_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,80}$")
_PAGE_ZOOM = 1.8


# Field values are short. The caps keep a pasted blob out of the normalizers
# and out of the review file.
_MAX_TEXT = 500


class DecisionBody(BaseModel):
    medication_id: str = Field(max_length=200)
    field: FieldName
    action: str = Field(pattern="^(edit|approve|reject|undo)$")
    value: str | None = Field(default=None, max_length=_MAX_TEXT)
    page: int | None = None


class NormalizeBody(BaseModel):
    field: FieldName
    value: str = Field(default="", max_length=_MAX_TEXT)


class LocateBody(BaseModel):
    page: int
    text: str = Field(default="", max_length=_MAX_TEXT)


class RouteBody(BaseModel):
    status: str = Field(pattern="^(clinical_review|ready)$")
    note: str = Field(default="", max_length=_MAX_TEXT)


class LoginBody(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=200)


def create_app(
    *,
    root: Path | None = None,
    outputs: Path | None = None,
    reviews: Path | None = None,
    samples: Path | None = None,
    inbox: Path | None = None,
    users: Path | None = None,
    secret: bytes | None = None,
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
        allow_credentials=True,
    )
    app.state.outputs = outputs or output_dir()
    app.state.reviews = reviews or review_dir()
    app.state.samples = samples or samples_dir()
    app.state.inbox = inbox or inbox_dir()
    store = UserStore(users)
    signing_key = secret or session_secret()
    secure_cookie = os.environ.get("MEDEXTRACT_COOKIE_SECURE", "") == "1"

    def current_user(
        session: str | None = Cookie(default=None, alias=COOKIE),
    ) -> User:
        username = read_session(session, signing_key)
        user = store.get(username) if username else None
        if user is None:
            raise HTTPException(status_code=401, detail="Sign in to continue")
        return user

    def require(permission: str):
        def check(user: User = Depends(current_user)) -> User:  # noqa: B008
            if not user.can(permission):
                log_access(
                    app.state.reviews,
                    action="denied",
                    username=user.username,
                    role=user.role,
                    detail=permission,
                )
                raise HTTPException(
                    status_code=403, detail=f"Your role ({user.role}) cannot do this"
                )
            return user

        return check

    can_view = Depends(require("view"))
    can_review = Depends(require("review"))
    can_route = Depends(require("route"))
    can_read_log = Depends(require("access_log"))

    @app.post("/api/login")
    def login(body: LoginBody, response: Response) -> dict:
        username = body.username.strip().lower()
        if store.locked(username):
            log_access(app.state.reviews, action="login_locked", username=username)
            raise HTTPException(
                status_code=429, detail="Too many failed sign-ins. Try again in a few minutes."
            )
        user = store.authenticate(username, body.password)
        if user is None:
            log_access(app.state.reviews, action="login_failed", username=username)
            raise HTTPException(status_code=401, detail="Wrong username or password")
        response.set_cookie(
            COOKIE,
            issue_session(user, signing_key),
            max_age=SESSION_SECONDS,
            httponly=True,
            samesite="strict",
            secure=secure_cookie,
            path="/",
        )
        log_access(app.state.reviews, action="login", username=user.username, role=user.role)
        return {"user": user.public()}

    @app.post("/api/logout")
    def logout(response: Response, user: User = Depends(current_user)) -> dict:  # noqa: B008
        response.delete_cookie(COOKIE, path="/")
        log_access(app.state.reviews, action="logout", username=user.username, role=user.role)
        return {"ok": True}

    @app.get("/api/me")
    def me(user: User = Depends(current_user)) -> dict:  # noqa: B008
        return {"user": user.public()}

    @app.get("/api/access-log")
    def access_log(user: User = can_read_log) -> dict:
        del user
        return {"entries": read_access_log(app.state.reviews)}

    @app.get("/api/health")
    def health() -> dict:
        return {"ok": True, "synthetic": True, "version": __version__}

    @app.get("/api/cases")
    def list_cases(user: User = can_view) -> dict:
        del user
        cases = []
        for case in _catalog(app.state.samples, app.state.inbox, app.state.outputs):
            case_id = case["case_id"]
            extracted = (app.state.outputs / case_id / "extraction.json").is_file()
            summary = {
                "case_id": case_id,
                "title": case.get("title") or case_id,
                "summary": case.get("summary") or "",
                "set": case.get("set") or "core",
                "synthetic": True,
                "extracted": extracted,
                "medication_count": 0,
                "needs_review": 0,
                "unconfirmed": 0,
                "rule_flags": 0,
                "route": read_route(case_id, reviews=app.state.reviews)["status"],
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
                    # Values no person has confirmed, changed or marked wrong.
                    # A packet is finished when this reaches zero.
                    summary["unconfirmed"] = sum(
                        1
                        for item in extraction.medications
                        for name in FIELDS
                        if item.field(name).human_status == "pending"
                    )
                    summary["rule_flags"] = evaluate_rules(extraction)["flag_count"]
                    summary["mode"] = extraction.mode
                    summary["estimated_cost_usd"] = extraction.usage.estimated_cost_usd
                    summary["hypothetical"] = extraction.usage.hypothetical
            cases.append(summary)
        return {"synthetic": True, "cases": cases}

    @app.get("/api/cases/{case_id}")
    def get_case(case_id: str, user: User = can_view) -> dict:
        _check_id(case_id)
        meta = _case_meta(app.state.samples, app.state.inbox, case_id)
        try:
            extraction, stale = load_for_review(
                case_id, outputs=app.state.outputs, reviews=app.state.reviews
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        log_access(
            app.state.reviews,
            action="view_case",
            username=user.username,
            role=user.role,
            case_id=case_id,
        )
        return {
            "title": meta.get("title") or case_id,
            "summary": meta.get("summary") or "",
            "review_stale": stale,
            "audit": _audit_payload(case_id, app.state.reviews),
            "findings": evaluate_rules(extraction),
            "facts": case_facts(extraction),
            "handoff": build_handoff(extraction),
            "route": read_route(case_id, reviews=app.state.reviews),
            "extraction": extraction.model_dump(mode="json"),
        }

    @app.get("/api/rules")
    def rules(user: User = can_view) -> dict:
        del user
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
    def page_png(case_id: str, page_number: int, user: User = can_view) -> Response:
        _check_id(case_id)
        pdf = _pdf_for(app.state.samples, app.state.inbox, case_id)
        _check_page(case_id, page_number, app.state.outputs)
        try:
            blob = _cached_png(str(pdf), page_number, pdf.stat().st_mtime)
        except (IndexError, ValueError) as exc:
            raise HTTPException(status_code=404, detail="Page not found") from exc
        log_access(
            app.state.reviews,
            action="view_page",
            username=user.username,
            role=user.role,
            case_id=case_id,
            page=page_number,
        )
        # no-store keeps page images out of the browser's disk cache, and it
        # means every look at a page reaches the access log.
        return Response(
            content=blob,
            media_type="image/png",
            headers={"Cache-Control": "private, no-store"},
        )

    @app.post("/api/cases/{case_id}/locate")
    def locate(case_id: str, body: LocateBody, user: User = can_view) -> dict:
        # Where a piece of source text sits on a page. A POST, so the text
        # copied from the document travels in the body and never lands in a
        # URL or a server log. It reads only; nothing is stored.
        del user
        _check_id(case_id)
        page, text = body.page, body.text
        pdf = _pdf_for(app.state.samples, app.state.inbox, case_id)
        _check_page(case_id, page, app.state.outputs)
        kind = _page_kind(case_id, page, app.state.outputs)
        if kind == "ocr":
            rects = _cached_ocr_rects(case_id, page, text, app.state.outputs)
        else:
            try:
                rects = text_search_rects(pdf, page, text)
            except (IndexError, ValueError) as exc:
                raise HTTPException(status_code=404, detail="Page not found") from exc
        return {"page": page, "rects": rects}

    @app.post("/api/cases/{case_id}/decisions")
    def decide(
        case_id: str,
        body: DecisionBody,
        user: User = can_review,
    ) -> dict:
        _check_id(case_id)
        if body.field not in FIELDS:
            raise HTTPException(status_code=400, detail="Unknown field")
        try:
            extraction, event = apply_decision(
                case_id,
                medication_id=body.medication_id,
                field=body.field,
                action=body.action,
                value=body.value,
                page=body.page,
                reviewer=user.username,
                outputs=app.state.outputs,
                reviews=app.state.reviews,
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        meta = _case_meta(app.state.samples, app.state.inbox, case_id)
        return {
            "title": meta.get("title") or case_id,
            "summary": meta.get("summary") or "",
            "review_stale": False,
            "audit": _audit_payload(case_id, app.state.reviews),
            "event": event.model_dump(mode="json"),
            "findings": evaluate_rules(extraction),
            "facts": case_facts(extraction),
            "handoff": build_handoff(extraction),
            "route": read_route(case_id, reviews=app.state.reviews),
            "extraction": extraction.model_dump(mode="json"),
        }

    @app.post("/api/cases/{case_id}/reset")
    def reset(case_id: str, user: User = can_review) -> dict:
        _check_id(case_id)
        try:
            extraction = reset_review(
                case_id,
                reviewer=user.username,
                outputs=app.state.outputs,
                reviews=app.state.reviews,
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        meta = _case_meta(app.state.samples, app.state.inbox, case_id)
        return {
            "title": meta.get("title") or case_id,
            "summary": meta.get("summary") or "",
            "review_stale": False,
            "audit": _audit_payload(case_id, app.state.reviews),
            "findings": evaluate_rules(extraction),
            "facts": case_facts(extraction),
            "handoff": build_handoff(extraction),
            "route": read_route(case_id, reviews=app.state.reviews),
            "extraction": extraction.model_dump(mode="json"),
        }

    @app.post("/api/cases/{case_id}/route")
    def route(case_id: str, body: RouteBody, user: User = can_route) -> dict:
        _check_id(case_id)
        try:
            extraction, stale = load_for_review(
                case_id, outputs=app.state.outputs, reviews=app.state.reviews
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        waiting = sum(1 for item in extraction.medications if item.review_required)
        if body.status == "ready" and waiting:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"{waiting} medication(s) still have values waiting for clinical "
                    "review. Send the case to clinical review first."
                ),
            )
        route_case(
            case_id,
            status=body.status,
            note=body.note,
            reviewer=user.username,
            outputs=app.state.outputs,
            reviews=app.state.reviews,
        )
        meta = _case_meta(app.state.samples, app.state.inbox, case_id)
        return {
            "title": meta.get("title") or case_id,
            "summary": meta.get("summary") or "",
            "review_stale": stale,
            "audit": _audit_payload(case_id, app.state.reviews),
            "findings": evaluate_rules(extraction),
            "facts": case_facts(extraction),
            "handoff": build_handoff(extraction),
            "route": read_route(case_id, reviews=app.state.reviews),
            "extraction": extraction.model_dump(mode="json"),
        }

    @app.get("/api/cases/{case_id}/handoff/{recipient}.csv")
    def handoff_download(case_id: str, recipient: str, user: User = can_view) -> Response:
        _check_id(case_id)
        if recipient not in RECIPIENTS:
            raise HTTPException(status_code=404, detail="Unknown recipient")
        try:
            extraction, _stale = load_for_review(
                case_id, outputs=app.state.outputs, reviews=app.state.reviews
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        # A download leaves the screen, so it is logged like a page view.
        log_access(
            app.state.reviews,
            action="export",
            username=user.username,
            role=user.role,
            case_id=case_id,
            detail=recipient,
        )
        return Response(
            content=handoff_csv(extraction, recipient),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{case_id}-{recipient}.csv"',
                "Cache-Control": "private, no-store",
            },
        )

    @app.post("/api/cases/{case_id}/handoff/{recipient}/copied")
    def handoff_copied(case_id: str, recipient: str, user: User = can_view) -> dict:
        # "Copy as text" leaves the screen just like a download does, so it
        # reaches the access log too. The browser calls this first and only
        # puts the text on the clipboard once this has answered.
        _check_id(case_id)
        if recipient not in RECIPIENTS:
            raise HTTPException(status_code=404, detail="Unknown recipient")
        if not extraction_path(case_id, app.state.outputs).is_file():
            raise HTTPException(status_code=404, detail="Unknown case")
        log_access(
            app.state.reviews,
            action="copy",
            username=user.username,
            role=user.role,
            case_id=case_id,
            detail=recipient,
        )
        return {"ok": True}

    @app.post("/api/normalize")
    def normalize_preview(body: NormalizeBody, user: User = can_review) -> dict:
        # What a typed value would be saved as, so the reviewer sees it before
        # saving. The same function the save itself uses. A POST, so the typed
        # text travels in the body and never lands in a URL or a server log.
        del user
        return {"normalized": normalize_field(body.field, body.value)}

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


def _inbox_cases(inbox: Path, taken: set[str]) -> list[dict]:
    """PDFs dropped into the inbox, as cases. A sample case id always wins."""

    if not inbox.is_dir():
        return []
    cases = []
    for pdf in sorted(inbox.iterdir()):
        if pdf.suffix.lower() != ".pdf":
            continue
        try:
            case_id = case_id_for(pdf)
        except ValueError:
            continue
        if case_id in taken:
            continue
        taken.add(case_id)
        cases.append(
            {
                "case_id": case_id,
                "file": pdf.name,
                "title": pdf.stem,
                "summary": "Dropped into the inbox folder.",
                "set": "inbox",
            }
        )
    return cases


def _catalog(samples: Path, inbox: Path, outputs: Path) -> list[dict]:
    """Sample cases, then inbox PDFs that have been extracted."""

    cases = _manifest(samples)
    taken = {case["case_id"] for case in cases}
    extracted = [
        case
        for case in _inbox_cases(inbox, taken)
        if (outputs / case["case_id"] / "extraction.json").is_file()
    ]
    return [*cases, *extracted]


def _case_meta(samples: Path, inbox: Path, case_id: str) -> dict:
    cases = _manifest(samples)
    for case in [*cases, *_inbox_cases(inbox, {case["case_id"] for case in cases})]:
        if case["case_id"] == case_id:
            return case
    return {"case_id": case_id, "title": case_id, "summary": ""}


def _pdf_for(samples: Path, inbox: Path, case_id: str) -> Path:
    meta = _case_meta(samples, inbox, case_id)
    name = meta.get("file") or f"{case_id}.pdf"
    folder = inbox if meta.get("set") == "inbox" else samples
    path = folder / name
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
