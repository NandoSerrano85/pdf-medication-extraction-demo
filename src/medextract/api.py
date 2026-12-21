"""Local review API with sign-in, roles, and an access log.

Every route except health and sign-in needs a session. The demo accounts and
their limits are described in ``medextract.auth``. Do not put real patient
files here.
"""

from __future__ import annotations

import asyncio
import gzip
import json
import os
import re
import threading
import time
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import unquote

from fastapi import Cookie, Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from medextract import __version__, assistant, backupstatus, library, listline, scan, uploads
from medextract.assignments import AssignmentError, Assignments, matches, patient_rows
from medextract.auth import (
    ASSIGNED_ROLES,
    COOKIE,
    PERMISSIONS,
    RECOVERY_CODES,
    REFRESH_SECONDS,
    SESSION_SECONDS,
    AccountError,
    Session,
    SessionEnds,
    UsedCodes,
    User,
    UserStore,
    idle_seconds,
    issue_session,
    log_access,
    open_session,
    read_access_log,
    recovery_shape,
    session_secret,
    sign_in_locked,
    totp_required,
    totp_step,
    totp_uri,
)
from medextract.clinical import evaluate_rules, load_rules
from medextract.facts import case_facts
from medextract.handoff import RECIPIENTS, build_handoff, handoff_csv
from medextract.history import build_history, drug_checks, with_settled_checks
from medextract.models import FIELDS, Extraction, FieldName, PriorAuth
from medextract.nameguard import name_guard
from medextract.normalize import normalize_field
from medextract.opioids import opioid_checks, opioid_view, with_settled_opioids
from medextract.orderdetails import order_details
from medextract.orders import (
    build_order,
    clean_values,
    order_warnings,
    orders_view,
    written_ids,
)
from medextract.outbound import DESTINATIONS, SendRefused, outbound_view, retry_target, send_case
from medextract.packet import check_packet, packet_checks, with_settled_packet
from medextract.paths import (
    inbox_dir,
    output_dir,
    read_text,
    repo_root,
    review_dir,
    samples_dir,
    write_bytes_atomic,
)
from medextract.patientindex import PatientIndex, PatientIndexError
from medextract.patientname import contradicts, name_key, patient_view, patients_on_file
from medextract.pdftext import (
    match_word_boxes,
    render_page_png,
    text_search_rects,
    trim_memory,
)
from medextract.people import people
from medextract.physician import (
    open_warnings,
    prescription_key,
    prescription_row,
    prescriptions,
    sign_off_state,
)
from medextract.pipeline import (
    INPUT_SUFFIXES,
    case_id_for,
    load_extraction,
)
from medextract.priorauth import (
    clean_request,
    file_stem,
    hold_reasons,
    log_line,
    prior_auth_view,
    request_pdf,
)
from medextract.record import build_record, record_csv, record_pdf
from medextract.review import (
    add_order,
    apply_decision,
    cancel_order,
    change_log,
    decide_patient,
    load_for_review,
    read_audit,
    read_route,
    record_event,
    reset_review,
    route_case,
    set_prior_auth,
    settle_history_check,
    settled_from,
)
from medextract.signing import Signer
from medextract.store import store_for

# Uploads larger than this have their memory handed back once stored.
_TRIM_AFTER = 1024 * 1024


def _uploads_at_once() -> int:
    """How many uploads are taken in at the same time (``MEDEXTRACT_UPLOADS_AT_ONCE``)."""

    configured = os.environ.get("MEDEXTRACT_UPLOADS_AT_ONCE", "")
    return int(configured) if configured.isdigit() and int(configured) > 0 else 2


# Answers smaller than this are sent as they are.
_GZIP_FROM = 4096
_CASE_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,80}$")
_PAGE_ZOOM = 1.8
# How many of the newest change log entries go to the screen with a case. The
# review record always holds them all.
_LOG_ON_SCREEN = 200
# Patients on the assignment screen at once, and how many of one change are
# written to the access log one by one before a single line covers the rest.
_ASSIGN_ROWS = 50
_ASSIGN_LOGGED = 25


# Field values are short. The caps keep a pasted blob out of the normalizers
# and out of the review file.
_MAX_TEXT = 500
MAX_UPLOAD_BYTES = 50 * 1024 * 1024
_TOO_LARGE = "The file is larger than 50 MB."


class DecisionBody(BaseModel):
    medication_id: str = Field(max_length=200)
    field: FieldName
    action: str = Field(pattern="^(edit|approve|reject|undo)$")
    value: str | None = Field(default=None, max_length=_MAX_TEXT)
    page: int | None = None


class PatientNameBody(BaseModel):
    action: str = Field(pattern="^(set|undo)$")
    name: str | None = Field(default=None, max_length=200)
    # Other packets read with the same name, to give the same name.
    also: list[str] = Field(default_factory=list, max_length=50)


class NormalizeBody(BaseModel):
    field: FieldName
    value: str = Field(default="", max_length=_MAX_TEXT)


class LocateBody(BaseModel):
    page: int
    q: str = Field(default="", max_length=_MAX_TEXT)


class AskBody(BaseModel):
    question: str = Field(min_length=2, max_length=assistant.MAX_QUESTION)
    # "packet": this packet's own pages. "published": the library of
    # published sources, never the packet.
    scope: Literal["packet", "published"] = "packet"


class RouteBody(BaseModel):
    status: str = Field(pattern="^(clinical_review|ready)$")
    note: str = Field(default="", max_length=_MAX_TEXT)


class HistoryCheckBody(BaseModel):
    key: str = Field(pattern="^[0-9a-f]{16}$")
    action: str = Field(pattern="^(confirm|reopen)$")


class NewAccountBody(BaseModel):
    username: str = Field(min_length=1, max_length=40)
    name: str = Field(default="", max_length=80)
    role: str = Field(min_length=1, max_length=20)


class AccountActionBody(BaseModel):
    action: str = Field(
        pattern="^(reset_password|reset_code|disable|enable|all_patients|assigned_only"
        "|set_role|remove)$"
    )
    # For set_role: the role the account is to have.
    role: str | None = Field(default=None, max_length=20)


class FindPatientsBody(BaseModel):
    q: str = Field(default="", max_length=120)
    unassigned: bool = False


class PatientRecordBody(BaseModel):
    # merge: make another record part of this packet's record.
    # split: give this packet a record of its own.
    # place: put a packet that has no record into one.
    # apart: note that another record is a different person.
    action: str = Field(pattern="^(merge|split|place|apart|undo)$")
    other: str | None = Field(default=None, pattern="^pt-[0-9a-f]{12}$")
    change: str | None = Field(default=None, pattern="^pa-[0-9a-f]{12}$")


class FindRecordsBody(BaseModel):
    q: str = Field(default="", max_length=120)


class AssignBody(BaseModel):
    username: str = Field(min_length=1, max_length=40)
    action: str = Field(pattern="^(assign|unassign)$")
    # Rows from POST /api/assignments/find ("patient:<key>" or "packet:<id>").
    ids: list[str] = Field(default_factory=list, max_length=200)
    # Or every row a search finds: the same q and unassigned as the list.
    everyone_found: bool = False
    q: str = Field(default="", max_length=120)
    unassigned: bool = False


class RecoveryCodesBody(BaseModel):
    current: str = Field(min_length=1, max_length=200)


class OwnPasswordBody(BaseModel):
    current: str = Field(min_length=1, max_length=200)
    new: str = Field(min_length=1, max_length=200)


class WarningBody(BaseModel):
    key: str = Field(pattern="^[0-9a-f]{16}$")
    action: str = Field(pattern="^(clear|restore)$")
    reason: str = Field(default="", max_length=_MAX_TEXT)


class SignOffBody(BaseModel):
    action: str = Field(pattern="^(sign|withdraw)$")
    note: str = Field(default="", max_length=_MAX_TEXT)


class PrescriptionBody(BaseModel):
    medication_id: str = Field(max_length=200)
    action: str = Field(pattern="^(confirm|dispute|reopen)$")
    note: str = Field(default="", max_length=_MAX_TEXT)


# What an admin cannot do to the account they are signed in with, so they
# cannot lock themselves out.
_NOT_TO_YOURSELF = {"disable": "turn off", "remove": "remove", "set_role": "change the role of"}


class OrderBody(BaseModel):
    medication_name: str = Field(max_length=120)
    dose: str = Field(max_length=120)
    frequency: str = Field(max_length=120)
    start_date: str = Field(max_length=40)
    # False asks for the warnings first. True writes the order.
    confirm: bool = False


class CancelOrderBody(BaseModel):
    medication_id: str = Field(max_length=120)
    reason: str = Field(default="", max_length=500)


class PriorAuthBody(BaseModel):
    medication_id: str = Field(max_length=120)
    action: Literal["prepare", "withdraw"]
    urgency: str = Field(default="standard", max_length=20)
    reason: str = Field(default="", max_length=2000)
    tried: str = Field(default="", max_length=2000)
    diagnosis: str = Field(default="", max_length=600)
    quantity: str = Field(default="", max_length=600)


