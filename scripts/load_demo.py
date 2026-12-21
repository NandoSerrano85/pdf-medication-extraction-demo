"""Upload a folder of made-up patient files to a running review app.

For filling the hosted demo. Only made-up or acted files may go there: it has
no agreement that would allow a patient record. The password is read from
``MEDEXTRACT_LOAD_PASSWORD`` and never printed::

    MEDEXTRACT_LOAD_PASSWORD=... python scripts/load_demo.py \\
        --url https://example.up.railway.app --user loader folder [folder ...]

Files whose name is already a case title on the server are skipped, so the
script can be stopped and run again.

Each file is stored and the server answers at once; it reads the files
afterwards, one at a time. The script keeps only a few files waiting ahead of
the reader (``--ahead``), so it goes at the server's pace and the people
using the demo are not held up. A server that stops keeps what it has stored
and carries on when it starts again.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote


def _call(url: str, *, data: bytes | None = None, headers=None):
    request = urllib.request.Request(url, data=data, headers=headers or {})
    with urllib.request.urlopen(request, timeout=120) as answer:
        return answer.headers, json.loads(answer.read() or b"{}")


def _wait_for_room(base: str, session: dict, ahead: int) -> None:
    """Hold back until fewer than ``ahead`` files are waiting to be read."""

    while True:
        _, waiting = _call(f"{base}/api/inbox", headers=session)
        count = waiting.get("reading")
        if count is None:
            # An older server sends rows only.
            count = sum(1 for row in waiting.get("uploads", []) if row.get("status") == "reading")
        if count < max(1, ahead):
            return
        time.sleep(1.0)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folders", nargs="+", type=Path)
    parser.add_argument("--url", required=True)
    parser.add_argument("--user", default="loader")
    parser.add_argument("--limit", type=int, default=0, help="stop after this many uploads")
    parser.add_argument("--pause", type=float, default=0.0, help="seconds between uploads")
    parser.add_argument(
        "--ahead", type=int, default=10, help="files to keep waiting ahead of the reader"
    )
    args = parser.parse_args(argv)
    password = os.environ.get("MEDEXTRACT_LOAD_PASSWORD")
    if not password:
        print("error: set MEDEXTRACT_LOAD_PASSWORD", file=sys.stderr)
        return 2
    base = args.url.rstrip("/")
    body = json.dumps({"username": args.user, "password": password}).encode()
    answered, _ = _call(
        f"{base}/api/login", data=body, headers={"Content-Type": "application/json"}
    )
    # The session cookie is sent back by hand, so the script also works
    # against a local copy served over plain HTTP.
    session = {"Cookie": "; ".join(c.split(";")[0] for c in answered.get_all("Set-Cookie", []))}
    _, listing = _call(f"{base}/api/cases", headers=session)
    cases = listing.get("cases", listing) if isinstance(listing, dict) else listing
    have = {str(case.get("title") or "") for case in cases}
    files = sorted(
        path for folder in args.folders for path in folder.iterdir() if path.suffix == ".pdf"
    )
    sent = skipped = failed = 0
    for path in files:
        if path.name in have or path.stem in have:
            skipped += 1
            continue
        if args.limit and sent >= args.limit:
            break
        headers = {"Content-Type": "application/pdf", "X-File-Name": quote(path.name), **session}
        try:
            _wait_for_room(base, session, args.ahead)
            _call(f"{base}/api/inbox?background=1", data=path.read_bytes(), headers=headers)
            sent += 1
        except urllib.error.HTTPError as error:
            if error.code == 409:
                # Already there under this name.
                skipped += 1
                continue
            failed += 1
            print(f"refused ({error.code}): {path.name}", file=sys.stderr)
            if error.code in (401, 403, 429, 507):
                break
        if sent % 50 == 0 and sent:
            print(f"{sent} uploaded, {skipped} already there, {failed} refused", flush=True)
        time.sleep(args.pause)
    print(f"done: {sent} uploaded, {skipped} already there, {failed} refused of {len(files)}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
