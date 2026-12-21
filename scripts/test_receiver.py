"""A stand-in for a records system or pharmacy, for trying the outbound path.

It listens on this machine only and takes the FHIR R4 transaction bundles
that ``medextract.outbound`` sends. It checks each bundle the way a real
server would refuse a bad one, keeps what it accepted in memory, and answers
with a transaction response. Nothing is written to disk and nothing leaves
this machine.

    python scripts/test_receiver.py --port 8765 --token practice-token

then start the review app with::

    MEDEXTRACT_SEND_RECORDS_URL=http://127.0.0.1:8765/fhir
    MEDEXTRACT_SEND_RECORDS_TOKEN=practice-token

``--fail-first N`` answers the first N posts with "503 try later", to show
a failed send and the retry. ``GET /received`` lists what was accepted.

It is not a full FHIR server: it knows Patient, MedicationStatement,
MedicationRequest and Claim, conditional create and conditional update by identifier,
and nothing else.
"""

from __future__ import annotations

import argparse
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

_DATE = re.compile(r"^\d{4}(-\d{2}(-\d{2})?)?$")
_KNOWN = {"Patient", "MedicationStatement", "MedicationRequest", "Claim"}


def problems(bundle: Any) -> list[str]:
    """Everything wrong with a bundle. Empty means it is accepted."""

    if not isinstance(bundle, dict) or bundle.get("resourceType") != "Bundle":
        return ["The body is not a Bundle."]
    if bundle.get("type") != "transaction":
        return ["Bundle.type must be transaction."]
    entries = bundle.get("entry")
    if not isinstance(entries, list) or not entries:
        return ["The bundle has no entries."]
    found: list[str] = []
    urls = {entry.get("fullUrl") for entry in entries if isinstance(entry, dict)}
    for index, entry in enumerate(entries):
        where = f"entry[{index}]"
        resource = entry.get("resource") if isinstance(entry, dict) else None
        request = entry.get("request") if isinstance(entry, dict) else None
        if not isinstance(resource, dict) or not isinstance(request, dict):
            found.append(f"{where} needs a resource and a request.")
            continue
        kind = resource.get("resourceType")
        if kind not in _KNOWN:
            found.append(f"{where}: {kind} is not taken here.")
            continue
        method, url = request.get("method"), str(request.get("url") or "")
        if method == "POST" and url != kind:
            found.append(f"{where}: POST must go to {kind}.")
        elif method == "PUT" and not url.startswith(f"{kind}?identifier="):
            found.append(f"{where}: PUT must name {kind} by identifier.")
        elif method not in {"POST", "PUT"}:
            found.append(f"{where}: only POST and PUT are taken.")
        if not resource.get("identifier"):
            found.append(f"{where}: {kind} needs an identifier.")
        if kind == "Patient":
            birth = resource.get("birthDate")
            if birth is not None and not _DATE.match(str(birth)):
                found.append(f"{where}: birthDate is not a date.")
            continue
        if kind == "Claim":
            for field in ("status", "type", "use", "patient", "created", "provider", "priority"):
                if not resource.get(field):
                    found.append(f"{where}: Claim.{field} is required.")
            if not resource.get("insurance"):
                found.append(f"{where}: Claim.insurance is required.")
            for name in ("patient", "prescription"):
                target = (resource.get(name) or {}).get("reference")
                if target and str(target).startswith("urn:uuid:") and target not in urls:
                    found.append(f"{where}: {name} points at nothing in the bundle.")
            continue
        if not (resource.get("medicationCodeableConcept") or {}).get("text"):
            found.append(f"{where}: the medication is not named.")
        if not resource.get("status"):
            found.append(f"{where}: status is required.")
        if kind == "MedicationRequest" and not resource.get("intent"):
            found.append(f"{where}: intent is required.")
        subject = (resource.get("subject") or {}).get("reference")
        if not subject:
            found.append(f"{where}: subject is required.")
        elif str(subject).startswith("urn:uuid:") and subject not in urls:
            found.append(f"{where}: subject points at nothing in the bundle.")
        start = (resource.get("effectivePeriod") or {}).get("start")
        if start is not None and not _DATE.match(str(start)):
            found.append(f"{where}: effectivePeriod.start is not a date.")
    return found


