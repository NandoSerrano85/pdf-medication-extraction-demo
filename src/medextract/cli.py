"""Command line for extract, eval, and the review server."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from medextract.evalscore import evaluate, write_report
from medextract.paths import reports_dir
from medextract.pipeline import extract_pdf, extract_samples, samples_dir


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="medextract",
        description="Extract medications from synthetic PDFs. Offline unless an API key is set.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    extract = sub.add_parser("extract", help="Extract every sample case, or one PDF")
    extract.add_argument("--all", action="store_true", help="Extract data/samples")
    extract.add_argument(
        "--pdf", type=str, default="", help="Path to one PDF, photo or recording"
    )
    extract.add_argument(
        "--dir",
        type=str,
        default="",
        help="Extract every PDF, photo and recording in a folder (for example data/inbox)",
    )
    extract.add_argument(
        "--provider",
        default="auto",
        choices=["auto", "offline", "anthropic", "openai"],
        help="auto uses Anthropic, then OpenAI, then the offline rules extractor",
    )
    extract.add_argument(
        "--if-missing",
        action="store_true",
        help="Skip cases that already have outputs/<case>/extraction.json",
    )

    evaluate_cmd = sub.add_parser("eval", help="Score outputs against data/ground_truth")
    evaluate_cmd.add_argument(
        "--output",
        type=str,
        default="",
        help="Directory for eval_report.md and eval_report.json (default: reports/)",
    )

    rules_cmd = sub.add_parser(
        "rules", help="Apply the written medication rules to extracted cases"
    )
    rules_cmd.add_argument("--case", type=str, default="", help="One case id (default: all)")

    history_cmd = sub.add_parser(
        "history", help="Show each drug's history across a case: started, raised, stopped"
    )
    history_cmd.add_argument("--case", type=str, default="", help="One case id (default: all)")

    scorecard_cmd = sub.add_parser(
        "scorecard", help="Write the accuracy scorecard: open data and our own packets"
    )
    scorecard_cmd.add_argument(
        "--fetch",
        action="store_true",
        help="Download the open data sets first (needs github.com). They are never committed.",
    )

    stress_cmd = sub.add_parser(
        "stress", help="Stress test the reader on large public sets (FDA, Medicare, scans)"
    )
    stress_cmd.add_argument(
        "--fetch",
        action="store_true",
        help="Download the sets first (about 255 MB). They are never committed.",
    )
    stress_cmd.add_argument(
        "--only",
        default="",
        help="Comma-separated tests to run again: faers, part_d, directory, reports, "
        "sigs, patients, scans. The others keep their last result.",
    )

    gate_cmd = sub.add_parser(
        "gate",
        help="Eval gate: grade the reader on the sample packets and compare with a baseline. "
        "Exit 0 passed, 1 blocked, 2 error",
    )
    gate_cmd.add_argument(
        "--candidate", default="", help="Folder of extractions to judge (default: outputs/)"
    )
    gate_cmd.add_argument(
        "--baseline",
        default="",
        help="Folder of extractions from the code being replaced. Without it only the "
        "floor is checked",
    )
    gate_cmd.add_argument(
        "--policy", default="", help="Policy file (default: config/evalgate.toml)"
    )
    gate_cmd.add_argument("--report", default="", help="Write the Markdown report here")
    gate_cmd.add_argument(
        "--checks", default="", help="Write every graded check here, one JSON object per line"
    )

    hash_cmd = sub.add_parser("hash-password", help="Make a password hash for config/users.yaml")
    hash_cmd.add_argument("--user", default="", help="The username, so it is kept out of it")

    totp = sub.add_parser(
        "totp", help="Set up or check the sign-in code from an authenticator app"
    )
    totp.add_argument(
        "action",
        choices=["new", "code"],
        help="new: make a secret for one account. code: print the current code for a "
        "secret read from standard input",
    )
    totp.add_argument("--user", default="", help="For new: the username the secret is for")

    sub.add_parser(
        "verify-log",
        help="Check that no entry of the database's edit log or view log was removed or altered",
    )

    sub.add_parser(
        "patients",
        help="Say how the packets on file fall into patient records. Changes nothing",
    )

    signatures_cmd = sub.add_parser(
        "verify-signatures",
        help="Check the signature on every entry of the change log, case by case",
    )
    signatures_cmd.add_argument("--case", type=str, default="", help="One case id (default: all)")

    sub.add_parser(
        "seal",
        help="Encrypt every stored document, recording and extraction file not yet encrypted",
    )

    sub.add_parser(
        "scan-status",
        help="Say whether the virus scanner is on and answering, and its signature version",
    )

    key_cmd = sub.add_parser("key", help="Look at, lock, or change the data encryption key")
    key_cmd.add_argument(
        "action",
        choices=["status", "lock", "new", "export-locked"],
        help="status: list the keys. lock: lock every key with the key service. "
        "new: add a key for everything stored from now on, keeping the old ones. "
        "export-locked: print the key file, only if every key in it is locked",
    )

    seal_backup = sub.add_parser(
        "backup-seal", help="Lock a backup read from input, written to output"
    )
    seal_backup.add_argument("--to", type=Path, required=True, help="Backup public key file")
    open_backup = sub.add_parser(
        "backup-open", help="Unlock a backup read from input, written to output"
    )
    open_backup.add_argument("--key", type=Path, required=True, help="Backup private key file")
    sub.add_parser("backup-keys", help="Print a new backup key pair: private line, then public")
    drop = sub.add_parser(
        "drop-lock",
        help="Lock files with the drop folder's public key before sending them. "
        "Writes NAME.locked beside each file",
    )
    drop.add_argument("--to", type=Path, required=True, help="Drop folder public key file")
    drop.add_argument("files", nargs="+", type=Path)

    sessions = sub.add_parser(
        "sessions", help="End open sign-ins from the server: one person's, or everyone's"
    )
    sessions.add_argument("action", choices=["end"])
    who = sessions.add_mutually_exclusive_group(required=True)
    who.add_argument("--user", help="End every session this username has open")
    who.add_argument("--all", action="store_true", help="End every open session")

    serve = sub.add_parser("serve", help="Run the review API")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--tls-cert", help="Certificate file. Serve HTTPS, not HTTP")
    serve.add_argument("--tls-key", help="Private key file for --tls-cert")
    serve.add_argument(
        "--workers",
        type=int,
        default=1,
        help="Server processes. More than one needs a session signing key in "
        "MEDEXTRACT_SECRET_FILE or MEDEXTRACT_SECRET, shared by all of them",
    )

    args = parser.parse_args(argv)
    try:
        if args.command == "extract":
            return _extract(args)
        if args.command == "eval":
            return _eval(args)
        if args.command == "rules":
            return _rules(args)
        if args.command == "history":
            return _history(args)
        if args.command == "scorecard":
            return _scorecard(args)
        if args.command == "stress":
            return _stress(args)
        if args.command == "gate":
            return _gate(args)
        if args.command == "hash-password":
            return _hash_password(args.user)
        if args.command == "totp":
            return _totp(args)
        if args.command == "verify-log":
            return _verify_log()
        if args.command == "patients":
            return _patients()
        if args.command == "verify-signatures":
            return _verify_signatures(args.case)
        if args.command == "seal":
            return _seal()
        if args.command == "scan-status":
            return _scan_status()
        if args.command == "key":
            return _key(args.action)
        if args.command == "drop-lock":
            return _drop_lock(args)
        if args.command in {"backup-seal", "backup-open", "backup-keys"}:
            return _backup(args)
        if args.command == "sessions":
            return _sessions(args)
        if args.command == "serve":
            return _serve(args)
    except (RuntimeError, FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 2


def _extract(args: argparse.Namespace) -> int:
    provider = None if args.provider == "auto" else args.provider
    if args.pdf:
        from pathlib import Path

        extraction = extract_pdf(Path(args.pdf), provider=provider)
        from medextract.pipeline import write_outputs

        path = write_outputs(extraction)
        _print_case(extraction)
        print(f"wrote {path}")
        return 0
    if args.dir:
        from pathlib import Path

        from medextract.pipeline import extract_folder

        done, failed = extract_folder(Path(args.dir), provider=provider)
        for extraction in done:
            _print_case(extraction)
        for name, reason in failed:
            print(f"failed  {name}: {reason}", file=sys.stderr)
        print(f"{len(done)} case(s) in outputs/, {len(failed)} failed")
        if not done and not failed:
            print(f"No PDFs in {args.dir}", file=sys.stderr)
        return 1 if failed or not done else 0
    if not args.all and not list(samples_dir().glob("*.pdf")):
        print("No sample PDFs. Run python scripts/generate_samples.py", file=sys.stderr)
        return 1
    extractions = extract_samples(provider=provider, only_missing=args.if_missing)
    if not extractions:
        print("Nothing extracted. Check data/samples/manifest.json", file=sys.stderr)
        return 1
    for extraction in extractions:
        _print_case(extraction)
    print(f"{len(extractions)} case(s) in outputs/")
    return 0


def _eval(args: argparse.Namespace) -> int:
    from pathlib import Path

    report = evaluate()
    destination = Path(args.output) if args.output else reports_dir()
    markdown, payload = write_report(report, destination)
    overall = report["overall"]
    print(
        "field F1 {f1}  medication F1 {med}  exact {exact}  page {page}".format(
            f1=_num(overall["fields_micro"]["f1"]),
            med=_num(overall["medication"]["f1"]),
            exact=_num(overall["exact_match_rate"]),
            page=_num(overall["page_citation_accuracy"]),
        )
    )
    typed = report["by_kind"]["typed"]["fields_micro"]["f1"]
    scanned = report["by_kind"]["scanned"]["fields_micro"]["f1"]
    print(f"typed field F1 {_num(typed)}  scanned field F1 {_num(scanned)}")
    cost = report["cost"]["hypothetical_total_usd"]
    print(f"estimated cost sum ${cost:.6f} (see report; offline totals are hypothetical)")
    print(f"wrote {markdown}")
    print(f"wrote {payload}")
    return 0


def _gate(args: argparse.Namespace) -> int:
    from pathlib import Path

    from medextract.evalgate import (
        GateError,
        decide,
        grade_outputs,
        load_policy,
        render_report,
        write_checks,
    )

    try:
        policy = load_policy(Path(args.policy) if args.policy else None)
        candidate = grade_outputs(Path(args.candidate) if args.candidate else None)
        baseline = grade_outputs(Path(args.baseline)) if args.baseline else None
        decision = decide(candidate, baseline, policy)
    except (GateError, FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    report = render_report(decision, candidate, baseline)
    if args.report:
        Path(args.report).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report).write_text(report, encoding="utf-8")
    if args.checks:
        write_checks(candidate, Path(args.checks))
    print(report)
    return 0 if decision.passed else 1


def _rules(args: argparse.Namespace) -> int:
    from medextract.clinical import evaluate_rules
    from medextract.pipeline import load_extraction, load_manifest

    case_ids = [args.case] if args.case else [case["case_id"] for case in load_manifest()]
    for case_id in case_ids:
        result = evaluate_rules(load_extraction(case_id))
        print(
            f"{case_id}  medications={result['medications_checked']}  "
            f"flags={result['flag_count']}"
        )
        for finding in result["findings"]:
            pages = ", ".join(
                f"p.{item['page']}" for item in finding["evidence"] if item.get("page")
            )
            waiting = "  [rests on an unreviewed value]" if finding["unreviewed"] else ""
            print(
                f"  {finding['status']:<4} {finding['rule_id']} {finding['message']} "
                f"({pages}){waiting}"
            )
    print("Illustrative rules on synthetic records. A finding is not a decision.")
    return 0


def _history(args: argparse.Namespace) -> int:
    from medextract.history import build_history
    from medextract.pipeline import load_extraction, load_manifest

    case_ids = [args.case] if args.case else [case["case_id"] for case in load_manifest()]
    for case_id in case_ids:
        result = build_history(load_extraction(case_id))
        print(
            f"{case_id}  drugs={result['drug_count']}  changes={result['change_count']}  "
            f"to_check={result['check_count']}"
        )
        for drug in result["drugs"]:
            print(f"  {drug['name']} ({drug['status'].replace('_', ' ')})")
            for event in drug["events"]:
                regimen = " ".join(
                    part for part in (event["dose"], event["frequency"]) if part
                )
                basis = "" if event["basis"] == "stated" else "  [worked out, check]"
                print(
                    f"    {event['date'] or 'no date':<10}  {event['label']:<12} "
                    f"{regimen}  (p.{event['page']}){basis}"
                )
            for conflict in drug["conflicts"]:
                print(f"    ! {conflict}")
    print("Built from dates and doses on synthetic records. Check each change against its page.")
    return 0


def _stress(args: argparse.Namespace) -> int:
    from medextract import stress

    if args.fetch:
        for failure in stress.fetch():
            print(f"Could not download {failure}")
    only = tuple(part.strip() for part in args.only.split(",") if part.strip())
    unknown = [name for name in only if name not in stress.SOURCES]
    if unknown:
        print(f"Unknown test: {', '.join(unknown)}. Choose from {', '.join(stress.SOURCES)}.")
        return 2
    card = stress.build(only=only)
    if not card["results"]:
        print("No stress data here. Run again with --fetch.")
        return 1
    md_path, json_path = stress.write(card)
    for entry in card["results"].values():
        print(f"{entry['name']}: run {entry['run_on']}")
    print(f"Wrote {md_path} and {json_path}")
    return 0


def _scorecard(args: argparse.Namespace) -> int:
    from medextract.openbench import fetch_more
    from medextract.scorecard import build_scorecard, fetch_open_set, write_scorecard

    if args.fetch:
        fetch_open_set()
        fetch_more()
    card = build_scorecard()
    md_path, json_path = write_scorecard(card)
    open_data = card["open_data"]
    if not open_data:
        print("Open data: not scored. Run again with --fetch.")
    else:
        held = open_data["held_back_part"]
        when = "carried forward from" if open_data["carried_forward"] else "scored"
        print(
            f"Open data ({when} {open_data['scored_at']}): drug names found "
            f"{held['drug_names']['recall']:.1%}, frequency wordings read right "
            f"{held['frequency_wording']['rate']:.1%}"
        )
    more = card["more_open_data"]
    if "visits" in more:
        held = more["visits"]["held_back_part"]
        print(
            f"Visit conversations: order drug names found {held['found_rate']:.1%}, "
            f"doses read right {held['dose']['rate']:.1%}"
        )
    if "summaries" in more:
        held = more["summaries"]["held_back_part"]
        print(
            f"Patient summaries: reported as a row {held['row_reported_rate']:.1%}, "
            f"dose right {held['dose']['rate']:.1%}, start date right "
            f"{held['start_date']['rate']:.1%}"
        )
    print(f"Wrote {md_path} and {json_path}")
    return 0


def _hash_password(username: str = "") -> int:
    import getpass

    from medextract.auth import hash_password, password_problem

    password = getpass.getpass("Password: ")
    problem = password_problem(password, username)
    if problem:
        print(f"error: {problem}", file=sys.stderr)
        return 1
    if getpass.getpass("Again: ") != password:
        print("error: the two entries differ", file=sys.stderr)
        return 1
    print(hash_password(password))
    return 0


def _totp(args: argparse.Namespace) -> int:
    from medextract.auth import new_totp_secret, totp_code, totp_uri

    if args.action == "code":
        # Read from standard input, so the secret is not in the process list.
        secret = sys.stdin.readline().strip()
        if not secret:
            print("error: give the secret on standard input", file=sys.stderr)
            return 1
        print(totp_code(secret))
        return 0
    if not args.user:
        print("error: say whose it is with --user NAME", file=sys.stderr)
        return 1
    secret = new_totp_secret()
    print(f"Add this line to {args.user}'s entry in the accounts file:")
    print(f"    totp_secret: {secret}")
    print("Then add the account to an authenticator app, by typing the secret or this address:")
    print(f"    {totp_uri(secret, args.user)}")
    print("Anyone who has the secret can make the codes. Keep it like a password.")
    return 0


def _verify_log() -> int:
    from medextract.store import STREAMS, database_store

    store = database_store()
    if store is None:
        print("error: no database is configured (MEDEXTRACT_DATABASE_URL)", file=sys.stderr)
        return 2
    failed = False
    for stream in STREAMS:
        count, problems = store.verify(stream)
        if problems:
            failed = True
            print(f"{stream} log: {count} entries, {len(problems)} problems")
            for problem in problems[:20]:
                print(f"  {problem}")
        else:
            print(f"{stream} log: {count} entries, chain intact")
    return 1 if failed else 0


def _scan_status() -> int:
    from medextract import scan

    state = scan.status()
    if not state["on"]:
        print(f"Virus scan: off ({scan.SOCKET_ENV} is not set). Files are stored unscanned.")
        return 0
    if not state["answering"]:
        print("Virus scan: on, and the scanner is NOT answering. Uploads are refused until it is.")
        return 1
    print(f"Virus scan: on. {state['version']}")
    return 0


def _patients() -> int:
    """How the packets on file would fall into patient records, before the
    index is first used on them. Reads every packet and saves nothing."""

    from medextract.api import _catalog
    from medextract.paths import inbox_dir, output_dir, samples_dir
    from medextract.patientindex import report
    from medextract.people import people_summary
    from medextract.review import load_for_review

    lines = []
    for case in _catalog(samples_dir(), inbox_dir(), output_dir()):
        try:
            extraction, _stale = load_for_review(case["case_id"])
        except (FileNotFoundError, ValueError):
            continue
        lines.append({"case_id": case["case_id"], "patient": people_summary(extraction)["patient"]})
    found = report(lines)
    print(f"Packets read: {found['packets']}")
    print(f"Patient records they make: {found['patients']}")
    print(f"  with more than one packet: {found['patients_with_more_than_one_packet']}")
    print(
        f"Packets with no readable name (no record until a person gives one): "
        f"{found['packets_without_a_name']}"
    )
    print(
        f"Written names that are more than one patient (a different date of birth "
        f"or record number): {found['names_kept_apart']}"
    )
    print("Nothing was changed. The server makes the records the first time it lists packets.")
    return 0


def _verify_signatures(only: str) -> int:
    from medextract.review import read_audit
    from medextract.signing import (
        STATUS_TEXT,
        UNSIGNED,
        VALID,
        check_events,
        signing_key,
        summarize,
    )

    by_case: dict[str, list] = {}
    for event in read_audit(only or None, limit=10_000_000):
        by_case.setdefault(event.case_id, []).append(event)
    if not by_case:
        print("The change log has no entries" + (f" for {only}." if only else "."))
        return 0
    key = signing_key()
    failed = False
    for case_id in sorted(by_case):
        events = by_case[case_id]
        statuses = check_events(events, key=key)
        counts = summarize(statuses)
        line = f"{case_id}: {counts['entries']} entries, {counts['valid']} signatures check out"
        if counts["unsigned"]:
            line += f", {counts['unsigned']} not signed"
        print(line)
        for event, status in zip(events, statuses, strict=True):
            if status in {VALID, UNSIGNED}:
                continue
            failed = True
            print(f"  {event.ts} {event.reviewer} {event.action}: {STATUS_TEXT[status]}")
    return 1 if failed else 0


def _seal() -> int:
    from medextract.crypto import keyring
    from medextract.paths import inbox_dir, output_dir, seal_in_place

    if keyring() is None:
        print("error: no data key is configured (MEDEXTRACT_DATA_KEY_FILE)", file=sys.stderr)
        return 2
    sealed = already = 0
    for folder in (inbox_dir(), output_dir()):
        if not folder.is_dir():
            continue
        for path in sorted(folder.rglob("*")):
            if not path.is_file() or path.name.startswith("."):
                continue
            if seal_in_place(path):
                sealed += 1
            else:
                already += 1
    print(f"Encrypted {sealed} files. {already} were already encrypted.")
    return 0


def _key(action: str) -> int:
    import base64
    import secrets
    from datetime import UTC, datetime
    from pathlib import Path

    from medextract import crypto

    configured = os.environ.get(crypto.KEY_FILE_ENV)
    if not configured:
        print(f"error: {crypto.KEY_FILE_ENV} is not set", file=sys.stderr)
        return 2
    path = Path(configured)
    entries = crypto.read_key_file(path)
    locking = bool(os.environ.get(crypto.UNLOCK_ENV))
    if action == "export-locked":
        if not entries or not all(locked for _key_id, locked, _material in entries):
            print(
                "error: the key file holds a key that is not locked. It must not "
                "travel with a backup.",
                file=sys.stderr,
            )
            return 3
        sys.stdout.write(path.read_text(encoding="utf-8"))
        return 0
    if action == "status":
        for position, (key_id, locked, _material) in enumerate(entries):
            role = "seals new data" if position == 0 else "opens older data"
            state = "locked by the key service" if locked else "stored as it is"
            print(f"{key_id}  {state}  {role}")
        # Proves the key service answers and every key opens, without showing one.
        crypto.KeyRing.from_file(path)
        print("Every key opens.")
        return 0
    if action == "lock":
        if not locking:
            print(f"error: set {crypto.UNLOCK_ENV} to say what locks the keys", file=sys.stderr)
            return 2
        lines, changed = [], 0
        for key_id, locked, material in entries:
            if not locked:
                material, changed = crypto.lock_key(material), changed + 1
            lines.append(crypto.format_key_line(key_id, material, locked=True))
        # Check before replacing the file: a key that cannot be unlocked again
        # would make everything stored unreadable.
        for (_key_id, was_locked, before), line in zip(entries, lines, strict=True):
            after = base64.b64decode(line.strip().rpartition(":")[2])
            if not was_locked and crypto.unlock_key(after) != before:
                print("error: a locked key did not unlock to the same key", file=sys.stderr)
                return 1
        _write_private_text(path, "".join(lines))
        print(f"Locked {changed} keys. {len(entries) - changed} were already locked.")
        return 0
    key_id = datetime.now(UTC).strftime("k%Y%m%d%H%M%S")
    material = secrets.token_bytes(32)
    if locking:
        material = crypto.lock_key(material)
    old = [crypto.format_key_line(name, body, locked=flag) for name, flag, body in entries]
    first = crypto.format_key_line(key_id, material, locked=locking)
    _write_private_text(path, first + "".join(old))
    print(f"Added key {key_id}. Restart the app to start using it.")
    return 0


def _drop_lock(args: argparse.Namespace) -> int:
    from medextract.backup import seal_stream
    from medextract.pipeline import INPUT_SUFFIXES, LOCKED_SUFFIX

    for path in args.files:
        if path.suffix.lower() not in INPUT_SUFFIXES:
            print(f"error: {path.name} is not a PDF, photo or recording", file=sys.stderr)
            return 1
        target = path.with_name(path.name + LOCKED_SUFFIX)
        with path.open("rb") as source, target.open("wb") as sink:
            seal_stream(source, sink, args.to)
        print(f"{target}  (send this one; the original is unchanged)")
    return 0


def _backup(args: argparse.Namespace) -> int:
    from medextract.backup import BackupError, new_key_pair, open_stream, seal_stream

    if args.command == "backup-keys":
        private, public = new_key_pair()
        sys.stdout.write(private + public)
        return 0
    try:
        if args.command == "backup-seal":
            seal_stream(sys.stdin.buffer, sys.stdout.buffer, args.to)
        else:
            open_stream(sys.stdin.buffer, sys.stdout.buffer, args.key)
    except (BackupError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


def _write_private_text(path, text: str) -> None:
    """Replace a key file in one step, readable by its owner only."""

    import tempfile

    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(tmp, 0o400)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def serve_problems(host: str, *, tls: bool) -> list[str]:
    """Why the server must not listen on this address, if it must not.

    On this computer only (127.0.0.1) anything goes: that is the demo. Any
    other address can be reached by other machines, so the demo's shortcuts
    are refused there.
    """

    import ipaddress

    from medextract.auth import configured_secret, users_path
    from medextract.paths import config_dir

    try:
        local = ipaddress.ip_address(host).is_loopback
    except ValueError:
        local = host == "localhost"
    if local:
        return []
    problems = []
    # A platform host that ends HTTPS at its own edge and passes plain HTTP to
    # the container says so with MEDEXTRACT_TLS_AT_EDGE=1 (medextract.hosted).
    # The other three requirements still apply there.
    if not tls and os.environ.get("MEDEXTRACT_TLS_AT_EDGE", "") != "1":
        problems.append("serve HTTPS: pass --tls-cert and --tls-key")
    if os.environ.get("MEDEXTRACT_COOKIE_SECURE", "") != "1":
        problems.append("set MEDEXTRACT_COOKIE_SECURE=1 so the session cookie needs HTTPS")
    if configured_secret() is None:
        problems.append("set MEDEXTRACT_SECRET_FILE to a file holding the session signing key")
    if users_path() == (config_dir() / "users.yaml").resolve():
        problems.append(
            "point MEDEXTRACT_USERS at your own accounts: the built-in demo "
            "passwords are published"
        )
    return problems


def _sessions(args: argparse.Namespace) -> int:
    from medextract.auth import SessionEnds, log_access

    ends = SessionEnds()
    if args.all:
        ends.end_all()
        target = "everyone"
    else:
        target = args.user.strip().lower()
        ends.end_user(target)
    log_access(None, action="sessions_ended", username=None, detail=target)
    print(
        f"Ended every open session for {target}. A running server notices within "
        "five seconds, and each person signs in again."
    )
    return 0


def _serve(args: argparse.Namespace) -> int:
    import uvicorn

    from medextract.auth import configured_secret

    tls = bool(args.tls_cert and args.tls_key)
    problems = serve_problems(args.host, tls=tls)
    if problems:
        print(
            f"error: refusing to listen on {args.host}, which other machines can reach. "
            "First:\n  - " + "\n  - ".join(problems),
            file=sys.stderr,
        )
        return 2
    if args.workers < 1:
        print("error: --workers must be 1 or more", file=sys.stderr)
        return 2
    if args.workers > 1 and configured_secret() is None:
        # Without one, each process would make its own key and refuse the
        # sessions the others signed.
        print(
            "error: more than one worker needs a session signing key they all share. "
            "Set MEDEXTRACT_SECRET_FILE (or MEDEXTRACT_SECRET).",
            file=sys.stderr,
        )
        return 2
    # Build offline outputs when a clone has none yet. Existing files are kept,
    # including a previous live-model run.
    extract_samples(provider="offline", only_missing=True)
    uvicorn.run(
        "medextract.api:app",
        host=args.host,
        port=args.port,
        reload=False,
        workers=args.workers,
        ssl_certfile=args.tls_cert if tls else None,
        ssl_keyfile=args.tls_key if tls else None,
        # Do not announce the server software, and trust no forwarded headers.
        server_header=False,
        proxy_headers=False,
    )
    return 0


def _print_case(extraction) -> None:
    review = sum(1 for item in extraction.medications if item.review_required)
    cost = extraction.usage.estimated_cost_usd
    hypo = "hypothetical" if extraction.usage.hypothetical else "estimated"
    print(
        f"{extraction.case_id}  meds={len(extraction.medications)}  "
        f"needs_review={review}  mode={extraction.mode}  "
        f"cost=${cost:.6f} {hypo}"
    )


def _num(value) -> str:
    if value is None:
        return "n/a"
    return f"{value:.3f}"
