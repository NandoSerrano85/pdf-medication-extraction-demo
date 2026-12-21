"""Send a case's settled medications outward: to a records system, a pharmacy
or an insurer.

The hand-off screen (``medextract.handoff``) shows what would go to each
recipient. This module is the step after it: it puts that same list in a
format other systems accept and posts it to an address the owner configured.

**Off by default.** A recipient has no destination until its address is set
in the server's settings::

    MEDEXTRACT_SEND_RECORDS_URL     the records system
    MEDEXTRACT_SEND_PHARMACY_URL    the pharmacy
    MEDEXTRACT_SEND_INSURANCE_URL   the insurer

each with an optional ``..._TOKEN`` sent as a bearer token. With none set,
nothing can leave the app and the screen says so. An address must be
``https://``; plain ``http://`` is taken only for this machine, for the test
receiver in ``scripts/test_receiver.py``.

**The format** is a FHIR R4 transaction bundle: one Patient and one
MedicationStatement (records system) or MedicationRequest (pharmacy,
insurer) per medication that is ready for that recipient. Only ready
medications go. What is held back on the hand-off screen is held back here.
Each resource carries an identifier made from the packet and the medication,
and is written with a conditional update, so sending the same list twice
changes nothing at the other end and a corrected value replaces the old one.
Every resource is tagged as test data (``HTEST``): every packet in this demo
is made up.

**What this is not.** It proves the path, not a partnership. A real records
system needs an account and an app registration with that vendor, and a real
pharmacy takes prescriptions as NCPDP SCRIPT through a certified network,
not as FHIR. Medications are sent as written text, without drug codes.
Each real connection needs its own sign-up and agreement.

**The send log is the change log.** Each try, sent or not, is one signed
entry on the case (``send`` or ``send_failed``): who pressed the button,
which recipient, how many medications, the host, and a fingerprint of what
was sent. The message itself is never stored a second time. A failed try
can be tried again; the list is rebuilt from the case as it stands then.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from medextract.facts import case_facts
from medextract.handoff import RECIPIENTS, _packet
from medextract.models import AuditEvent, Extraction
from medextract.normalize import normalize_date
from medextract.review import read_audit, record_event
from medextract.signing import Signer

FORMAT = "FHIR R4"
_TIMEOUT = 10.0
# Tries per press of the button. A second quick try covers a dropped
# connection; anything longer is a person's decision to try again.
_TRIES = 2
_RETRY_STATUS = {502, 503, 504}
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_NAMESPACE = uuid.UUID("5e3f6a2c-7a0b-4f0e-9c56-2d1b8f4a9e10")
_TEST_TAG = {
    "system": "http://terminology.hl7.org/CodeSystem/v3-ActReason",
    "code": "HTEST",
    "display": "test health data",
}

# The records system gets the whole settled list. It is not one of the two
# lists on the hand-off screen, so its fields are set here.
_RECORDS_SPEC: dict[str, Any] = {
    "label": "Records system",
    "purpose": "For the patient's chart: the medication list as settled here.",
    "fields": ("medication_name", "dose", "frequency", "start_date", "prescriber"),
    "required": ("medication_name", "dose", "frequency"),
    "cite_page": True,
    "facts": ("Patient", "Record number", "Date of birth"),
    "rule_types": (),
    "left_out": (),
}

# ``roles`` are who may press Send for that recipient. An order to a pharmacy
# is a prescriber's act, so only a doctor sends it.
DESTINATIONS: dict[str, dict[str, Any]] = {
    "records": {
        "label": "Records system",
        "env": "RECORDS",
        "resource": "MedicationStatement",
        "roles": frozenset({"clinician", "doctor"}),
        "who": "A clinical reviewer or a doctor",
    },
    "pharmacy": {
        "label": "Pharmacy",
        "env": "PHARMACY",
        "resource": "MedicationRequest",
        "roles": frozenset({"doctor"}),
        "who": "A doctor",
    },
    "insurance": {
        "label": "Insurance",
        "env": "INSURANCE",
        "resource": "MedicationRequest",
        "roles": frozenset({"adjuster", "clinician", "doctor"}),
        "who": "An adjuster, a clinical reviewer or a doctor",
    },
}


class SendRefused(Exception):
    """Sending was not tried, and why, in words for the screen."""


@dataclass(frozen=True)
class Destination:
    url: str
    host: str
    token: str | None = None


def destination(recipient: str) -> tuple[Destination | None, str | None]:
    """Where this recipient's messages go, or why they cannot go there.

    ``(None, None)`` means no address is set: sending is off.
    """

    name = DESTINATIONS[recipient]["env"]
    url = os.environ.get(f"MEDEXTRACT_SEND_{name}_URL", "").strip()
    if not url:
        return None, None
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        port = parts.port
    except ValueError:
        return None, "The address in the server's settings cannot be read."
    if parts.username or parts.password:
        return None, "The address in the server's settings must not hold a name or password."
    if parts.scheme == "http" and host in _LOCAL_HOSTS:
        pass
    elif parts.scheme != "https" or not host:
        return None, "The address in the server's settings must start with https://."
    shown = host if port is None else f"{host}:{port}"
    token = os.environ.get(f"MEDEXTRACT_SEND_{name}_TOKEN", "").strip() or None
    return Destination(url=url, host=shown, token=token), None


def packet_for(
    recipient: str, extraction: Extraction, handoff: dict[str, Any] | None = None
) -> dict[str, Any]:
    """What is ready and what is held back for one recipient."""

    for item in (handoff or {}).get("recipients", []):
        if item["id"] == recipient:
            return item
    spec = _RECORDS_SPEC if recipient == "records" else RECIPIENTS[recipient]
    return _packet(
        recipient, extraction, {"rules": [], "findings": []}, case_facts(extraction), spec
    )


def sending_on(recipient: str) -> bool:
    """A usable address is set for this recipient."""

    return destination(recipient)[0] is not None


def requests_for(recipient: str, prior_auth: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The prior authorization requests that may go: the insurer's only, and
    only those that are current with nothing waiting for review."""

    if recipient != "insurance" or not prior_auth:
        return []
    return [item for item in prior_auth.get("items", []) if item.get("document")]


