"""Score an extraction against hand labels.

Field precision, recall, and F1 are micro-averaged. A value counts as a true
positive only when the normalized strings match. Page-citation correctness is
reported separately: a true positive whose page is wrong is still a value
match, and it is not counted as a correct citation.

Null on both sides is ignored. A null gold field that the extractor fills is
a false positive. A gold value the extractor misses is a false negative.
A mismatch is both.

Typed, scanned and handwritten use the gold page kind for gold rows, and the
extracted page kind (text, ocr, handwriting) for predictions that did not
align to a gold row.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from medextract.models import FIELDS
from medextract.normalize import normalize_field
from medextract.paths import ground_truth_dir, output_dir, read_text, reports_dir
from medextract.pipeline import load_manifest

_KINDS = ("typed", "scanned", "handwritten", "dictated")
_PAGE_KIND = {"text": "typed", "ocr": "scanned", "handwriting": "handwritten", "voice": "dictated"}


def evaluate(
    *,
    output_root: Path | None = None,
    truth_root: Path | None = None,
) -> dict[str, Any]:
    """Score the core packets, and score every other set in the manifest apart.

    A case with no ``set`` in the manifest is core. The headline numbers are
    the core set only, so adding a harder set never moves them.
    """

    output_root = output_root or output_dir()
    truth_root = truth_root or ground_truth_dir()
    by_set: dict[str, list[dict[str, Any]]] = {}
    for case in load_manifest():
        case_id = case["case_id"]
        extraction_path = output_root / case_id / "extraction.json"
        truth_path = truth_root / f"{case_id}.json"
        if not extraction_path.is_file():
            raise FileNotFoundError(
                f"Missing extraction for {case_id}. Run python -m medextract extract --all"
            )
        if not truth_path.is_file():
            raise FileNotFoundError(f"Missing ground truth {truth_path}")
        extraction = json.loads(read_text(extraction_path))
        truth = json.loads(truth_path.read_text(encoding="utf-8"))
        by_set.setdefault(case.get("set") or "core", []).append(score_case(truth, extraction))
    report = build_report(by_set.pop("core", []))
    report["other_sets"] = {
        name: {
            key: scored[key] for key in ("case_count", "overall", "cases")
        }
        for name, cases in sorted(by_set.items())
        for scored in [build_report(cases)]
    }
    return report


def score_case(truth: dict[str, Any], extraction: dict[str, Any]) -> dict[str, Any]:
    gold = [_gold_row(row) for row in truth["medications"]]
    pred = [_pred_row(row) for row in extraction["medications"]]
    page_kind = {
        page["page"]: _PAGE_KIND.get(page["kind"], "typed")
        for page in extraction.get("pages", [])
    }
    alignment, unmatched_pred = _align(gold, pred)

    counts: dict[str, dict[str, dict[str, int]]] = {
        kind: {field: {"tp": 0, "fp": 0, "fn": 0} for field in (*FIELDS, "medication")}
        for kind in (*_KINDS, "overall")
    }
    page_hits = {
        kind: {"correct": 0, "aligned": 0, "field_correct": 0, "field_tp": 0}
        for kind in (*_KINDS, "overall")
    }
    exact = {kind: {"exact": 0, "gold": 0} for kind in (*_KINDS, "overall")}
    errors: list[dict[str, str]] = []

    matched_pred_ids = {id(pred_row) for _, pred_row in alignment}
    for gold_row, pred_row in alignment:
        kind = gold_row["source_kind"]
        _bump_medication(counts, kind, tp=1)
        pages_ok = pred_row["source_page"] == gold_row["source_page"]
        for bucket in (kind, "overall"):
            page_hits[bucket]["aligned"] += 1
            page_hits[bucket]["correct"] += int(pages_ok)
            exact[bucket]["gold"] += 1
        field_exact = pages_ok
        for field in FIELDS:
            gold_value = gold_row[field]
            pred_value = pred_row[field]
            outcome = _outcome(gold_value, pred_value)
            if outcome == "tp":
                _add(counts, kind, field, "tp")
                for bucket in (kind, "overall"):
                    page_hits[bucket]["field_tp"] += 1
                    field_page = pred_row["field_pages"].get(field)
                    if field_page == gold_row["source_page"]:
                        page_hits[bucket]["field_correct"] += 1
                    else:
                        field_exact = False
            elif outcome == "fn":
                _add(counts, kind, field, "fn")
                field_exact = False
                errors.append(
                    {
                        "type": "missing_field" if pred_value is None else "value_mismatch",
                        "case_id": truth["case_id"],
                        "medication": gold_row["medication_name"] or "",
                        "field": field,
                        "kind": kind,
                        "expected": gold_value or "",
                        "actual": pred_value or "",
                    }
                )
            elif outcome == "fp":
                _add(counts, kind, field, "fp")
                field_exact = False
            elif outcome == "both":
                _add(counts, kind, field, "fp")
                _add(counts, kind, field, "fn")
                field_exact = False
                errors.append(
                    {
                        "type": "value_mismatch",
                        "case_id": truth["case_id"],
                        "medication": gold_row["medication_name"] or "",
                        "field": field,
                        "kind": kind,
                        "expected": gold_value or "",
                        "actual": pred_value or "",
                    }
                )
        if field_exact:
            for bucket in (kind, "overall"):
                exact[bucket]["exact"] += 1
        if not pages_ok:
            errors.append(
                {
                    "type": "page_mismatch",
                    "case_id": truth["case_id"],
                    "medication": gold_row["medication_name"] or "",
                    "field": "source_page",
                    "kind": kind,
                    "expected": str(gold_row["source_page"]),
                    "actual": str(pred_row["source_page"]),
                }
            )

    for gold_row in gold:
        if any(gold_row is aligned_gold for aligned_gold, _ in alignment):
            continue
        kind = gold_row["source_kind"]
        _bump_medication(counts, kind, fn=1)
        for bucket in (kind, "overall"):
            exact[bucket]["gold"] += 1
        errors.append(
            {
                "type": "missing_medication",
                "case_id": truth["case_id"],
                "medication": gold_row["medication_name"] or "",
                "field": "medication_name",
                "kind": kind,
                "expected": gold_row["medication_name"] or "",
                "actual": "",
            }
        )
        for field in FIELDS:
            if gold_row[field]:
                _add(counts, kind, field, "fn")

    for pred_row in pred:
        if id(pred_row) in matched_pred_ids:
            continue
        kind = page_kind.get(pred_row["source_page"], "typed")
        _bump_medication(counts, kind, fp=1)
        errors.append(
            {
                "type": "extra_medication",
                "case_id": extraction.get("case_id", truth["case_id"]),
                "medication": pred_row["medication_name"] or "",
                "field": "medication_name",
                "kind": kind,
                "expected": "",
                "actual": pred_row["medication_name"] or "",
            }
        )
        for field in FIELDS:
            if pred_row[field]:
                _add(counts, kind, field, "fp")

    usage = extraction.get("usage") or {}
    return {
        "case_id": truth["case_id"],
        "counts": counts,
        "page_hits": page_hits,
        "exact": exact,
        "errors": errors,
        "usage": {
            "provider": usage.get("provider"),
            "model": usage.get("model"),
            "priced_model": usage.get("priced_model"),
            "input_tokens": usage.get("input_tokens"),
            "output_tokens": usage.get("output_tokens"),
            "token_source": usage.get("token_source"),
            "estimated_cost_usd": usage.get("estimated_cost_usd"),
            "hypothetical": usage.get("hypothetical"),
            "pricing_note": usage.get("pricing_note"),
        },
        "gold_count": len(gold),
        "pred_count": len(pred),
    }


def build_report(cases: list[dict[str, Any]]) -> dict[str, Any]:
    rolled = _blank_case_shape()
    for case in cases:
        for kind in rolled["counts"]:
            for field, cell in case["counts"][kind].items():
                for key in ("tp", "fp", "fn"):
                    rolled["counts"][kind][field][key] += cell[key]
            for key in ("correct", "aligned", "field_correct", "field_tp"):
                rolled["page_hits"][kind][key] += case["page_hits"][kind][key]
            for key in ("exact", "gold"):
                rolled["exact"][kind][key] += case["exact"][kind][key]
    metrics = {
        kind: _metrics_block(
            rolled["counts"][kind],
            rolled["page_hits"][kind],
            rolled["exact"][kind],
        )
        for kind in ("overall", *_KINDS)
    }
    cost_rows = []
    hypothetical_total = 0.0
    for case in cases:
        usage = case["usage"]
        amount = float(usage.get("estimated_cost_usd") or 0)
        hypothetical_total += amount
        cost_rows.append(
            {
                "case_id": case["case_id"],
                **usage,
            }
        )
    return {
        "generated_at": datetime.now(UTC).replace(microsecond=0).isoformat(),
        "disclaimer": (
            "Synthetic fictional charts only. Scores are for this demo's extractor, "
            "not a clinical validation."
        ),
        "case_count": len(cases),
        "overall": metrics["overall"],
        "by_kind": {kind: metrics[kind] for kind in _KINDS},
        "cases": [
            {
                "case_id": case["case_id"],
                "gold_count": case["gold_count"],
                "pred_count": case["pred_count"],
                "overall": _metrics_block(
                    case["counts"]["overall"],
                    case["page_hits"]["overall"],
                    case["exact"]["overall"],
                ),
                "errors": case["errors"],
                "usage": case["usage"],
            }
            for case in cases
        ],
        "cost": {
            "hypothetical_total_usd": round(hypothetical_total, 6),
            "per_case": cost_rows,
            "note": (
                "Estimates from config/pricing.yaml. Offline runs are hypothetical: "
                "no API call was made and nothing was billed."
            ),
        },
    }


def write_report(report: dict[str, Any], destination: Path | None = None) -> tuple[Path, Path]:
    folder = destination or reports_dir()
    folder.mkdir(parents=True, exist_ok=True)
    json_path = folder / "eval_report.json"
    md_path = folder / "eval_report.md"
    json_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown(report), encoding="utf-8")
    return md_path, json_path


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Extraction evaluation",
        "",
        report["disclaimer"],
        "",
        f"Generated {report['generated_at']}. Cases: {report['case_count']}.",
        "",
        "Matching is exact on normalized values. US month/day order is assumed for numeric dates.",
        (
            "A field with no value on either side is ignored. A mismatch counts as "
            "both a false positive and a false negative."
        ),
        (
            "Page-citation correctness is the share of aligned medications whose "
            "cited page equals the labeled page,"
        ),
        "and, separately, the share of true-positive field values whose own page citation matches.",
        "",
        "## Overall",
        "",
        _metric_table(report["overall"]),
        "",
        "## Typed pages",
        "",
        _metric_table(report["by_kind"]["typed"]),
        "",
        "## Scanned pages",
        "",
        _metric_table(report["by_kind"]["scanned"]),
        "",
        "## Per case",
        "",
        "| Case | Gold meds | Predicted | Name F1 | Field F1 | Exact match | Page citation |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    other_cases = [
        case for block in report.get("other_sets", {}).values() for case in block["cases"]
    ]
    all_cases = [*report["cases"], *other_cases]
    for case in all_cases:
        overall = case["overall"]
        lines.append(
            "| {case_id} | {gold} | {pred} | {name} | {field} | {exact} | {page} |".format(
                case_id=case["case_id"],
                gold=case["gold_count"],
                pred=case["pred_count"],
                name=_fmt(overall["medication"]["f1"]),
                field=_fmt(overall["fields_micro"]["f1"]),
                exact=_fmt(overall["exact_match_rate"]),
                page=_fmt(overall["page_citation_accuracy"]),
            )
        )
    for name, block in report.get("other_sets", {}).items():
        lines.extend(
            [
                "",
                f"## Set: {name} ({block['case_count']} cases)",
                "",
                (
                    "Scored apart from the numbers above. The Overall, Typed and "
                    "Scanned sections cover the core set only."
                ),
                "",
                _metric_table(block["overall"]),
            ]
        )
    lines.extend(["", "## Misses and extras", ""])
    any_errors = False
    for case in all_cases:
        if not case["errors"]:
            continue
        any_errors = True
        lines.append(f"### {case['case_id']}")
        lines.append("")
        for error in case["errors"]:
            lines.append(
                f"- {error['type']} `{error['medication']}` {error['field']} "
                f"({error['kind']}): expected `{error['expected']}` actual `{error['actual']}`"
            )
        lines.append("")
    if not any_errors:
        lines.append("None.")
        lines.append("")
    lines.extend(
        [
            "## Cost per case",
            "",
            report["cost"]["note"],
            "",
            (
                "| Case | Provider | Model priced | Input tokens | Output tokens | "
                "Token source | Est. USD | Hypothetical |"
            ),
            "| --- | --- | --- | ---: | ---: | --- | ---: | --- |",
        ]
    )
    for row in report["cost"]["per_case"]:
        template = (
            "| {case_id} | {provider} | {priced_model} | {input_tokens} | "
            "{output_tokens} | {token_source} | {cost} | {hyp} |"
        )
        lines.append(
            template.format(
                case_id=row["case_id"],
                provider=row.get("provider"),
                priced_model=row.get("priced_model"),
                input_tokens=row.get("input_tokens"),
                output_tokens=row.get("output_tokens"),
                token_source=row.get("token_source"),
                cost=f"{float(row.get('estimated_cost_usd') or 0):.6f}",
                hyp="yes" if row.get("hypothetical") else "no",
            )
        )
    lines.extend(
        [
            "",
            f"Sum of estimated costs: ${report['cost']['hypothetical_total_usd']:.6f}.",
            "",
            (
                "Prices are the on-demand list prices in `config/pricing.yaml`. "
                "They are estimates, not invoices."
            ),
            "",
        ]
    )
    return "\n".join(lines)


def _gold_row(row: dict[str, Any]) -> dict[str, Any]:
    kind = row.get("source_kind")
    if kind not in _KINDS:
        raise ValueError(
            "Ground truth source_kind must be typed, scanned, handwritten or dictated, "
            f"got {kind!r}"
        )
    parsed = {"source_kind": kind, "source_page": int(row["source_page"]), "field_pages": {}}
    for field in FIELDS:
        value = row.get(field)
        parsed[field] = normalize_field(field, value) if value else None
    return parsed


def _pred_row(row: dict[str, Any]) -> dict[str, Any]:
    parsed: dict[str, Any] = {
        "source_page": row.get("source_page"),
        "field_pages": {},
    }
    for field in FIELDS:
        cell = row.get(field) or {}
        parsed[field] = cell.get("normalized")
        parsed["field_pages"][field] = cell.get("page")
    return parsed


def _align(
    gold: list[dict[str, Any]], pred: list[dict[str, Any]]
) -> tuple[list[tuple[dict[str, Any], dict[str, Any]]], list[dict[str, Any]]]:
    unused = list(pred)
    pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for gold_row in gold:
        candidates = [
            item
            for item in unused
            if item["medication_name"] and item["medication_name"] == gold_row["medication_name"]
        ]
        if not candidates:
            continue
        candidates.sort(
            key=lambda item: (
                item["dose"] == gold_row["dose"],
                item["source_page"] == gold_row["source_page"],
            ),
            reverse=True,
        )
        chosen = candidates[0]
        unused.remove(chosen)
        pairs.append((gold_row, chosen))
    return pairs, unused


def _outcome(gold_value: str | None, pred_value: str | None) -> str:
    if gold_value and pred_value and gold_value == pred_value:
        return "tp"
    if gold_value and pred_value and gold_value != pred_value:
        return "both"
    if gold_value and not pred_value:
        return "fn"
    if pred_value and not gold_value:
        return "fp"
    return "ignore"


def _add(counts: dict, kind: str, field: str, key: str) -> None:
    counts[kind][field][key] += 1
    counts["overall"][field][key] += 1


def _bump_medication(counts: dict, kind: str, *, tp: int = 0, fp: int = 0, fn: int = 0) -> None:
    for bucket in (kind, "overall"):
        counts[bucket]["medication"]["tp"] += tp
        counts[bucket]["medication"]["fp"] += fp
        counts[bucket]["medication"]["fn"] += fn


def _metrics_block(counts: dict, pages: dict, exact: dict) -> dict[str, Any]:
    fields = {}
    micro = {"tp": 0, "fp": 0, "fn": 0}
    for field in FIELDS:
        cell = counts[field]
        fields[field] = {**cell, **_prf(cell["tp"], cell["fp"], cell["fn"])}
        for key in ("tp", "fp", "fn"):
            micro[key] += cell[key]
    return {
        "fields": fields,
        "fields_micro": {**micro, **_prf(micro["tp"], micro["fp"], micro["fn"])},
        "medication": {**counts["medication"], **_prf(
            counts["medication"]["tp"],
            counts["medication"]["fp"],
            counts["medication"]["fn"],
        )},
        "exact_match_rate": _rate(exact["exact"], exact["gold"]),
        "exact_match_count": exact["exact"],
        "gold_medications": exact["gold"],
        "page_citation_accuracy": _rate(pages["correct"], pages["aligned"]),
        "field_page_accuracy": _rate(pages["field_correct"], pages["field_tp"]),
    }


def _prf(tp: int, fp: int, fn: int) -> dict[str, float | None]:
    precision = tp / (tp + fp) if (tp + fp) else None
    recall = tp / (tp + fn) if (tp + fn) else None
    if precision is None or recall is None:
        f1 = None
    elif precision + recall == 0:
        f1 = 0.0
    else:
        f1 = 2 * precision * recall / (precision + recall)
    return {
        "precision": _round(precision),
        "recall": _round(recall),
        "f1": _round(f1),
    }


def _rate(numerator: int, denominator: int) -> float | None:
    if denominator == 0:
        return None
    return _round(numerator / denominator)


def _round(value: float | None) -> float | None:
    if value is None:
        return None
    return round(value, 4)


def _fmt(value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"{value:.3f}"


def _metric_table(block: dict[str, Any]) -> str:
    lines = [
        "| Field | TP | FP | FN | Precision | Recall | F1 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for field in (*FIELDS,):
        cell = block["fields"][field]
        lines.append(
            "| {field} | {tp} | {fp} | {fn} | {p} | {r} | {f} |".format(
                field=field,
                tp=cell["tp"],
                fp=cell["fp"],
                fn=cell["fn"],
                p=_fmt(cell["precision"]),
                r=_fmt(cell["recall"]),
                f=_fmt(cell["f1"]),
            )
        )
    micro = block["fields_micro"]
    med = block["medication"]
    lines.append(
        "| fields micro | {tp} | {fp} | {fn} | {p} | {r} | {f} |".format(
            tp=micro["tp"],
            fp=micro["fp"],
            fn=micro["fn"],
            p=_fmt(micro["precision"]),
            r=_fmt(micro["recall"]),
            f=_fmt(micro["f1"]),
        )
    )
    lines.append(
        "| medication (name) | {tp} | {fp} | {fn} | {p} | {r} | {f} |".format(
            tp=med["tp"],
            fp=med["fp"],
            fn=med["fn"],
            p=_fmt(med["precision"]),
            r=_fmt(med["recall"]),
            f=_fmt(med["f1"]),
        )
    )
    lines.extend(
        [
            "",
            f"Exact match (all fields and page): {_fmt(block['exact_match_rate'])} "
            f"({block['exact_match_count']}/{block['gold_medications']}).",
            "",
            "Page citation accuracy (aligned medications): "
            f"{_fmt(block['page_citation_accuracy'])}.",
            "",
            f"Field page accuracy (true-positive values): {_fmt(block['field_page_accuracy'])}.",
        ]
    )
    return "\n".join(lines)


def _blank_case_shape() -> dict[str, Any]:
    counts: dict[str, dict[str, dict[str, int]]] = {}
    page_hits: dict[str, dict[str, int]] = {}
    exact: dict[str, dict[str, int]] = {}
    for kind in ("overall", *_KINDS):
        counts[kind] = {field: {"tp": 0, "fp": 0, "fn": 0} for field in (*FIELDS, "medication")}
        page_hits[kind] = {"correct": 0, "aligned": 0, "field_correct": 0, "field_tp": 0}
        exact[kind] = {"exact": 0, "gold": 0}
    return {"counts": counts, "page_hits": page_hits, "exact": exact}
