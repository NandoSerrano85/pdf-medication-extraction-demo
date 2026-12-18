"""Command line for extract, eval, and the review server."""

from __future__ import annotations

import argparse
import sys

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
    extract.add_argument("--pdf", type=str, default="", help="Path to one PDF")
    extract.add_argument(
        "--dir",
        type=str,
        default="",
        help="Extract every PDF in a folder (for example data/inbox)",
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

    rules_cmd = sub.add_parser(
        "rules", help="Apply the written medication rules to extracted cases"
    )
    rules_cmd.add_argument("--case", type=str, default="", help="One case id (default: all)")

    sub.add_parser("hash-password", help="Make a password hash for config/users.yaml")

    serve = sub.add_parser("serve", help="Run the review API")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)

    args = parser.parse_args(argv)
    try:
        if args.command == "extract":
            return _extract(args)
        if args.command == "eval":
            return _eval(args)
        if args.command == "gate":
            return _gate(args)
        if args.command == "rules":
            return _rules(args)
        if args.command == "hash-password":
            return _hash_password()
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


def _hash_password() -> int:
    import getpass

    from medextract.auth import hash_password

    password = getpass.getpass("Password: ")
    if len(password) < 10:
        print("error: use at least 10 characters", file=sys.stderr)
        return 1
    if getpass.getpass("Again: ") != password:
        print("error: the two entries differ", file=sys.stderr)
        return 1
    print(hash_password(password))
    return 0


def _serve(args: argparse.Namespace) -> int:
    import uvicorn

    # Build offline outputs when a clone has none yet. Existing files are kept,
    # including a previous live-model run.
    extract_samples(provider="offline", only_missing=True)
    uvicorn.run("medextract.api:app", host=args.host, port=args.port, reload=False)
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