def build_bundle(
    recipient: str,
    extraction: Extraction,
    packet: dict[str, Any],
    requests: list[dict[str, Any]] | None = None,
) -> dict:
    """The ready medications of one packet as a FHIR R4 transaction bundle,
    with the insurer's prepared prior authorization requests."""

    case_id = extraction.case_id
    written = {item.medication_id for item in extraction.written_orders}
    resource = DESTINATIONS[recipient]["resource"]
    facts = {fact["label"]: fact["value"] for fact in packet["facts"]}
    patient_url = _urn("patient", case_id)
    patient: dict[str, Any] = {
        "resourceType": "Patient",
        "meta": {"tag": [_TEST_TAG]},
        "identifier": [{"system": "urn:medextract:packet", "value": case_id}],
    }
    match = f"urn:medextract:packet|{case_id}"
    if facts.get("Record number"):
        # The number the sender's own documents use for this patient comes
        # first, so the receiver matches on it rather than making a second
        # patient for the next packet.
        patient["identifier"].insert(
            0, {"system": "urn:medextract:record-number", "value": facts["Record number"]}
        )
        match = f"urn:medextract:record-number|{facts['Record number']}"
    if facts.get("Patient"):
        patient["name"] = [{"text": facts["Patient"]}]
    birth = normalize_date(facts.get("Date of birth"))
    if birth:
        patient["birthDate"] = birth
    entries = [
        {
            "fullUrl": patient_url,
            "resource": patient,
            "request": {"method": "POST", "url": "Patient", "ifNoneExist": f"identifier={match}"},
        }
    ]
    for item in packet["ready"]:
        values = item["values"]
        identifier = f"{case_id}/{item['medication_id']}"
        body: dict[str, Any] = {
            "resourceType": resource,
            "meta": {"tag": [_TEST_TAG]},
            "identifier": [{"system": "urn:medextract:medication", "value": identifier}],
            "status": "active",
            "medicationCodeableConcept": {"text": values["medication_name"]},
            "subject": {"reference": patient_url},
        }
        dosage = {"text": " ".join(part for part in (values["dose"], values["frequency"]) if part)}
        # Only a full calendar date goes in a date field. Anything else that
        # was written stays readable in the note.
        started = values.get("start_date")
        start = started if started and _ISO_DATE.match(started) else None
        notes = []
        if started and not start:
            notes.append(f"Start date as written: {started}.")
        if item.get("page"):
            notes.append(f"Read from page {item['page']} of the source document.")
        if resource == "MedicationRequest":
            # ``reported``: taken from a document. An order a doctor wrote
            # in the app is the original, so it is not marked reported.
            body["intent"] = "order"
            body["reportedBoolean"] = item["medication_id"] not in written
            body["dosageInstruction"] = [dosage]
            if values.get("prescriber"):
                body["requester"] = {"display": values["prescriber"]}
            if start:
                dosage["timing"] = {"repeat": {"boundsPeriod": {"start": start}}}
        else:
            body["dosage"] = [dosage]
            if start:
                body["effectivePeriod"] = {"start": start}
            if values.get("prescriber"):
                notes.append(f"Prescriber as written: {values['prescriber']}.")
        if notes:
            body["note"] = [{"text": " ".join(notes)}]
        entries.append(
            {
                "fullUrl": _urn("medication", identifier),
                "resource": body,
                "request": {
                    "method": "PUT",
                    "url": f"{resource}?identifier=urn:medextract:medication|{identifier}",
                },
            }
        )
    sent = {item["medication_id"] for item in packet["ready"]}
    for request in requests or []:
        entries.append(_claim_entry(case_id, request, patient_url, sent))
    return {"resourceType": "Bundle", "type": "transaction", "entry": entries}