class LoginBody(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=200)
    # The six-digit code from an authenticator app, for an account that has
    # one. Or one of the person's recovery codes, when the phone is lost.
    code: str | None = Field(default=None, max_length=24)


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
    # Every upload is read here, one at a time. Files an earlier server had
    # stored but not read yet are picked up again further down.
    app.state.read_queue = uploads.ReadQueue(app.state.inbox)
    store = UserStore(users, root=app.state.reviews)
    assignments = Assignments(app.state.reviews)
    # One record per patient across packets (medextract.patientindex).
    index = PatientIndex(app.state.reviews)
    app.state.patient_index = index
    signing_key = secret or session_secret()
    secure_cookie = os.environ.get("MEDEXTRACT_COOKIE_SECURE", "") == "1"

    ends = SessionEnds(app.state.reviews)
    used_codes = UsedCodes(app.state.reviews)
    idle = idle_seconds()

    def set_session_cookie(response: Response, token: str, expires: int) -> None:
        response.set_cookie(
            COOKIE,
            token,
            max_age=max(1, int(expires - time.time())),
            httponly=True,
            samesite="strict",
            secure=secure_cookie,
            path="/",
        )

    def current_user(
        request: Request,
        token: str | None = Cookie(default=None, alias=COOKIE),
    ) -> User:
        # Idle time is checked here, not in open_session, so that the moment
        # a session is found idle can be written to the access log, once.
        session = open_session(token, signing_key, idle=SESSION_SECONDS)
        if session is not None and ends.ended(session):
            session = None
        if session is not None and time.time() - session.seen > idle:
            ends.end(session)
            log_access(
                app.state.reviews, action="logout", username=session.username, detail="idle"
            )
            session = None
        user = store.get(session.username) if session else None
        if session is None or user is None:
            raise HTTPException(status_code=401, detail="Sign in to continue")
        request.state.session = session
        # Each request counts as activity. The cookie gets a new "last seen"
        # time at most once a minute, and never a later final expiry.
        if time.time() - session.seen >= REFRESH_SECONDS:
            request.state.renewed = (
                issue_session(user, signing_key, renew=session),
                session.expires,
            )
        return user

    @app.middleware("http")
    async def keep_session_fresh(request: Request, call_next):
        response = await call_next(request)
        renewed = getattr(request.state, "renewed", None)
        if renewed and response.status_code < 400 and request.url.path != "/api/logout":
            set_session_cookie(response, *renewed)
        return response

    def _carry_over() -> None:
        """Assignments made by written name, before the patient index, move
        onto patient records the first time they are needed."""

        if assignments.by_name():
            _patient_file()  # places every packet in the index first
            assignments.carry_over(index.with_name_key)

    def may_see(user: User, case_id: str, *, patient: str | None = None) -> bool:
        """Whether this person may see this packet: an admin and an account
        marked as seeing all patients always, anyone else only a packet that
        is assigned to them or whose patient is. ``patient`` is the id of
        the packet's patient record when the caller already has it ("" when
        it has none)."""

        if user.sees_all:
            return True
        _carry_over()
        if patient is None:
            if assignments.assigned(user.username, case_id, None):
                return True
            # A packet that has not been read has no patient yet. Only the
            # person it was assigned to when it was added sees it until then.
            patient = index.resolve(case_id, _summary_counts(case_id).get("patient"))
        return assignments.assigned(user.username, case_id, patient or None)

    def sees_record(user: User | None, patient: str) -> bool:
        """Whether this person may see a whole patient record."""

        return user is None or user.sees_all or user.username in assignments.patient_people(patient)

    def _indexed(case_id: str, patient: dict) -> dict:
        """A packet's patient for the screens: ``key`` is the id of the
        patient record, which is what packets are grouped and assigned by.
        The written name's own key moves to ``name_key``."""

        return {
            **patient,
            "key": index.resolve(case_id, patient),
            "name_key": patient.get("key"),
        }

    def require(permission: str):
        def check(request: Request, user: User = Depends(current_user)) -> User:  # noqa: B008
            case_id = request.path_params.get("case_id")
            if case_id is not None and user.can(permission):
                # Every request that names a packet passes here, so a packet
                # that is not this person's cannot be read, changed, routed
                # or downloaded by typing its address.
                _check_id(case_id)
                if not may_see(user, case_id):
                    log_access(
                        app.state.reviews,
                        action="denied",
                        username=user.username,
                        role=user.role,
                        case_id=case_id,
                        detail="not assigned",
                    )
                    raise HTTPException(
                        status_code=403, detail="This patient is not assigned to you."
                    )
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
    can_manage_accounts = Depends(require("accounts"))
    can_upload = Depends(require("upload"))
    can_sign_off = Depends(require("sign_off"))
    can_clear = Depends(require("clear_warning"))
    can_answer = Depends(require("own_prescriptions"))
    can_assign = Depends(require("assign"))
    can_write_order = Depends(require("write_order"))
    can_prior_auth = Depends(require("prior_auth"))

    def load_case(case_id: str) -> tuple[Extraction, bool]:
        _check_id(case_id)
        try:
            return load_for_review(case_id, outputs=app.state.outputs, reviews=app.state.reviews)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    def assigned_people(case_id: str, patient: str | None) -> list[dict]:
        """Who this packet's patient is assigned to, by shown name."""

        names = {row["username"]: row for row in store.accounts()}
        found = dict.fromkeys(
            [*assignments.patient_people(patient), *assignments.packet_people(case_id)]
        )
        return [
            {"username": name, "name": names[name]["name"], "role": names[name]["role"]}
            for name in found
            if name in names and not names[name]["disabled"]
        ]

    def case_payload(
        case_id: str, extraction: Extraction, *, stale: bool, user: User | None = None
    ) -> dict:
        """Everything the screen shows for one case, from its working copy."""

        meta = _case_meta(app.state.samples, app.state.inbox, case_id)
        events = read_audit(case_id, reviews=app.state.reviews, limit=100_000)
        settled = settled_from(events)
        history = with_settled_checks(
            build_history(extraction, _machine_extraction(case_id, app.state.outputs)), settled
        )
        opioids = with_settled_opioids(opioid_view(extraction, history), settled)
        title = meta.get("title") or case_id
        signed = sign_off_state(events, extraction, open_warnings=open_warnings(history, opioids))
        findings = evaluate_rules(extraction)
        details = order_details(extraction)
        facts = case_facts(extraction)
        handoff = build_handoff(extraction, findings=findings, facts=facts)
        connected = _connected(case_id, extraction, handoff)
        requests = prior_auth_view(
            extraction, findings=findings, facts=facts, people=connected,
            order_details=details, sign_off=signed, title=title,
        )  # fmt: skip
        return {
            "title": title,
            "summary": meta.get("summary") or "",
            "review_stale": stale,
            **change_log(case_id, reviews=app.state.reviews, newest=_LOG_ON_SCREEN),
            "sign_off": signed,
            "prescriptions": prescriptions(
                extraction, events, user.prescriber_names if user else ()
            ),
            "packet": with_settled_packet(check_packet(extraction), settled),
            "findings": findings,
            "history": history,
            "opioids": opioids,
            "name_guard": name_guard(extraction),
            "order_details": details,
            "orders": orders_view(extraction),
            "prior_auth": requests,
            "facts": facts,
            "handoff": handoff,
            "outbound": outbound_view(
                extraction, events, handoff=handoff, prior_auth=requests,
                role=user.role if user else None,
            ),  # fmt: skip
            "people": connected,
            "patient_name": _patient_name(case_id, extraction, connected["patient"], user),
            "patient_record": _patient_record(case_id, connected["patient"]["key"], user),
            "assigned": assigned_people(case_id, connected["patient"]["key"]),
            "route": read_route(case_id, reviews=app.state.reviews),
            "assistant": assistant.status(),
            "extraction": extraction.model_dump(mode="json"),
        }

    def _connected(case_id: str, extraction: Extraction, handoff: dict) -> dict:
        connected = people(extraction, handoff=handoff)
        patient = connected["patient"]
        flat = {
            field: (patient[field] or {}).get("value")
            for field in ("name", "date_of_birth", "record_number")
        }
        patient["name_key"] = patient["key"]
        patient["key"] = index.resolve(case_id, flat)
        return connected

    def _patient_record(case_id: str, patient: str | None, user: User | None) -> dict:
        """The patient record this packet is in, the records that may be the
        same person, and the changes people made that can still be undone."""

        record = index.get(patient) or {}
        return {
            "id": patient,
            "name": record.get("name"),
            "date_of_birth": record.get("date_of_birth"),
            "record_numbers": record.get("record_numbers") or [],
            "packets": record.get("packets", 0),
            # A person put this packet here; the automatic match leaves it.
            "placed": index.pinned(case_id),
            "can_change": bool(user and user.can("link_patients")),
            "suggestions": index.suggestions(
                patient, visible=lambda other: sees_record(user, other)
            ),
            "changes": index.actions_for(patient, case_id),
        }

    # Every packet's patient, for finding a name that is close to one on
    # another packet. Kept for a short while: building it touches every case.
    app.state.patient_file = None
    _PATIENT_FILE_SECONDS = 20.0

    def _patient_file() -> tuple[list[dict], list[dict]]:
        kept = app.state.patient_file
        if kept is not None and time.monotonic() - kept[0] < _PATIENT_FILE_SECONDS:
            return kept[1], kept[2]
        lines = []
        for case in _catalog(app.state.samples, app.state.inbox, app.state.outputs):
            if _still_being_read(case["case_id"]):
                # Its line is being worked out by the reader. Next time.
                continue
            try:
                counts = _summary_counts(case["case_id"])
            except Exception:  # noqa: BLE001 - one bad case must not hide the rest
                continue
            if counts.get("patient"):
                lines.append(
                    {
                        "case_id": case["case_id"],
                        "title": case.get("title") or case["case_id"],
                        "patient": counts["patient"],
                    }
                )
        on_file = patients_on_file(lines)
        # Every packet gets its patient record here, in one write. This is
        # also how packets from before the index are carried over.
        index.sync(lines)
        app.state.patient_file = (time.monotonic(), lines, on_file)
        return lines, on_file

    def _patient_file_for(user: User | None) -> tuple[list[dict], list[dict]]:
        """The same, cut down to the patients this person may see, so a name
        close to one on another packet never shows a patient who is not theirs."""

        lines, on_file = _patient_file()
        if user is None or user.sees_all:
            return lines, on_file
        mine = [
            line
            for line in lines
            if may_see(
                user,
                line["case_id"],
                patient=index.resolve(line["case_id"], line["patient"]) or "",
            )
        ]
        return mine, patients_on_file(mine)

    def _read_the_same(case_id: str, patient: dict, user: User | None = None) -> list[dict]:
        """Other packets where the same name was read and nobody has chosen
        yet, so one correction can be given to all of them."""

        read_key = name_key(patient.get("read"))
        if not read_key:
            return []
        lines, _on_file = _patient_file_for(user)
        return [
            {"case_id": line["case_id"], "title": line["title"]}
            for line in lines
            if line["case_id"] != case_id
            and not line["patient"].get("decided")
            and name_key(line["patient"].get("read")) == read_key
            and not contradicts(patient, line["patient"])
        ]

    def _patient_name(
        case_id: str, extraction: Extraction, patient: dict, user: User | None = None
    ) -> dict:
        def value(fact: dict | None) -> str | None:
            return fact["value"] if fact else None

        flat = {
            "date_of_birth": value(patient["date_of_birth"]),
            "record_number": value(patient["record_number"]),
            "read": patient["read"],
        }
        _lines, on_file = _patient_file_for(user)
        view = patient_view(extraction, patient=flat, on_file=on_file)
        view["read_the_same"] = _read_the_same(case_id, flat, user)
        return view

    @app.post("/api/login")
    def login(body: LoginBody, request: Request, response: Response) -> dict:
        username = body.username.strip().lower()
        addr = _client_address(request)
        if sign_in_locked(app.state.reviews, store, username):
            log_access(app.state.reviews, action="login_locked", username=username, addr=addr)
            raise HTTPException(
                status_code=429, detail="Too many failed sign-ins. Try again in a few minutes."
            )
        user = store.authenticate(username, body.password)
        if user is None:
            log_access(app.state.reviews, action="login_failed", username=username, addr=addr)
            raise HTTPException(status_code=401, detail="Wrong username or password")
        secret = store.totp_secret(user.username)
        recovery_left: int | None = None
        if secret is None and totp_required():
            log_access(
                app.state.reviews, action="login_failed", username=username, addr=addr,
                detail="no second step set up",
            )  # fmt: skip
            raise HTTPException(
                status_code=403,
                detail="This account has no sign-in code set up. Ask the administrator.",
            )
        if secret is not None:
            if not (body.code or "").strip():
                # The password was right. Not a failure: the screen now asks
                # for the code. Nothing is signed in yet.
                raise HTTPException(
                    status_code=401,
                    detail="Enter the 6-digit code from your authenticator app.",
                    headers={"X-Second-Step": "code"},
                )
            if recovery_shape(body.code or "") is not None:
                # A recovery code stands in for the authenticator code, once.
                recovery_left = store.use_recovery_code(user.username, body.code or "")
                if recovery_left is None:
                    store.note_failure(username)
                    log_access(
                        app.state.reviews, action="login_failed", username=username, addr=addr,
                        detail="wrong recovery code",
                    )  # fmt: skip
                    raise HTTPException(
                        status_code=401,
                        detail="That recovery code is wrong or was already used. "
                        "Each one works once.",
                        headers={"X-Second-Step": "code"},
                    )
            else:
                step = totp_step(secret, body.code or "")
                if step is None or not used_codes.use(user.username, step):
                    store.note_failure(username)
                    log_access(
                        app.state.reviews, action="login_failed", username=username, addr=addr,
                        detail="wrong code" if step is None else "code already used",
                    )  # fmt: skip
                    raise HTTPException(
                        status_code=401,
                        detail="That code is wrong or was already used. Wait for the next one.",
                        headers={"X-Second-Step": "code"},
                    )
        set_session_cookie(
            response, issue_session(user, signing_key), int(time.time()) + SESSION_SECONDS
        )
        log_access(
            app.state.reviews, action="login", username=user.username, role=user.role, addr=addr,
            detail="recovery code" if recovery_left is not None else None,
        )  # fmt: skip
        answer = {"user": user.public(), "idle_seconds": idle}
        if recovery_left is not None:
            # So the screen can say how many are left before they run out.
            answer["recovery_codes_left"] = recovery_left
        return answer

    @app.post("/api/logout")
    def logout(
        request: Request,
        response: Response,
        reason: str = Query("", max_length=10),
        user: User = Depends(current_user),  # noqa: B008
    ) -> dict:
        # Ended on the server too, so a copy of the cookie stops working.
        session: Session = request.state.session
        ends.end(session)
        response.delete_cookie(COOKIE, path="/")
        log_access(
            app.state.reviews,
            action="logout",
            username=user.username,
            role=user.role,
            detail="idle" if reason == "idle" else None,
        )
        return {"ok": True}

    @app.get("/api/me")
    def me(user: User = Depends(current_user)) -> dict:  # noqa: B008
        return {"user": user.public(), "idle_seconds": idle}

    @app.get("/api/accounts")
    def accounts(user: User = can_read_log) -> dict:
        """Who has an account, their role, and whether a sign-in code is set
        up. Read-only: accounts are changed in the accounts file."""

        log_access(
            app.state.reviews, action="view_accounts", username=user.username, role=user.role
        )
        return {
            "code_required": totp_required(),
            # False when there is nowhere to keep a change.
            "editable": store.editable and user.can("accounts"),
            "roles": sorted(PERMISSIONS),
            "accounts": [
                {
                    **row,
                    "locked": sign_in_locked(app.state.reviews, store, row["username"]),
                    # Patients and single packets assigned to this person.
                    "assigned": assignments.count(row["username"]),
                }
                for row in store.accounts()
            ],
            # Removed accounts stay on record, so a name in the change log
            # can always be traced to one person.
            "removed": store.removed(),
        }

    def account_change(admin: User, action: str, target: str, change) -> dict:
        """Run one change to an account, log it, and turn a refusal into an
        answer the screen can show. The log never holds a password or secret."""

        try:
            result = change()
        except AccountError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        log_access(
            app.state.reviews, action=action, username=admin.username, role=admin.role,
            detail=target,
        )  # fmt: skip
        return result or {}

    @app.post("/api/accounts")
    def add_account(body: NewAccountBody, user: User = can_manage_accounts) -> dict:
        """Add an account. Its first password and authenticator secret are in
        this answer and nowhere else: the admin passes them to the person."""

        name = body.username.strip().lower()
        made = account_change(
            user, "account_added", name, lambda: store.create(name, body.name, body.role)
        )
        return {
            "username": name,
            "password": made["password"],
            "totp_secret": made["totp_secret"],
            "totp_uri": totp_uri(made["totp_secret"], name),
        }

    @app.post("/api/accounts/{username}")
    def change_account(
        username: str, body: AccountActionBody, user: User = can_manage_accounts
    ) -> dict:
        """Reset an account's password or sign-in code, or turn it off or on.

        Each of these ends the sessions that account has open. An admin
        cannot turn off their own account, so they cannot lock themselves out.
        """

        name = username.strip().lower()
        if name == user.username and body.action in _NOT_TO_YOURSELF:
            raise HTTPException(
                status_code=422,
                detail=f"You cannot {_NOT_TO_YOURSELF[body.action]} your own account. "
                "Ask another admin.",
            )
        answer: dict = {"username": name}
        if body.action == "set_role":
            role = (body.role or "").strip()
            before = account_change(
                user, "account_role_changed", f"{name}: {role}",
                lambda: {"value": store.set_role(name, role)},
            )["value"]  # fmt: skip
            answer.update(role=role, was=before)
            if role not in ASSIGNED_ROLES:
                # An admin sees every patient. Nothing stays assigned to one.
                answer["unassigned"] = assignments.remove_person(name)
            ends.end_user(name)
            return answer
        if body.action == "remove":
            kept = account_change(
                user, "account_removed", name, lambda: store.remove(name, by=user.username)
            )
            # The patients go back to the admin to give to someone else. What
            # the person signed stays in the change log under their name.
            answer.update(name=kept["name"], unassigned=assignments.remove_person(name))
            ends.end_user(name)
            return answer
        if body.action == "reset_password":
            answer["password"] = account_change(
                user, "account_password_reset", name,
                lambda: {"value": store.reset_password(name)},
            )["value"]  # fmt: skip
        elif body.action == "reset_code":
            secret = account_change(
                user, "account_code_reset", name, lambda: {"value": store.reset_code(name)}
            )["value"]
            answer.update(totp_secret=secret, totp_uri=totp_uri(secret, name))
        elif body.action in ("all_patients", "assigned_only"):
            everyone = body.action == "all_patients"
            account_change(
                user, "account_sees_all" if everyone else "account_assigned_only", name,
                lambda: store.set_all_patients(name, everyone),
            )  # fmt: skip
            return answer
        else:
            off = body.action == "disable"
            account_change(
                user, "account_disabled" if off else "account_enabled", name,
                lambda: store.set_disabled(name, off),
            )  # fmt: skip
        if body.action != "enable":
            ends.end_user(name)
        return answer

    @app.get("/api/me/recovery-codes")
    def own_recovery_codes(user: User = Depends(current_user)) -> dict:  # noqa: B008
        """Whether this person can have recovery codes, and how many unused
        ones they hold. Never the codes."""

        return {
            "available": store.editable and store.totp_secret(user.username) is not None,
            "left": store.recovery_codes_left(user.username),
            "size": RECOVERY_CODES,
        }

    @app.post("/api/me/recovery-codes")
    def new_own_recovery_codes(
        body: RecoveryCodesBody, user: User = Depends(current_user)  # noqa: B008
    ) -> dict:
        """Make a new set of recovery codes for yourself. They are in this
        answer and nowhere else, and any earlier set stops working."""

        if not store.editable:
            raise HTTPException(status_code=422, detail="Recovery codes cannot be made here.")
        try:
            codes = store.new_recovery_codes(user.username, body.current)
        except AccountError as exc:
            log_access(
                app.state.reviews, action="recovery_codes_refused", username=user.username,
                role=user.role,
            )  # fmt: skip
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        log_access(
            app.state.reviews, action="recovery_codes_made", username=user.username,
            role=user.role,
        )  # fmt: skip
        return {"codes": codes}

    @app.post("/api/me/password")
    def change_own_password(
        body: OwnPasswordBody, user: User = Depends(current_user)  # noqa: B008
    ) -> dict:
        """Change your own password. The current one must be right, and the
        new one must pass the password rules."""

        if not store.editable:
            raise HTTPException(status_code=422, detail="Passwords cannot be changed here.")
        try:
            store.set_password(user.username, body.current, body.new)
        except AccountError as exc:
            log_access(
                app.state.reviews, action="password_change_refused", username=user.username,
                role=user.role,
            )  # fmt: skip
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        log_access(
            app.state.reviews, action="password_changed", username=user.username, role=user.role
        )
        return {"ok": True}

    @app.get("/api/backups")
    def backups(user: User = can_read_log) -> dict:
        """Whether backups ran, were copied off the disk, and are tested.

        Read from the record files the backup scripts hand over after every
        run. The app does not make or open backups.
        """

        del user
        return backupstatus.status()

    @app.get("/api/access-log")
    def access_log(user: User = can_read_log) -> dict:
        entries = read_access_log(app.state.reviews)
        # Reading the log is itself logged. The entry shows from the next read.
        log_access(
            app.state.reviews, action="view_access_log", username=user.username, role=user.role
        )
        return {"entries": entries}

    def read_later(
        *,
        case_id: str,
        file: str,
        name: str | None,
        by: str,
        role: str | None = None,
        size: int | None = None,
        started: str | None = None,
        resumes: int = 0,
    ) -> dict:
        """Queue one stored file for the reader and log how it ends."""

        def forget() -> None:
            (app.state.inbox / file).unlink(missing_ok=True)
            uploads.name_path(app.state.inbox, case_id).unlink(missing_ok=True)

        def finished(failure: str | None) -> None:
            if not failure:
                _ready_for_list(case_id)
            log_access(
                app.state.reviews, action="upload_failed" if failure else "upload",
                username=by, role=role, case_id=case_id,
                detail=None if failure or size is None else f"{size} bytes",
            )  # fmt: skip

        return app.state.read_queue.start(
            case_id=case_id, file=file, name=name, by=by, outputs=app.state.outputs,
            failed=forget, done=finished, started=started, resumes=resumes,
        )  # fmt: skip

    def take_over() -> None:
        # A server that stopped with files still waiting loses none of them.
        for left in uploads.take_over_stopped(app.state.inbox):
            read_later(
                case_id=left["case_id"], file=left["file"], name=left.get("name"),
                by=str(left.get("by") or ""), started=left.get("started"),
                resumes=int(left.get("resumes") or 0),
            )  # fmt: skip

    # When the server starts serving, not when this module is imported.
    app.router.on_startup.append(take_over)
    # Files still waiting stay stored, with their notes, for the next start.
    app.router.on_shutdown.append(lambda: app.state.read_queue.close(wait=False))

    receiving = threading.BoundedSemaphore(_uploads_at_once())

    @app.post("/api/inbox")
    async def upload(
        request: Request,
        response: Response,
        name: str | None = Query(default=None, min_length=1, max_length=200),
        x_file_name: str | None = Header(default=None, max_length=600),
        background: bool = Query(default=False),
        user: User = can_upload,
    ) -> dict:
        """Take one document or recording, store it, and extract it.

        The file arrives over the connection and is written once, already
        encrypted when a data key is configured. It never sits in the inbox
        in readable form.

        The packet gets a neutral id (``packet-...``), so the file's name is
        in no address, stored file name or log line afterwards. Send the name
        in the ``X-File-Name`` header, percent-encoded, to keep it out of the
        address of this request too. ``?name=`` still works. The name is kept
        beside the stored file, encrypted like it, and shown as the title.

        With ``background=1`` the answer comes as soon as the file is stored
        (202, status "reading") and the file is read afterwards. Ask
        ``GET /api/inbox/{case_id}`` how it went.
        """

        given = unquote(x_file_name) if x_file_name else name
        if not given or len(given) > 200:
            raise HTTPException(status_code=422, detail="Send the file's name.")
        filename = Path(given.replace("\\", "/")).name
        suffix = Path(filename).suffix.lower()
        if suffix not in INPUT_SUFFIXES:
            raise HTTPException(
                status_code=415,
                detail="Use a PDF, a photo (PNG, JPG, TIFF) or a recording (WAV, MP3, M4A).",
            )
        try:
            named = case_id_for(Path(filename))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Give the file a name.") from exc

        def name_taken() -> bool:
            cases = _manifest(app.state.samples)
            return named in {case["case_id"] for case in cases} or any(
                named in (other["case_id"], _slug(other["title"]))
                for other in _inbox_cases(app.state.inbox, set())
            )

        # Looking through the folder is kept off the loop that answers
        # everyone else's requests.
        if await run_in_threadpool(name_taken):
            raise HTTPException(
                status_code=409, detail="A packet with this name already exists. Rename the file."
            )
        case_id = uploads.new_packet_id()
        target = app.state.inbox / f"{case_id}{suffix}"
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail=_TOO_LARGE)

        def forget() -> None:
            target.unlink(missing_ok=True)
            uploads.name_path(app.state.inbox, case_id).unlink(missing_ok=True)

        chunks: list[bytes] = []

        def store() -> None:
            try:
                uploads.write_name(app.state.inbox, case_id, filename)
                write_bytes_atomic(target, b"".join(chunks))
            except BaseException:
                forget()
                raise
            finally:
                chunks.clear()
                if size > _TRIM_AFTER:
                    trim_memory()

        # A file is held in memory from arriving until it is stored, about
        # three times its size while it is being sealed. Only a few are taken
        # in at once, so twenty large files sent together cannot use up the
        # server's memory. The rest wait to be sent, without holding a thread.
        while not receiving.acquire(blocking=False):
            await asyncio.sleep(0.05)
        try:
            size = 0
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(status_code=413, detail=_TOO_LARGE)
                chunks.append(chunk)
            # Scanned from memory, before anything of the file is written.
            await run_in_threadpool(_scan_upload, app.state.reviews, user, case_id, chunks)
            if size == 0:
                raise HTTPException(status_code=422, detail="The file is empty.")
            # Stored before anything else, so a 202 means the file is safe.
            await run_in_threadpool(store)
        finally:
            chunks.clear()
            receiving.release()
        if not user.sees_all:
            # The person who adds a packet keeps it, whoever its patient is
            # assigned to later.
            await run_in_threadpool(
                lambda: assignments.change(user.username, packets=[case_id])
            )
        queue: uploads.ReadQueue = app.state.read_queue
        if background:

            note = read_later(
                case_id=case_id, file=target.name, name=filename,
                by=user.username, role=user.role, size=size,
            )  # fmt: skip
            response.status_code = 202
            return uploads.public(note)
        # Read by the same single reader as background uploads, so files sent
        # at once wait their turn. The request waits without holding a thread.
        reading = queue.submit(target, case_id, app.state.outputs)
        # Tidied up here, not after the wait below, so a file that could not
        # be read is removed even when the person has stopped waiting.
        reading.add_done_callback(
            lambda done: forget() if done.cancelled() or done.exception() else None
        )
        try:
            medication_count = await asyncio.wrap_future(reading)
        except Exception as exc:  # noqa: BLE001 - tell the person why, keep serving
            log_access(
                app.state.reviews, action="upload_failed", username=user.username,
                role=user.role, case_id=case_id,
            )  # fmt: skip
            raise HTTPException(
                status_code=422,
                detail=f"This file could not be read: {queue.reason(exc)}",
            ) from exc
        await run_in_threadpool(_ready_for_list, case_id)
        log_access(
            app.state.reviews, action="upload", username=user.username, role=user.role,
            case_id=case_id, detail=f"{size} bytes",
        )  # fmt: skip
        return {"case_id": case_id, "medication_count": medication_count}

    @app.get("/api/inbox")
    def uploads_waiting(user: User = can_upload) -> dict:
        """Uploads that are still being read, and those that failed and why."""

        notes = uploads.waiting(app.state.inbox)
        if not user.sees_all:
            notes = [note for note in notes if note.get("by") == user.username]
        shown = uploads.rows_for_screen(notes)
        # With thousands of files waiting, the screen gets the first rows and
        # a count, not thousands of rows every few seconds.
        return {
            "uploads": [uploads.public(note) for note in shown],
            "more": len(notes) - len(shown),
            "reading": sum(1 for note in notes if note.get("status") == "reading"),
        }

    @app.delete("/api/inbox/{case_id}")
    def dismiss_upload(case_id: str, user: User = can_upload) -> dict:
        """Take a failed upload off the list. One still being read stays."""

        del user
        _check_id(case_id)
        if not uploads.dismiss(app.state.inbox, case_id):
            raise HTTPException(status_code=404, detail="No failed upload with this name.")
        return {"case_id": case_id, "status": "dismissed"}

    @app.get("/api/inbox/{case_id}")
    def upload_status(case_id: str, user: User = can_upload) -> dict:
        """How the reading of one uploaded file is going: reading, ready or failed."""

        del user
        _check_id(case_id)
        note = uploads.read_note(app.state.inbox, case_id)
        if note is None:
            if (app.state.outputs / case_id / "extraction.json").is_file():
                return {"case_id": case_id, "status": "ready", "detail": None}
            raise HTTPException(status_code=404, detail="No upload with this name.")
        return uploads.public(note)

    @app.get("/api/health")
    def health() -> dict:
        return {
            "ok": True,
            "synthetic": True,
            "version": __version__,
            "virus_scan": scan.enabled(),
            "assistant": assistant.enabled(),
        }

    # What the case list shows for each case, kept until the case changes.
    # Without it every request for the list loaded, checked and ran the rules
    # on every case.
    summaries: dict[str, tuple[tuple, dict]] = {}
    app.state.summaries = summaries
    # Cases whose saved line was worked out by an older version of the code.
    # The list shows that line at once, and the background pass below works
    # it out again, so a new version never makes a person wait for the list.
    outdated: set[str] = set()
    app.state.outdated_summaries = outdated

    def _summary_counts(case_id: str, *, refresh: bool = False) -> dict:
        path = app.state.outputs / case_id / "extraction.json"
        try:
            read_at = path.stat().st_mtime_ns
        except FileNotFoundError:
            return {}
        # The reading and the reviewer's working copy are the only things the
        # counts depend on. Either one changing makes a new key.
        key = (read_at, store_for(app.state.reviews).stamp(case_id, "review"))
        kept = summaries.get(case_id)
        if kept is not None and kept[0] == key and not (refresh and case_id in outdated):
            return dict(kept[1])
        # A restart empties the list above. The counts are also kept beside
        # the reading, so a server that has just started (or woken) does not
        # run every rule on every case before it can show the list.
        saved_at = path.with_name("summary.json")
        saved_key = [*key, _CODE_STAMP]
        try:
            saved = json.loads(read_text(saved_at))
            found = saved.get("key")
            same_case = isinstance(found, list) and found[:2] == saved_key[:2]
            if same_case and isinstance(saved.get("counts"), dict):
                if found == saved_key:
                    outdated.discard(case_id)
                    summaries[case_id] = (key, saved["counts"])
                    return dict(saved["counts"])
                if not refresh:
                    outdated.add(case_id)
                    summaries[case_id] = (key, saved["counts"])
                    return dict(saved["counts"])
        except (OSError, ValueError, AttributeError):
            pass
        try:
            extraction, _stale = load_for_review(
                case_id, outputs=app.state.outputs, reviews=app.state.reviews
            )
        except FileNotFoundError:
            return {}
        counts = listline.counts(extraction, evaluate=evaluate_rules)
        summaries[case_id] = (key, counts)
        outdated.discard(case_id)
        listline.save(saved_at, saved_key, counts)
        return dict(counts)

    def _ready_for_list(case_id: str) -> None:
        """Work out a new case's line for the list while it is being added,
        so the next person to open the list does not wait for it."""

        try:
            _summary_counts(case_id)
        except Exception:  # noqa: BLE001 - the list works it out later
            pass

    def _warm_summaries(rest: float = _WARM_REST) -> None:
        for case in _catalog(app.state.samples, app.state.inbox, app.state.outputs):
            case_id = case["case_id"]
            try:
                _summary_counts(case_id)
                if case_id in outdated:
                    _summary_counts(case_id, refresh=True)
                    # One case at a time, with a rest, so people using the
                    # app keep most of the processor.
                    time.sleep(rest)
            except Exception:  # noqa: BLE001 - a bad case must not stop the rest
                continue

    app.state.warm_summaries = _warm_summaries

    if os.environ.get("MEDEXTRACT_WARM_LIST") == "1":
        # After a new version the saved counts are worked out again. Doing it
        # here keeps that off the first person's request for the list.
        threading.Thread(target=_warm_summaries, name="warm-case-list", daemon=True).start()

    def _still_being_read(case_id: str) -> bool:
        note = uploads.read_note(app.state.inbox, case_id)
        return note is not None and note.get("status") == "reading"

    @app.get("/api/cases")
    def list_cases(request: Request, user: User = can_view) -> Response:
        cases = []
        # Packets that are new since the last look get their patient record
        # in one write, before the rows are made.
        _patient_file()
        for case in _catalog(app.state.samples, app.state.inbox, app.state.outputs):
            case_id = case["case_id"]
            extracted = (app.state.outputs / case_id / "extraction.json").is_file()
            if extracted and _still_being_read(case_id):
                # The reader has written the reading and is working out the
                # line for the list. Until it has, the case shows as not read
                # yet. Otherwise this request would run every rule on it too,
                # at the same moment, and a long file held the list for many
                # seconds.
                extracted = False
            summary = {
                "case_id": case_id,
                "title": case.get("title") or case_id,
                "summary": case.get("summary") or "",
                "set": case.get("set") or "core",
                "synthetic": True,
                "extracted": extracted,
                "medication_count": 0,
                "needs_review": 0,
                "flagged_values": 0,
                "unconfirmed": 0,
                "rule_flags": 0,
                "route": read_route(case_id, reviews=app.state.reviews)["status"],
                "mode": None,
                "estimated_cost_usd": None,
                "hypothetical": None,
                "patient": {
                    "key": None, "name": None, "date_of_birth": None, "record_number": None,
                    "check": False, "decided": False, "read": None,
                },
                "doctors": [],
                "insurance": {
                    "insurer": None, "claim_number": None,
                    "ready": 0, "held": 0, "complete": False,
                },
                "pharmacy": {"ready": 0, "held": 0, "complete": False},
            }
            if extracted:
                summary.update(_summary_counts(case_id))
                summary["patient"] = _indexed(case_id, summary["patient"])
            # Only the patients assigned to this person. The record is passed
            # ("" when the packet has none), so the saved line is not read twice.
            if not may_see(user, case_id, patient=summary["patient"]["key"] or ""):
                continue
            cases.append(summary)
        body = json.dumps({"synthetic": True, "cases": cases}, separators=(",", ":")).encode()
        headers = {"Vary": "Accept-Encoding"}
        # The list is the one answer that grows with every packet, and it is
        # repetitive, so it packs to about a tenth.
        if len(body) >= _GZIP_FROM and "gzip" in request.headers.get("accept-encoding", ""):
            body = gzip.compress(body, compresslevel=5)
            headers["Content-Encoding"] = "gzip"
        return Response(content=body, media_type="application/json", headers=headers)

    def _assignment_rows(q: str, unassigned: bool) -> list[dict]:
        lines, _on_file = _patient_file()
        _carry_over()
        rows = patient_rows(
            [{**line, "patient": _indexed(line["case_id"], line["patient"])} for line in lines],
            assignments,
        )
        if unassigned:
            rows = [row for row in rows if not row["people"] and not row["packet_people"]]
        if q.strip():
            rows = [row for row in rows if matches(row, q)]
        return rows

    def _assignable() -> dict[str, dict]:
        return {
            row["username"]: row
            for row in store.accounts()
            if row["role"] in ASSIGNED_ROLES and not row["disabled"]
        }

    @app.post("/api/assignments/find")
    def list_assignments(body: FindPatientsBody, user: User = can_assign) -> dict:
        """Patients and who each is assigned to, for the admin. The first
        rows a search finds, and how many it found in all. The search is in
        the body, so a patient's name is never part of an address."""

        q, unassigned = body.q, body.unassigned

        every = _assignment_rows("", False)
        counts: dict[str, int] = {}
        for row in every:
            for name in row["people"]:
                counts[name] = counts.get(name, 0) + 1
        rows = _assignment_rows(q, unassigned)
        log_access(
            app.state.reviews, action="view_assignments", username=user.username,
            role=user.role,
        )  # fmt: skip
        return {
            "people": [
                {
                    "username": name,
                    "name": row["name"],
                    "role": row["role"],
                    "sees_all": row["sees_all"],
                    "patients": counts.get(name, 0),
                }
                for name, row in _assignable().items()
            ],
            "total": len(every),
            "unassigned": sum(
                1 for row in every if not row["people"] and not row["packet_people"]
            ),
            "found": len(rows),
            "rows": rows[:_ASSIGN_ROWS],
        }

    @app.post("/api/assignments")
    def change_assignments(body: AssignBody, user: User = can_assign) -> dict:
        """Assign patients to one person, or take them off. Either the rows
        named, or every row the search finds."""

        name = body.username.strip().lower()
        if name not in _assignable():
            raise HTTPException(
                status_code=422,
                detail="Choose a nurse, doctor or adjuster whose account is on.",
            )
        if body.everyone_found:
            chosen = _assignment_rows(body.q, body.unassigned)
        else:
            wanted = set(body.ids)
            chosen = [row for row in _assignment_rows("", False) if row["id"] in wanted]
            if len(chosen) != len(wanted):
                raise HTTPException(
                    status_code=409,
                    detail="The list has changed since the page was loaded. Reload and try again.",
                )
        assign = body.action == "assign"
        patients = [row["key"] for row in chosen if row["kind"] == "patient"]
        packets = [row["key"] for row in chosen if row["kind"] == "packet"]
        if not assign:
            # Taking a person off a patient also takes them off that
            # patient's single packets, or they would still see those.
            packets += [case for row in chosen for case in row["case_ids"]]
        try:
            changed = assignments.change(
                name, patients=patients, packets=packets, assign=assign
            )
        except AssignmentError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        action = "patient_assigned" if assign else "patient_unassigned"
        # The log names a packet of each patient, never the patient's name.
        for row in chosen[:_ASSIGN_LOGGED]:
            log_access(
                app.state.reviews, action=action, username=user.username, role=user.role,
                case_id=row["case_ids"][0], detail=name,
            )  # fmt: skip
        if len(chosen) > _ASSIGN_LOGGED:
            log_access(
                app.state.reviews, action=action, username=user.username, role=user.role,
                detail=f"{name}: {len(chosen)} patients at once",
            )  # fmt: skip
        return {"username": name, "rows": len(chosen), "changed": changed}

    @app.get("/api/cases/{case_id}")
    def get_case(case_id: str, user: User = can_view) -> dict:
        _check_id(case_id)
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
        return case_payload(case_id, extraction, stale=stale, user=user)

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

    @app.post("/api/normalize")
    def normalize_preview(body: NormalizeBody, user: User = can_review) -> dict:
        # What a typed value would be saved as, so the reviewer sees it before
        # saving. The same function the save itself uses. A POST, so the typed
        # text travels in the body and never lands in a URL or a server log.
        del user
        return {"normalized": normalize_field(body.field, body.value)}

    # The text looked for is document text, so it travels in the request
    # body. An address would leave it in server and proxy logs.
    @app.post("/api/cases/{case_id}/locate")
    def locate(
        case_id: str,
        body: LocateBody,
        user: User = can_view,
    ) -> dict:
        page, q = body.page, body.q
        _check_id(case_id)
        pdf = _pdf_for(app.state.samples, app.state.inbox, case_id)
        _check_page(case_id, page, app.state.outputs)
        # A highlight lookup shows where a value sits on a page, so it is
        # logged like a page view. The text looked for is never logged.
        log_access(
            app.state.reviews,
            action="locate",
            username=user.username,
            role=user.role,
            case_id=case_id,
            page=page,
        )
        kind = _page_kind(case_id, page, app.state.outputs)
        if kind == "ocr":
            rects = _cached_ocr_rects(case_id, page, q, app.state.outputs)
        else:
            try:
                rects = text_search_rects(pdf, page, q)
            except (IndexError, ValueError) as exc:
                raise HTTPException(status_code=404, detail="Page not found") from exc
        return {"page": page, "rects": rects, "spans": []}

    # A question is about the document, so like the text looked for above it
    # travels in the body and is never logged. That someone asked is logged.
    @app.post("/api/cases/{case_id}/ask")
    def ask(case_id: str, body: AskBody, user: User = can_view) -> dict:
        if not assistant.enabled():
            raise HTTPException(status_code=404, detail="No model service is set up.")
        extraction, _stale = load_case(case_id)
        log_access(
            app.state.reviews,
            action="ask",
            username=user.username,
            role=user.role,
            case_id=case_id,
        )
        try:
            if body.scope == "published":
                return library.ask(extraction, body.question)
            return assistant.ask(extraction, body.question)
        except assistant.AssistantBusy as exc:
            raise HTTPException(
                status_code=429,
                detail="The model is answering another question. Try again in a moment.",
                headers={"Retry-After": "10"},
            ) from exc
        except assistant.AssistantFailed as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.post("/api/cases/{case_id}/decisions")
    def decide(
        case_id: str,
        body: DecisionBody,
        user: User = can_review,
    ) -> dict:
        _check_id(case_id)
        if body.field not in FIELDS:
            raise HTTPException(status_code=400, detail="Unknown field")
        current, _stale = load_case(case_id)
        if body.medication_id in written_ids(current) and not (
            user.can("write_order") and body.action == "edit" and body.field != "prescriber"
        ):
            # An order typed by a doctor was not read from a page, so there
            # is nothing for a reviewer to confirm, mark wrong or undo.
            raise HTTPException(
                status_code=403,
                detail=(
                    "This order was written in the app. Only a doctor can change it, "
                    "and its prescriber is the doctor who wrote it."
                ),
            )
        try:
            extraction, event = apply_decision(
                case_id,
                medication_id=body.medication_id,
                field=body.field,
                action=body.action,
                value=body.value,
                page=body.page,
                reviewer=user.username,
                signer=_signer(user),
                outputs=app.state.outputs,
                reviews=app.state.reviews,
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            **case_payload(case_id, extraction, stale=False, user=user),
            "event": event.model_dump(mode="json"),
        }

    @app.post("/api/cases/{case_id}/patient")
    def choose_patient_name(
        case_id: str, body: PatientNameBody, user: User = can_review
    ) -> dict:
        """Confirm or correct the patient's name on this packet, or take that
        back. ``also`` gives the same name to other packets read the same way."""

        _check_id(case_id)
        targets = [case_id]
        if body.action == "set" and body.also:
            try:
                counts = _summary_counts(case_id)
            except FileNotFoundError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            allowed = {
                item["case_id"]
                for item in _read_the_same(case_id, counts.get("patient") or {}, user)
            }
            for other in dict.fromkeys(body.also):
                _check_id(other)
                if other not in allowed:
                    raise HTTPException(
                        status_code=409,
                        detail=(
                            "Another packet has changed since the page was loaded. "
                            "Reload the case and choose again."
                        ),
                    )
                targets.append(other)
        extraction, event = None, None
        try:
            for target in targets:
                changed, logged = decide_patient(
                    target,
                    action=body.action,
                    name=body.name,
                    reviewer=user.username,
                    signer=_signer(user),
                    outputs=app.state.outputs,
                    reviews=app.state.reviews,
                )
                if target == case_id:
                    extraction, event = changed, logged
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        finally:
            app.state.patient_file = None
        if not user.sees_all:
            # The new name may be a patient who is assigned to someone else.
            # The person who chose it keeps the packets they were working on.
            lost = [target for target in targets if not may_see(user, target)]
            if lost:
                assignments.change(user.username, packets=lost)
        return {
            **case_payload(case_id, extraction, stale=False, user=user),
            "event": event.model_dump(mode="json"),
            "also_changed": len(targets) - 1,
        }

    @app.post("/api/cases/{case_id}/checks")
    @app.post("/api/cases/{case_id}/history-checks")
    def settle_check(case_id: str, body: HistoryCheckBody, user: User = can_review) -> dict:
        """Confirm one check against its page, or reopen it. The check may be
        from the medication history, the packet check or the opioid view."""

        _check_id(case_id)
        try:
            extraction, stale = load_for_review(
                case_id, outputs=app.state.outputs, reviews=app.state.reviews
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        history = build_history(extraction, _machine_extraction(case_id, app.state.outputs))
        known = {
            item["key"]: f"{drug['name']}: {item['text']}"
            for drug in history["drugs"]
            for item in drug_checks(drug)
        }
        for item in packet_checks(check_packet(extraction)):
            known.setdefault(item["key"], f"Packet check: {item['text']}")
        for item in opioid_checks(opioid_view(extraction, history)):
            known.setdefault(item["key"], f"Opioid and sedative safety: {item['text']}")
        if body.key not in known:
            # The check is gone or reworded, usually because a value was
            # corrected since the screen was loaded.
            raise HTTPException(
                status_code=409,
                detail="This check has changed since the page was loaded. Reload the case.",
            )
        settled = settled_from(read_audit(case_id, reviews=app.state.reviews, limit=100_000))
        if settled.get(body.key, {}).get("cleared"):
            # A doctor's clearance is the doctor's to take back.
            raise HTTPException(
                status_code=409,
                detail="A doctor cleared this warning. Only a doctor can put it back.",
            )
        event = settle_history_check(
            case_id,
            key=body.key,
            text=known[body.key],
            action=body.action,
            reviewer=user.username,
                signer=_signer(user),
            outputs=app.state.outputs,
            reviews=app.state.reviews,
        )
        return {
            **case_payload(case_id, extraction, stale=stale, user=user),
            "event": event.model_dump(mode="json"),
        }

    _LINK_ACTIONS = {
        "merge": "merge_patient",
        "split": "split_patient",
        "place": "place_patient",
        "apart": "apart_patient",
        "undo": "undo_patient_link",
    }
    # A merge writes a signed entry on each packet it moved, up to this many.
    _LINK_LOGGED = 25

    @app.post("/api/cases/{case_id}/patient-record")
    def change_patient_record(
        case_id: str, body: PatientRecordBody, user: User = Depends(require("link_patients"))  # noqa: B008
    ) -> dict:
        """Merge another patient record into this packet's, move this packet
        out to a record of its own, note that two records are different
        people, or undo one of those. Each is signed in the change log."""

        extraction, stale = load_case(case_id)
        flat = _connected(case_id, extraction, {})["patient"]
        own = flat["key"]
        packet = {
            field: (flat[field] or {}).get("value")
            for field in ("name", "date_of_birth", "record_number")
        }
        if body.action in ("merge", "place", "apart"):
            if not body.other:
                raise HTTPException(status_code=422, detail="Choose the other patient record.")
            if not sees_record(user, body.other):
                raise HTTPException(
                    status_code=403, detail="This patient is not assigned to you."
                )
        if body.action in ("merge", "split", "apart") and not own:
            raise HTTPException(
                status_code=409, detail="This packet is not in a patient record yet."
            )
        try:
            if body.action == "merge":
                before = {
                    own: assignments.patient_people(own),
                    body.other: assignments.patient_people(body.other),
                }
                action = index.merge(own, body.other, by=user.username, case_id=case_id)
                # People assigned to either record see the merged one.
                assignments.set_patient_people(own, [*before[own], *before[body.other]])
                index.keep_people(action["id"], before)
            elif body.action == "split":
                action = index.move_out(case_id, packet, by=user.username)
                # The same people keep the packet in its new record.
                assignments.set_patient_people(
                    action["made"][0], assignments.patient_people(own)
                )
            elif body.action == "place":
                action = index.place(case_id, packet, body.other, by=user.username)
            elif body.action == "apart":
                action = index.keep_apart(own, body.other, by=user.username, case_id=case_id)
            else:
                if not body.change:
                    raise HTTPException(status_code=422, detail="Choose the change to undo.")
                earlier = index.action(body.change)
                if earlier is None or not all(
                    sees_record(user, record) or record in (earlier.get("made") or [])
                    for record in earlier["patients"]
                ):
                    raise HTTPException(
                        status_code=409, detail="This change cannot be undone from here."
                    )
                action = index.undo(body.change, by=user.username, case_id=case_id)
                for record, names in (action["undid"].get("people") or {}).items():
                    assignments.set_patient_people(record, names)
                for record in action["undid"].get("made") or []:
                    assignments.set_patient_people(record, [])
        except PatientIndexError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        finally:
            app.state.patient_file = None
        index.set_signer(action["id"], user.name)
        touched = list(dict.fromkeys([case_id, *(move[0] for move in action["moves"])]))
        event = None
        for target in touched[:_LINK_LOGGED]:
            try:
                logged = doctor_event(
                    target,
                    user,
                    action=_LINK_ACTIONS[body.action],
                    key=action["id"],
                    text=action["text"],
                    field="patient_record",
                )
            except FileNotFoundError:
                continue
            if target == case_id:
                event = logged
        return {
            **case_payload(case_id, extraction, stale=stale, user=user),
            "event": event,
            "change": action["id"],
        }

    @app.post("/api/patient-records/find")
    def find_patient_records(
        body: FindRecordsBody, user: User = Depends(require("link_patients"))  # noqa: B008
    ) -> dict:
        """Patient records by name, date of birth or record number, to merge
        with or to put a packet in. Only records this person may see. The
        search is in the body, so a name is never part of an address."""

        _patient_file()
        _carry_over()
        rows, found = index.find(body.q, visible=lambda record: sees_record(user, record))
        return {"rows": rows, "found": found}

    def doctor_event(case_id: str, user: User, **fields) -> dict:
        return record_event(
            case_id,
            reviewer=user.username,
            signer=_signer(user),
            outputs=app.state.outputs,
            reviews=app.state.reviews,
            **fields,
        ).model_dump(mode="json")

    @app.post("/api/cases/{case_id}/warnings")
    def clear_warning(case_id: str, body: WarningBody, user: User = can_clear) -> dict:
        """Clear one medication history or opioid warning, with a reason, or
        put a cleared one back. A doctor's call: a reviewer can only record
        that the warning was checked against the page."""

        extraction, stale = load_case(case_id)
        history = build_history(extraction, _machine_extraction(case_id, app.state.outputs))
        known = {
            item["key"]: f"{drug['name']}: {item['text']}"
            for drug in history["drugs"]
            for item in drug_checks(drug)
        }
        for item in opioid_checks(opioid_view(extraction, history)):
            known.setdefault(item["key"], f"Opioid and sedative safety: {item['text']}")
        if body.key not in known:
            raise HTTPException(
                status_code=409,
                detail="This warning has changed since the page was loaded. Reload the case.",
            )
        reason = " ".join(body.reason.split())
        settled = settled_from(read_audit(case_id, reviews=app.state.reviews, limit=100_000))
        cleared = bool(settled.get(body.key, {}).get("cleared"))
        if body.action == "clear":
            if len(reason) < 3:
                raise HTTPException(status_code=422, detail="Give a reason for clearing this.")
            if cleared:
                raise HTTPException(status_code=409, detail="This warning is already cleared.")
        elif not cleared:
            raise HTTPException(status_code=409, detail="This warning is not cleared.")
        event = doctor_event(
            case_id,
            user,
            action="clear_warning" if body.action == "clear" else "restore_warning",
            key=body.key,
            text=known[body.key],
            note=reason or None,
        )
        return {**case_payload(case_id, extraction, stale=stale, user=user), "event": event}

    @app.post("/api/cases/{case_id}/sign-off")
    def sign_off(case_id: str, body: SignOffBody, user: User = can_sign_off) -> dict:
        """A doctor's final approval of the medication list, or its withdrawal."""

        extraction, stale = load_case(case_id)
        state = case_payload(case_id, extraction, stale=stale, user=user)["sign_off"]
        if body.action == "sign":
            if state["signed"]:
                raise HTTPException(status_code=409, detail="This list is already signed off.")
            if not state["medications"]:
                raise HTTPException(status_code=409, detail="There is no medication to sign off.")
            if state["waiting"]:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"{state['waiting']} value(s) still wait for review. "
                        "Confirm or correct them before signing off."
                    ),
                )
            text = f"{state['medications']} medication(s)"
            if state["open_warnings"]:
                text += f", {state['open_warnings']} warning(s) not cleared"
            if state["unconfirmed"]:
                text += f", {state['unconfirmed']} value(s) not confirmed by a reviewer"
        else:
            if not (state["signed"] or state["stale"]):
                raise HTTPException(status_code=409, detail="There is no sign-off to withdraw.")
            text = None
        event = doctor_event(
            case_id,
            user,
            action="sign_off" if body.action == "sign" else "withdraw_sign_off",
            text=text,
            note=body.note or None,
        )
        return {**case_payload(case_id, extraction, stale=stale, user=user), "event": event}

    @app.post("/api/cases/{case_id}/prescriptions")
    def answer_prescription(
        case_id: str, body: PrescriptionBody, user: User = can_answer
    ) -> dict:
        """A doctor confirms or disputes a medication that names them as
        prescriber, or takes the answer back."""

        extraction, stale = load_case(case_id)
        events = read_audit(case_id, reviews=app.state.reviews, limit=100_000)
        row = next(
            (
                item
                for item in prescriptions(extraction, events, user.prescriber_names)
                if item["medication_id"] == body.medication_id
            ),
            None,
        )
        if row is None or not row["mine"]:
            log_access(
                app.state.reviews, action="denied", username=user.username, role=user.role,
                case_id=case_id, detail="not the prescriber",
            )  # fmt: skip
            raise HTTPException(
                status_code=403, detail="This medication does not name you as prescriber."
            )
        note = " ".join(body.note.split())
        if body.action == "dispute" and len(note) < 3:
            raise HTTPException(status_code=422, detail="Say what is wrong with this order.")
        if body.action == "reopen" and row["standing"] == "open":
            raise HTTPException(status_code=409, detail="There is no answer to take back.")
        medication = next(m for m in extraction.medications if m.id == body.medication_id)
        name = medication.medication_name.normalized or medication.medication_name.raw or ""
        event = doctor_event(
            case_id,
            user,
            action=f"{body.action}_prescription",
            key=row["key"],
            text=name,
            note=note or None,
            medication_id=body.medication_id,
            field="prescriber",
        )
        return {**case_payload(case_id, extraction, stale=stale, user=user), "event": event}

    @app.post("/api/cases/{case_id}/orders")
    def write_order(case_id: str, body: OrderBody, user: User = can_write_order) -> dict:
        """A doctor writes a new medication order on this packet.

        The order is checked first. With warnings and without ``confirm`` it
        is not saved: the warnings come back for the doctor to read."""

        extraction, stale = load_case(case_id)
        prescriber = user.prescriber_names[0] if user.prescriber_names else user.name
        try:
            values = clean_values(
                name=body.medication_name,
                dose=body.dose,
                frequency=body.frequency,
                start_date=body.start_date,
                prescriber=prescriber,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        order = build_order(values)
        warnings = order_warnings(extraction, order)
        if warnings and not body.confirm:
            return {"saved": False, "warnings": warnings}
        note = None
        if warnings:
            note = "Written with these warnings shown: " + " ".join(
                item["message"] for item in warnings
            )
        extraction, event = add_order(
            case_id,
            order=order,
            reviewer=user.username,
            signer=_signer(user),
            note=note,
            outputs=app.state.outputs,
            reviews=app.state.reviews,
        )
        # The doctor who typed the order has, by that, said it is theirs.
        doctor_event(
            case_id,
            user,
            action="confirm_prescription",
            key=prescription_key(order),
            text=values["medication_name"][1],
            medication_id=order.id,
            field="prescriber",
        )
        return {
            **case_payload(case_id, extraction, stale=stale, user=user),
            "saved": True,
            "warnings": warnings,
            "medication_id": order.id,
            "event": event.model_dump(mode="json"),
        }

    @app.post("/api/cases/{case_id}/orders/cancel")
    def remove_order(case_id: str, body: CancelOrderBody, user: User = can_write_order) -> dict:
        """A doctor takes an order written in the app off the packet."""

        _check_id(case_id)
        try:
            extraction, event = cancel_order(
                case_id,
                medication_id=body.medication_id,
                reviewer=user.username,
                signer=_signer(user),
                note=body.reason or None,
                outputs=app.state.outputs,
                reviews=app.state.reviews,
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(
                status_code=409,
                detail="Only an order written in the app can be removed. Reload the packet.",
            ) from exc
        return {
            **case_payload(case_id, extraction, stale=False, user=user),
            "event": event.model_dump(mode="json"),
        }

    @app.post("/api/cases/{case_id}/prior-auth")
    def prior_auth(case_id: str, body: PriorAuthBody, user: User = can_prior_auth) -> dict:
        """Prepare a prior authorization request for one medication, or take
        a prepared one back. Nothing is sent to anyone."""

        extraction, stale = load_case(case_id)
        medication = next(
            (item for item in extraction.medications if item.id == body.medication_id), None
        )
        if medication is None:
            raise HTTPException(
                status_code=409,
                detail="This medication is no longer on the packet. Reload the packet.",
            )
        request = None
        if body.action == "prepare":
            held = hold_reasons(medication)
            if held:
                raise HTTPException(
                    status_code=409,
                    detail="A request cannot be prepared yet: " + ". ".join(held) + ".",
                )
            try:
                typed = clean_request(
                    urgency=body.urgency,
                    reason=body.reason,
                    tried=body.tried,
                    diagnosis=body.diagnosis,
                    quantity=body.quantity,
                )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            request = PriorAuth(
                medication_id=medication.id,
                order_key=prescription_key(medication),
                by=user.username,
                by_name=user.name,
                by_role=user.role,
                at=datetime.now(UTC).replace(microsecond=0).isoformat(),
                **typed,
            )
        try:
            extraction, event = set_prior_auth(
                case_id,
                medication_id=medication.id,
                request=request,
                text=log_line(medication, request) if request else log_line(medication, None),
                reviewer=user.username,
                signer=_signer(user),
                outputs=app.state.outputs,
                reviews=app.state.reviews,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {
            **case_payload(case_id, extraction, stale=stale, user=user),
            "event": event.model_dump(mode="json"),
        }

    @app.get("/api/cases/{case_id}/prior-auth/{medication_id}.pdf")
    def prior_auth_download(case_id: str, medication_id: str, user: User = can_view) -> Response:
        """The prepared request for one medication, as a printable page."""

        extraction, stale = load_case(case_id)
        view = case_payload(case_id, extraction, stale=stale, user=user)["prior_auth"]
        item = next((i for i in view["items"] if i["medication_id"] == medication_id), None)
        if item is None or "document" not in item:
            raise HTTPException(
                status_code=409,
                detail=(
                    "There is no current request for this medication. "
                    "Prepare it on the packet first."
                ),
            )
        # A download leaves the screen, so it is logged like a page view.
        log_access(
            app.state.reviews,
            action="export",
            username=user.username,
            role=user.role,
            case_id=case_id,
            detail="prior authorization request",
        )
        name = f"{case_id}-prior-authorization-{file_stem(item['medication_name'])}.pdf"
        return Response(
            content=request_pdf(item["document"]),
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="{name}"',
                "Cache-Control": "private, no-store",
            },
        )

    @app.get("/api/my-prescriptions")
    def my_prescriptions(user: User = can_answer) -> dict:
        """Every medication, on any case, that names this doctor as prescriber."""

        rows = []
        for case in _catalog(app.state.samples, app.state.inbox, app.state.outputs):
            case_id = case["case_id"]
            # A prescription on a patient who is not assigned to this doctor
            # is not listed: the name on an order is not what grants access.
            if not may_see(user, case_id):
                continue
            try:
                extraction, _stale = load_for_review(
                    case_id, outputs=app.state.outputs, reviews=app.state.reviews
                )
            except FileNotFoundError:
                continue
            by_id = {item.id: item for item in extraction.medications}
            # The log is read only for a case that names this doctor.
            named = prescriptions(extraction, [], user.prescriber_names)
            if not any(item["mine"] for item in named):
                continue
            events = read_audit(case_id, reviews=app.state.reviews, limit=100_000)
            for item in prescriptions(extraction, events, user.prescriber_names):
                if item["mine"]:
                    rows.append(
                        prescription_row(
                            extraction,
                            by_id[item["medication_id"]],
                            item,
                            title=case.get("title") or case_id,
                        )
                    )
        log_access(
            app.state.reviews, action="view_prescriptions", username=user.username,
            role=user.role, detail=f"{len(rows)} listed",
        )  # fmt: skip
        return {
            "names": list(user.prescriber_names),
            "open": sum(1 for row in rows if row["standing"] == "open"),
            "prescriptions": rows,
        }

    @app.post("/api/cases/{case_id}/reset")
    def reset(case_id: str, user: User = can_review) -> dict:
        _check_id(case_id)
        try:
            extraction = reset_review(
                case_id,
                reviewer=user.username,
                signer=_signer(user),
                outputs=app.state.outputs,
                reviews=app.state.reviews,
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return case_payload(case_id, extraction, stale=False, user=user)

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
                signer=_signer(user),
            outputs=app.state.outputs,
            reviews=app.state.reviews,
        )
        return case_payload(case_id, extraction, stale=stale, user=user)

    def _send(case_id: str, recipient: str, user: User, send_id: str | None = None) -> dict:
        extraction, stale = load_case(case_id)
        try:
            event = send_case(
                extraction,
                recipient,
                signer=_signer(user),
                prior_auth=case_payload(case_id, extraction, stale=stale, user=user)["prior_auth"],
                send_id=send_id,
                outputs=app.state.outputs,
                reviews=app.state.reviews,
            )
        except SendRefused as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        # What left the app is logged like a download, beside the signed
        # change log entry.
        log_access(
            app.state.reviews,
            action="send" if event.action == "send" else "send_failed",
            username=user.username,
            role=user.role,
            case_id=case_id,
            detail=recipient,
        )
        return {**case_payload(case_id, extraction, stale=stale, user=user), "event": event}

    @app.post("/api/cases/{case_id}/send/{recipient}")
    def send_outward(case_id: str, recipient: str, user: User = can_view) -> dict:
        """Send the ready medications to the records system, the pharmacy or
        the insurer. Refused unless that destination is set up and this role
        may send to it (medextract.outbound)."""

        if recipient not in DESTINATIONS:
            raise HTTPException(status_code=404, detail="Unknown recipient")
        return _send(case_id, recipient, user)

    @app.post("/api/cases/{case_id}/sends/{send_id}/retry")
    def send_again(case_id: str, send_id: str, user: User = can_view) -> dict:
        """Try a message that was not delivered once more."""

        _check_id(case_id)
        events = read_audit(case_id, reviews=app.state.reviews, limit=100_000)
        try:
            recipient = retry_target(events, send_id)
        except SendRefused as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return _send(case_id, recipient, user, send_id)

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
        try:
            load_for_review(case_id, outputs=app.state.outputs, reviews=app.state.reviews)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        log_access(
            app.state.reviews,
            action="copy",
            username=user.username,
            role=user.role,
            case_id=case_id,
            detail=recipient,
        )
        return {"ok": True}

    @app.get("/api/cases/{case_id}/record.{kind}")
    def record_download(case_id: str, kind: str, user: User = can_view) -> Response:
        """The review record: every value, who decided what, and the pages."""

        _check_id(case_id)
        if kind not in {"pdf", "csv", "json"}:
            raise HTTPException(status_code=404, detail="Unknown record format")
        meta = _case_meta(app.state.samples, app.state.inbox, case_id)
        try:
            record = build_record(
                case_id,
                title=meta.get("title") or case_id,
                exported_by=user.username,
                outputs=app.state.outputs,
                reviews=app.state.reviews,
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
            detail="review record",
        )
        if kind == "pdf":
            content, media = record_pdf(record), "application/pdf"
        elif kind == "csv":
            content, media = record_csv(record), "text/csv; charset=utf-8"
        else:
            content, media = json.dumps(record, indent=2) + "\n", "application/json"
        return Response(
            content=content,
            media_type=media,
            headers={
                "Content-Disposition": (
                    f'attachment; filename="{case_id}-review-record.{kind}"'
                ),
                "Cache-Control": "private, no-store",
            },
        )

    dist = (root or repo_root()) / "frontend" / "dist"
    if dist.is_dir():
        app.mount("/", StaticFiles(directory=dist, html=True), name="ui")
    return app


def _signer(user: User) -> Signer:
    return Signer(username=user.username, name=user.name, role=user.role)


def _client_address(request: Request) -> str | None:
    """The network address a request came from.

    Behind the stack's HTTPS proxy the connection comes from the proxy, which
    writes the caller's address in ``X-Forwarded-For``. That header is only
    believed when ``MEDEXTRACT_TRUST_FORWARDED=1`` says a proxy is in front,
    because without one anybody can send it. The last entry is the one the
    nearest proxy wrote.
    """

    if os.environ.get("MEDEXTRACT_TRUST_FORWARDED", "") == "1":
        forwarded = request.headers.get("x-forwarded-for", "")
        last = forwarded.split(",")[-1].strip()
        if last:
            return last[:64]
    return request.client.host[:64] if request.client else None


def _check_id(case_id: str) -> None:
    if not _CASE_ID.match(case_id):
        raise HTTPException(status_code=400, detail="Invalid case id")


def _cached_png(path: str, page_number: int, mtime: float) -> bytes:
    return _png_cache(path, page_number, mtime)


def _png_cache(path: str, page_number: int, mtime: float) -> bytes:
    del mtime
    return render_page_png(Path(path), page_number, zoom=_PAGE_ZOOM)


def _cached_ocr_rects(case_id: str, page: int, query: str, outputs: Path) -> list[dict]:
    path = outputs / case_id / "ocr_boxes.json"
    if not path.is_file():
        return []
    payload = json.loads(read_text(path))
    words = (payload.get("pages") or {}).get(str(page)) or []
    return match_word_boxes(words, query)


def _machine_extraction(case_id: str, outputs: Path) -> Extraction | None:
    """The extraction as the pipeline wrote it, before any reviewer change."""

    path = outputs / case_id / "extraction.json"
    if not path.is_file():
        return None
    return _machine_cache(str(path), path.stat().st_mtime)


@lru_cache(maxsize=32)
def _machine_cache(path: str, mtime: float) -> Extraction:
    del mtime
    return Extraction.model_validate_json(read_text(Path(path)))


def _manifest(samples: Path) -> list[dict]:
    path = samples / "manifest.json"
    if not path.is_file():
        return [
            {"case_id": pdf.stem, "file": pdf.name, "title": pdf.stem, "summary": ""}
            for pdf in sorted(samples.glob("*.pdf"))
        ]
    data = json.loads(path.read_text(encoding="utf-8"))
    return list(data["cases"] if isinstance(data, dict) else data)


def _scan_upload(reviews: Path, user: User, case_id: str, chunks: list[bytes]) -> None:
    """Refuse an upload the virus scanner matched, or could not scan while it is on."""

    if not chunks or not scan.enabled():
        return
    try:
        scan.check(b"".join(chunks))
    except scan.Infected as exc:
        log_access(
            reviews, action="upload_stopped_by_scan", username=user.username, role=user.role,
            case_id=case_id, detail=exc.signature,
        )  # fmt: skip
        raise HTTPException(
            status_code=422,
            detail="The virus scanner stopped this file. It was not stored. "
            "Tell whoever sent it, and your administrator.",
        ) from exc
    except scan.ScannerDown as exc:
        log_access(
            reviews, action="upload_not_scanned", username=user.username, role=user.role,
            case_id=case_id, detail=exc.why[:120],
        )  # fmt: skip
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def _slug(name: str) -> str:
    try:
        return case_id_for(Path(f"{name}.x"))
    except ValueError:
        return ""


# The name each uploaded file arrived with, by inbox folder and case id. A
# name is written once, before its file, and never changed, so it is read
# (and decrypted) once here and not for every case on every request.
_UPLOAD_NAMES: dict[tuple[str, str], str] = {}
_UPLOAD_NAMES_MAX = 50_000


def _upload_name(inbox: Path, case_id: str) -> str | None:
    key = (str(inbox), case_id)
    name = _UPLOAD_NAMES.get(key)
    if name is None:
        name = uploads.read_name(inbox, case_id)
        if name is not None:
            if len(_UPLOAD_NAMES) >= _UPLOAD_NAMES_MAX:
                _UPLOAD_NAMES.clear()
            _UPLOAD_NAMES[key] = name
    return name


def _inbox_cases(inbox: Path, taken: set[str]) -> list[dict]:
    """Files dropped into the inbox, as cases. A sample case id always wins."""

    try:
        names = sorted(os.listdir(inbox))
    except (FileNotFoundError, NotADirectoryError):
        return []
    cases = []
    for file_name in names:
        pdf = Path(file_name)
        if file_name.startswith(".") or pdf.suffix.lower() not in INPUT_SUFFIXES:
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
                "file": file_name,
                "title": Path(_upload_name(inbox, case_id) or file_name).stem,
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
        raise HTTPException(status_code=404, detail="Source file not found")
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


_CODE_STAMP = listline.code_stamp()
# Seconds the background pass rests after working out one case's line again.
_WARM_REST = 1.0

app = create_app()
