"""Load test: add many files at once and time the screens while they are read.

Starts its own copy of the server the way the hosted demo runs (one reader
process, encrypted storage, sign-in), in a temporary folder, held to the
number of processor cores given by ``--cpus``. It then sends ``--uploads``
files, ``--at-once`` at a time, and while the server works through them it
acts as a person using the screen: it opens the case list, a case, and its
own account every half second and times each answer.

It passes when every file became a case, nothing answered with an error, and
the screens stayed quick (``--list-limit`` seconds for 95 in 100 case list
loads). The result is printed and written to ``reports/load_test.md`` and
``.json``::

    python scripts/load_test.py --uploads 3000 --at-once 8 --cpus 1

The files are the made-up sample packets, sent again under new names. Use
``--url`` with ``MEDEXTRACT_LOAD_PASSWORD`` to aim at a server that is
already running; the files then stay on it.
"""

from __future__ import annotations

import argparse
import itertools
import json
import os
import secrets
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
SCREENS = ("case list", "one case", "my account", "waiting files")


def _call(url: str, *, data: bytes | None = None, headers=None, timeout: float = 300):
    request = urllib.request.Request(url, data=data, headers=headers or {})
    with urllib.request.urlopen(request, timeout=timeout) as answer:
        return answer.headers, answer.read()


def _sign_in(base: str, user: str, password: str) -> dict:
    body = json.dumps({"username": user, "password": password}).encode()
    # The hosted server expects HTTPS to end in front of it.
    proto = {"X-Forwarded-Proto": "https"}
    answered, _ = _call(
        f"{base}/api/login", data=body, headers={"Content-Type": "application/json", **proto}
    )
    cookie = "; ".join(c.split(";")[0] for c in answered.get_all("Set-Cookie", []))
    return {"Cookie": cookie, "Accept-Encoding": "gzip", **proto}


def _start_server(data: Path, port: int, cpus: int, passwords: dict[str, str]):
    env = {
        **os.environ,
        "MEDEXTRACT_HOSTED_DATA": str(data),
        "PORT": str(port),
        "MEDEXTRACT_APP_UID": str(os.getuid()),
        **{f"MEDEXTRACT_PASSWORD_{name.upper()}": value for name, value in passwords.items()},
    }
    command = [sys.executable, "-m", "medextract.hosted"]
    if cpus and shutil.which("taskset"):
        command = ["taskset", "-c", ",".join(str(n) for n in range(cpus)), *command]
    log = (data.parent / "server.log").open("w")
    server = subprocess.Popen(command, cwd=ROOT, env=env, stdout=log, stderr=log)
    base = f"http://127.0.0.1:{port}"
    for _ in range(300):
        if server.poll() is not None:
            raise RuntimeError(f"the server did not start, see {log.name}")
        try:
            _call(f"{base}/api/health", timeout=2)
            return server, base
        except (urllib.error.URLError, OSError):
            time.sleep(1)
    server.terminate()
    raise RuntimeError("the server did not answer within five minutes")