def _claim_entry(
    case_id: str, item: dict[str, Any], patient_url: str, sent: set[str]
) -> dict[str, Any]:
    """One prepared prior authorization request as a FHIR Claim.

    It follows the shape insurers take such requests in (a Claim with
    ``use: preauthorization``), filled from the same lines as the request
    document. It is not checked against any insurer's own profile.
    """

    lines = {
        line["label"]: line["value"]
        for section in item["document"]["sections"]
        for line in section["lines"]
    }
    identifier = f"{case_id}/{item['medication_id']}"
    order = " ".join(
        lines[label] for label in ("Medication", "Dose", "Frequency") if lines.get(label)
    )
    insurer = lines.get("Insurer") or "Not on the packet"
    coverage = insurer
    if lines.get("Claim number") and lines["Claim number"] != "Not on the packet":
        coverage += f", claim {lines['Claim number']}"
    claim: dict[str, Any] = {
        "resourceType": "Claim",
        "meta": {"tag": [_TEST_TAG]},
        "identifier": [{"system": "urn:medextract:prior-auth", "value": identifier}],
        "status": "active",
        "type": {
            "coding": [
                {"system": "http://terminology.hl7.org/CodeSystem/claim-type", "code": "pharmacy"}
            ]
        },
        "use": "preauthorization",
        "patient": {"reference": patient_url},
        "created": item["request"]["at"],
        "insurer": {"display": insurer},
        "provider": {"display": lines.get("Prescriber") or item["request"]["name"]},
        "priority": {
            "coding": [
                {
                    "system": "http://terminology.hl7.org/CodeSystem/processpriority",
                    "code": "stat" if item["request"]["urgency"] == "urgent" else "normal",
                }
            ]
        },
        "insurance": [{"sequence": 1, "focal": True, "coverage": {"display": coverage}}],
        "item": [{"sequence": 1, "productOrService": {"text": order}}],
        "supportingInfo": [
            {"sequence": index, "category": {"text": label}, "valueString": lines[label]}
            for index, label in enumerate(
                (
                    label
                    for label in (
                        "Diagnosis",
                        "Why this medication is needed",
                        "Tried before",
                        "Quantity and supply",
                        "Prepared by",
                    )
                    if lines.get(label)
                ),
                start=1,
            )
        ],
    }
    if item["medication_id"] in sent:
        claim["prescription"] = {"reference": _urn("medication", identifier)}
    return {
        "fullUrl": _urn("prior-auth", identifier),
        "resource": claim,
        "request": {
            "method": "PUT",
            "url": f"Claim?identifier=urn:medextract:prior-auth|{identifier}",
        },
    }


