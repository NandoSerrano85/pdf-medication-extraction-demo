"""Turn raw strings into cited, validated field values."""

from __future__ import annotations

from medextract.models import FIELDS, FieldName, FieldValue, Medication
from medextract.normalize import normalize_field


def build_field(
    field: FieldName,
    raw: str | None,
    *,
    page: int | None,
    source_text: str | None,
    page_count: int,
) -> FieldValue:
    """Validate one value. Missing or uncited values are flagged, never accepted."""

    text = raw.strip() if isinstance(raw, str) else None
    if text == "":
        text = None
    snippet = source_text.strip() if isinstance(source_text, str) else None
    if snippet == "":
        snippet = None

    if text is None:
        reason = {
            "medication_name": "medication name not found",
            "dose": "dose not found",
            "frequency": "frequency not found",
            "start_date": "start date not found",
            "prescriber": "prescriber not found",
        }[field]
        return FieldValue(
            raw=None,
            normalized=None,
            page=None,
            source_text=None,
            validation_status="needs_review",
            review_required=True,
            reasons=[reason],
        )

    normalized = normalize_field(field, text)
    reasons: list[str] = []
    if normalized is None:
        reasons.append(f"{field.replace('_', ' ')} could not be normalized")
    if page is None:
        reasons.append("missing page citation")
    elif page < 1 or page > page_count:
        reasons.append(f"page citation {page} is outside 1..{page_count}")
    if not snippet:
        reasons.append("missing source text")

    status = "needs_review" if reasons else "accepted"
    return FieldValue(
        raw=text,
        normalized=normalized,
        page=page,
        source_text=snippet,
        validation_status=status,
        review_required=bool(reasons),
        reasons=reasons,
    )


def medication_id(name: str, page: int | None, used: set[str]) -> str:
    slug = "".join(ch if ch.isalnum() else "-" for ch in name.lower())
    while "--" in slug:
        slug = slug.replace("--", "-")
    slug = slug.strip("-") or "med"
    base = f"{slug}-p{page or 0}"
    candidate = base
    suffix = 2
    while candidate in used:
        candidate = f"{base}-{suffix}"
        suffix += 1
    used.add(candidate)
    return candidate


def assemble_medication(
    raw_fields: dict[FieldName, tuple[str | None, int | None, str | None]],
    *,
    page_count: int,
    used_ids: set[str],
    fallback_source: str,
    fallback_page: int | None,
) -> Medication | None:
    """Build a medication. Drop the row when the name itself is not a drug name."""

    name_raw, name_page, name_source = raw_fields["medication_name"]
    name_field = build_field(
        "medication_name",
        name_raw,
        page=name_page,
        source_text=name_source or fallback_source,
        page_count=page_count,
    )
    if name_field.normalized is None:
        return None

    built: dict[str, FieldValue] = {"medication_name": name_field}
    for field in FIELDS:
        if field == "medication_name":
            continue
        raw, page, source = raw_fields[field]
        built[field] = build_field(
            field,
            raw,
            page=page,
            source_text=source,
            page_count=page_count,
        )

    review = any(item.review_required for item in built.values())
    source_page = name_field.page if name_field.page is not None else fallback_page
    source_text = (name_field.source_text or fallback_source or "").strip()[:300]
    return Medication(
        id=medication_id(name_field.normalized, source_page, used_ids),
        medication_name=built["medication_name"],
        dose=built["dose"],
        frequency=built["frequency"],
        start_date=built["start_date"],
        prescriber=built["prescriber"],
        source_text=source_text,
        source_page=source_page,
        validation_status="needs_review" if review else "accepted",
        review_required=review,
    )