def _memory_mb(pid: int) -> int:
    """Memory in use by a process and everything it started, in megabytes."""

    try:
        listed = subprocess.run(
            ["ps", "-eo", "pid=,ppid=,rss="], capture_output=True, text=True, check=True
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        return 0
    rows = [tuple(int(part) for part in line.split()) for line in listed.splitlines() if line]
    family, grew = {pid}, True
    while grew:
        grew = False
        for child, parent, _ in rows:
            if parent in family and child not in family:
                family.add(child)
                grew = True
    return sum(rss for child, _, rss in rows if child in family) // 1024


def _spread(times: list[float]) -> dict:
    ordered = sorted(times)
    if not ordered:
        return {"count": 0, "median": None, "p95": None, "slowest": None}
    return {
        "count": len(ordered),
        "median": round(statistics.median(ordered), 3),
        "p95": round(ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))], 3),
        "slowest": round(ordered[-1], 3),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--uploads", type=int, default=1000)
    parser.add_argument("--at-once", type=int, default=8, help="uploads sent at the same time")
    parser.add_argument("--cpus", type=int, default=1, help="cores the server may use (0: all)")
    parser.add_argument("--scans", type=int, default=20, help="one file in this many is a scan")
    parser.add_argument("--list-limit", type=float, default=1.0)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--url", help="test a running server instead of starting one")
    parser.add_argument("--user", default="loader")
    parser.add_argument("--report", type=Path, default=ROOT / "reports" / "load_test")
    args = parser.parse_args(argv)

    samples = sorted((ROOT / "data" / "samples").glob("case-*.pdf"))
    scans = [path for path in samples if path.stem in ("case-singh-scan", "case-vega-copd")]
    typed = [path for path in samples if path not in scans]
    if not typed or not scans:
        print("error: the sample packets are missing", file=sys.stderr)
        return 2
    typed_turn, scan_turn = itertools.cycle(typed), itertools.cycle(scans)
    files = [
        next(scan_turn) if args.scans and number % args.scans == args.scans - 1
        else next(typed_turn)
        for number in range(args.uploads)
    ]  # fmt: skip

    server, work = None, None
    if args.url:
        base = args.url.rstrip("/")
        password = os.environ.get("MEDEXTRACT_LOAD_PASSWORD")
        if not password:
            print("error: set MEDEXTRACT_LOAD_PASSWORD", file=sys.stderr)
            return 2
        sender = person = _sign_in(base, args.user, password)
    else:
        work = Path(tempfile.mkdtemp(prefix="medextract-load-"))
        names = ("nurse", "adjuster", "admin", "loader")
        passwords = {name: secrets.token_urlsafe(18) for name in names}
        server, base = _start_server(work / "data", args.port, args.cpus, passwords)
        sender = _sign_in(base, "loader", passwords["loader"])
        person = _sign_in(base, "nurse", passwords["nurse"])

    import gzip

    def cases() -> list[dict]:
        headers, body = _call(f"{base}/api/cases", headers=person)
        if headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
        return json.loads(body)["cases"]

    run = secrets.token_hex(3)
    before = len(cases())
    times: dict[str, list[float]] = {name: [] for name in SCREENS}
    errors: list[str] = []
    list_bytes = [0]
    peak_memory = [0]
    over = threading.Event()

    def use_the_screen() -> None:
        opened = None
        while not over.is_set():
            for name in SCREENS:
                started = time.perf_counter()
                try:
                    if name == "case list":
                        headers, body = _call(f"{base}/api/cases", headers=person)
                        list_bytes[0] = len(body)
                        if opened is None:
                            if headers.get("Content-Encoding") == "gzip":
                                body = gzip.decompress(body)
                            opened = json.loads(body)["cases"][0]["case_id"]
                    elif name == "one case":
                        _call(f"{base}/api/cases/{opened}", headers=person)
                    elif name == "my account":
                        _call(f"{base}/api/me", headers=person)
                    else:
                        _call(f"{base}/api/inbox", headers=person)
                except (urllib.error.URLError, OSError, ValueError) as error:
                    errors.append(f"{name}: {error}")
                times[name].append(time.perf_counter() - started)
            if server is not None:
                peak_memory[0] = max(peak_memory[0], _memory_mb(server.pid))
            over.wait(0.5)

    upload_times: list[float] = []

    def send(numbered: tuple[int, Path]) -> None:
        number, path = numbered
        headers = {
            "Content-Type": "application/pdf",
            "X-File-Name": quote(f"load-{run}-{number:05}-{path.name}"),
            **sender,
        }
        started = time.perf_counter()
        try:
            _call(f"{base}/api/inbox?background=1", data=path.read_bytes(), headers=headers)
        except (urllib.error.URLError, OSError) as error:
            errors.append(f"upload {number}: {error}")
        upload_times.append(time.perf_counter() - started)

    try:
        watcher = threading.Thread(target=use_the_screen, daemon=True)
        began = time.perf_counter()
        watcher.start()
        with ThreadPoolExecutor(max_workers=max(1, args.at_once)) as pool:
            list(pool.map(send, enumerate(files)))
        sent_in = time.perf_counter() - began
        print(f"{len(files)} files stored in {sent_in:.0f} s. Waiting for them to be read.")
        while True:
            _, body = _call(f"{base}/api/inbox", headers=sender)
            waiting = json.loads(body)
            left = waiting.get("reading", len(waiting.get("uploads", [])))
            if not left:
                break
            if time.perf_counter() - began > 6 * 3600:
                errors.append("gave up after six hours")
                break
            time.sleep(2)
        read_in = time.perf_counter() - began
        over.set()
        watcher.join()
        became = len(cases()) - before
        idle = []
        for _ in range(5):
            started = time.perf_counter()
            _call(f"{base}/api/cases", headers=person)
            idle.append(time.perf_counter() - started)
    finally:
        over.set()
        if server is not None:
            server.terminate()
            try:
                server.wait(timeout=30)
            except subprocess.TimeoutExpired:
                server.kill()
        if work is not None:
            shutil.rmtree(work, ignore_errors=True)

    result = {
        "uploads": len(files),
        "at_once": args.at_once,
        "cpus": args.cpus if not args.url else None,
        "scans": sum(1 for path in files if path in scans),
        "stored_in_seconds": round(sent_in, 1),
        "read_in_seconds": round(read_in, 1),
        "files_read_per_minute": round(len(files) / read_in * 60, 1),
        "became_cases": became,
        "errors": len(errors),
        "upload_answer": _spread(upload_times),
        "screens_during": {name: _spread(times[name]) for name in SCREENS},
        "case_list_after_seconds": round(statistics.median(idle), 3),
        "case_list_kilobytes_sent": list_bytes[0] // 1024,
        "peak_memory_mb": peak_memory[0] or None,
    }
    list_p95 = result["screens_during"]["case list"]["p95"]
    problems = []
    if became != len(files):
        problems.append(f"{len(files) - became} files did not become cases")
    if errors:
        problems.append(f"{len(errors)} requests failed, first: {errors[0]}")
    if list_p95 is None or list_p95 > args.list_limit:
        problems.append(f"case list took {list_p95} s for 95 in 100 loads")
    result["passed"] = not problems
    result["problems"] = problems

    lines = [
        "# Load test",
        "",
        f"{len(files)} files ({result['scans']} scanned) sent {args.at_once} at a time"
        + (" to a running server." if args.url else f" to a server held to {args.cpus} core(s)."),
        "",
        f"- Stored and answered: all in {result['stored_in_seconds']} s"
        f" (each answer: median {result['upload_answer']['median']} s,"
        f" slowest {result['upload_answer']['slowest']} s)",
        f"- Read: all in {result['read_in_seconds']} s,"
        f" {result['files_read_per_minute']} files a minute",
        f"- Became cases: {became} of {len(files)}. Failed requests: {len(errors)}",
        f"- Case list afterwards: {result['case_list_after_seconds']} s,"
        f" {result['case_list_kilobytes_sent']} KB sent",
    ]
    if result["peak_memory_mb"]:
        lines.append(f"- Most memory in use, server and reader: {result['peak_memory_mb']} MB")
    lines += [
        "",
        "| Screen, while the files were being read | Loads | Median | 95 in 100 | Slowest |",
        "| --- | --- | --- | --- | --- |",
    ]
    for name in SCREENS:
        row = result["screens_during"][name]
        lines.append(
            f"| {name.capitalize()} | {row['count']} | {row['median']} s"
            f" | {row['p95']} s | {row['slowest']} s |"
        )
    lines += ["", "**Passed.**" if not problems else "**Failed:** " + "; ".join(problems), ""]
    text = "\n".join(lines)
    print(text)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.with_suffix(".md").write_text(text, encoding="utf-8")
    args.report.with_suffix(".json").write_text(json.dumps(result, indent=2) + "\n")
    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