class Receiver:
    """What the stand-in has accepted, by resource type and identifier."""

    def __init__(self, *, token: str | None = None, fail_first: int = 0) -> None:
        self.token = token
        self.fail_first = fail_first
        self.posts = 0
        self.stored: dict[str, dict[str, dict]] = {kind: {} for kind in _KNOWN}
        self.lock = threading.Lock()

    def take(self, bundle: dict) -> dict:
        """Store an accepted bundle and build the transaction response."""

        results = []
        with self.lock:
            for entry in bundle["entry"]:
                resource, request = entry["resource"], entry["request"]
                kind = resource["resourceType"]
                if request["method"] == "POST":
                    key = str(request.get("ifNoneExist") or "").removeprefix("identifier=")
                    key = key or _first_identifier(resource)
                    if key in self.stored[kind]:
                        results.append("200 OK")
                        continue
                    self.stored[kind][key] = resource
                    results.append("201 Created")
                else:
                    key = request["url"].split("?identifier=", 1)[1]
                    results.append("200 OK" if key in self.stored[kind] else "201 Created")
                    self.stored[kind][key] = resource
        return {
            "resourceType": "Bundle",
            "type": "transaction-response",
            "entry": [{"response": {"status": status}} for status in results],
        }

    def counts(self) -> dict[str, int]:
        with self.lock:
            return {kind: len(items) for kind, items in sorted(self.stored.items())}


def _first_identifier(resource: dict) -> str:
    first = resource["identifier"][0]
    return f"{first.get('system', '')}|{first.get('value', '')}"


def _outcome(text: str) -> dict:
    return {
        "resourceType": "OperationOutcome",
        "issue": [{"severity": "error", "code": "invalid", "diagnostics": text}],
    }


def handler_for(receiver: Receiver) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: object) -> None:  # keep test output quiet
            pass

        def _answer(self, status: int, body: dict) -> None:
            data = json.dumps(body).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/fhir+json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802 - the name http.server calls
            if self.path.rstrip("/").endswith("/received"):
                self._answer(200, {"posts": receiver.posts, "stored": receiver.counts()})
            else:
                self._answer(404, _outcome("Nothing here."))

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(min(length, 5 * 1024 * 1024))
            with receiver.lock:
                receiver.posts += 1
                failing = receiver.posts <= receiver.fail_first
            if receiver.token and self.headers.get("Authorization") != f"Bearer {receiver.token}":
                self._answer(401, _outcome("The token is missing or wrong."))
                return
            if failing:
                self._answer(503, _outcome("Busy. Try again later."))
                return
            try:
                bundle = json.loads(raw)
            except ValueError:
                self._answer(400, _outcome("The body is not JSON."))
                return
            found = problems(bundle)
            if found:
                self._answer(422, _outcome(" ".join(found)))
                return
            self._answer(200, receiver.take(bundle))

    return Handler


def start(receiver: Receiver, port: int = 0) -> ThreadingHTTPServer:
    """Listen on this machine only. ``port=0`` picks a free one."""

    server = ThreadingHTTPServer(("127.0.0.1", port), handler_for(receiver))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--token", default=None)
    parser.add_argument("--fail-first", type=int, default=0)
    args = parser.parse_args()
    receiver = Receiver(token=args.token, fail_first=args.fail_first)
    server = start(receiver, args.port)
    print(f"Test receiver on http://127.0.0.1:{server.server_address[1]}/fhir (Ctrl+C stops it)")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        server.shutdown()


if __name__ == "__main__":
    main()