def _what(count: int, requests: int) -> str:
    text = f"{count} medication{'' if count == 1 else 's'}"
    if requests:
        text += f" and {requests} prior authorization request{'' if requests == 1 else 's'}"
    return text


def fingerprint(bundle: dict) -> str:
    """A short fingerprint of a message, to tell whether a list changed."""

    text = json.dumps(bundle, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def send_case(
    extraction: Extraction,
    recipient: str,
    *,
    signer: Signer,
    prior_auth: dict[str, Any] | None = None,
    send_id: str | None = None,
    outputs: Path | None = None,
    reviews: Path | None = None,
    transport: httpx.BaseTransport | None = None,
) -> AuditEvent:
    """Send the ready medications to one recipient and log the try.

    ``prior_auth`` is the case's prior authorization view; its current
    requests go with the insurer's list.

    Returns the signed change log entry: ``send`` when the other side took
    the message, ``send_failed`` when it did not. Raises ``SendRefused`` when
    nothing was tried.
    """

    if recipient not in DESTINATIONS:
        raise SendRefused("Unknown recipient.")
    spec = DESTINATIONS[recipient]
    label = spec["label"].lower()
    if signer.role not in spec["roles"]:
        raise SendRefused(f"{spec['who']} sends to the {label}.")
    target, problem = destination(recipient)
    if target is None:
        raise SendRefused(problem or f"Sending to the {label} is turned off.")
    packet = packet_for(recipient, extraction)
    if not packet["ready"]:
        raise SendRefused(f"No medication is ready for the {label} yet.")
    requests = requests_for(recipient, prior_auth)
    bundle = build_bundle(recipient, extraction, packet, requests)
    ok, detail = _post(target, bundle, transport)
    return record_event(
        extraction.case_id,
        action="send" if ok else "send_failed",
        reviewer=signer.username,
        signer=signer,
        key=f"send:{recipient}:{send_id or uuid.uuid4().hex[:12]}:{fingerprint(bundle)}",
        text=f"{_what(len(packet['ready']), len(requests))} to {target.host}",
        note=detail,
        outputs=outputs,
        reviews=reviews,
    )


def sends(events: list[AuditEvent]) -> list[dict[str, Any]]:
    """The send log of one case, newest first, one row per message.

    A message that was tried again is one row, with how often it was tried
    and how the newest try ended.
    """

    rows: dict[str, dict[str, Any]] = {}
    for order, event in enumerate(events):
        if event.action not in {"send", "send_failed"} or not event.check_key:
            continue
        _kind, recipient, send_id, sent_as = (event.check_key.split(":") + [""] * 3)[:4]
        if recipient not in DESTINATIONS:
            continue
        row = rows.setdefault(send_id, {"id": send_id, "recipient": recipient, "tries": 0})
        row.update(
            {
                "label": DESTINATIONS[recipient]["label"],
                "tries": row["tries"] + 1,
                "status": "sent" if event.action == "send" else "failed",
                "what": event.new_value or "",
                "detail": event.note or "",
                "fingerprint": sent_as,
                "at": event.ts,
                "order": order,
                "by": event.signer_name or event.reviewer,
                "role": event.signer_role,
            }
        )
    # By place in the log, not by the clock: two tries can share a second.
    newest = sorted(rows.values(), key=lambda row: row.pop("order"), reverse=True)
    return newest


def outbound_view(
    extraction: Extraction,
    events: list[AuditEvent],
    *,
    handoff: dict[str, Any] | None = None,
    prior_auth: dict[str, Any] | None = None,
    role: str | None = None,
) -> dict[str, Any]:
    """Everything the screen shows about sending one case."""

    log = sends(events)
    destinations = []
    for key, spec in DESTINATIONS.items():
        target, problem = destination(key)
        packet = packet_for(key, extraction, handoff)
        label = spec["label"].lower()
        last = next((row for row in log if row["recipient"] == key), None)
        sent = next(
            (row for row in log if row["recipient"] == key and row["status"] == "sent"), None
        )
        why_not = None
        if target is None:
            why_not = problem or (
                f"Sending to the {label} is turned off. An admin turns it on in the "
                "server's settings."
            )
        elif role not in spec["roles"]:
            why_not = f"{spec['who']} sends to the {label}."
        elif not packet["ready"]:
            why_not = f"No medication is ready for the {label} yet."
        requests = requests_for(key, prior_auth)
        current = (
            fingerprint(build_bundle(key, extraction, packet, requests))
            if target is not None and packet["ready"]
            else None
        )
        destinations.append(
            {
                "id": key,
                "label": spec["label"],
                "on": target is not None,
                "host": target.host if target else None,
                "format": FORMAT,
                "ready": len(packet["ready"]),
                "held": len(packet["held"]),
                "requests": len(requests),
                "can_send": why_not is None,
                "why_not": why_not,
                "last": last,
                # The list as it stands is what the other side already has.
                "up_to_date": bool(sent and current and sent["fingerprint"] == current),
            }
        )
    return {
        "on": any(item["on"] for item in destinations),
        "destinations": destinations,
        "sends": log,
    }


def retry_target(events: list[AuditEvent], send_id: str) -> str:
    """The recipient of a failed message that may be tried again."""

    for row in sends(events):
        if row["id"] == send_id:
            if row["status"] != "failed":
                raise SendRefused("This message was already sent.")
            return row["recipient"]
    raise SendRefused("This message is not in the send log.")


def read_sends(case_id: str, *, reviews: Path | None = None) -> list[dict[str, Any]]:
    return sends(read_audit(case_id, reviews=reviews, limit=100_000))


def _post(
    target: Destination, bundle: dict, transport: httpx.BaseTransport | None
) -> tuple[bool, str]:
    """Post the bundle. Returns whether it was taken and one line on how it went."""

    headers = {"Content-Type": "application/fhir+json", "Accept": "application/fhir+json"}
    if target.token:
        headers["Authorization"] = f"Bearer {target.token}"
    detail = "No answer."
    # ``trust_env=False``: the message goes straight to the address in the
    # settings, never through a proxy named somewhere else in the environment.
    with httpx.Client(
        timeout=_TIMEOUT, follow_redirects=False, transport=transport, trust_env=False
    ) as client:
        for attempt in range(_TRIES):
            if attempt:
                time.sleep(0.5)
            try:
                response = client.post(target.url, json=bundle, headers=headers)
            except httpx.TimeoutException:
                detail = f"No answer within {int(_TIMEOUT)} seconds."
                continue
            except httpx.HTTPError as exc:
                detail = f"Could not connect ({type(exc).__name__})."
                continue
            if 200 <= response.status_code < 300:
                return True, f"Accepted (answer {response.status_code})."
            detail = _refusal(response)
            if response.status_code not in _RETRY_STATUS:
                break
    return False, detail


def _refusal(response: httpx.Response) -> str:
    """Why the other side said no, kept short. Its words are shown as text only."""

    if 300 <= response.status_code < 400:
        return f"Answer {response.status_code}: the address points somewhere else."
    if response.status_code in {401, 403}:
        return f"Answer {response.status_code}: the destination did not accept the sign-in."
    reason = ""
    try:
        issues = response.json().get("issue", [])
        reason = str(issues[0].get("diagnostics") or issues[0].get("details", {}).get("text", ""))
    except (ValueError, AttributeError, IndexError, TypeError):
        reason = ""
    reason = " ".join("".join(ch for ch in reason if ch.isprintable()).split())[:200]
    return f"Answer {response.status_code}" + (f": {reason}" if reason else ".")


def _urn(kind: str, value: str) -> str:
    return f"urn:uuid:{uuid.uuid5(_NAMESPACE, f'{kind}/{value}')}"
