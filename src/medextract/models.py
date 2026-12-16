"""Pydantic models for a validated extraction.

An accepted field always has a page citation and a value. Anything missing a
page, a source snippet, or a normalizable value is ``needs_review`` and is
not treated as accepted.

``validation_status`` is the machine's verdict and a reviewer never changes
it. ``review_required`` means the value is still waiting for a person: it
starts true on a flagged field and turns false once someone approves, edits,
or rejects it.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from medextract import DISCLAIMER

FieldName = Literal[
    "medication_name", "dose", "frequency", "start_date", "prescriber"
]
ValidationStatus = Literal["accepted", "needs_review"]
HumanStatus = Literal["pending", "approved", "rejected", "edited"]
ProviderName = Literal["offline", "anthropic", "openai"]
PageKind = Literal["text", "ocr", "handwriting"]
TokenSource = Literal["provider_usage", "char_estimate"]

FIELDS: tuple[FieldName, ...] = (
    "medication_name",
    "dose",
    "frequency",
    "start_date",
    "prescriber",
)


class FieldValue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    raw: str | None = None
    normalized: str | None = None
    page: int | None = None
    source_text: str | None = None
    validation_status: ValidationStatus
    review_required: bool
    reasons: list[str] = Field(default_factory=list)
    human_status: HumanStatus = "pending"

    @model_validator(mode="after")
    def accepted_fields_are_cited(self) -> FieldValue:
        if self.validation_status == "accepted":
            if self.review_required:
                raise ValueError("an accepted field cannot require review")
            if self.page is None:
                raise ValueError("an accepted field is missing a page citation")
            if not (self.normalized or self.raw):
                raise ValueError("an accepted field has no value")
            if not (self.source_text and self.source_text.strip()):
                raise ValueError("an accepted field is missing source text")
        if self.raw and self.page is None and self.validation_status == "accepted":
            raise ValueError("a value without a page cannot be accepted")
        return self


class PageRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    page: int
    kind: PageKind
    char_count: int
    text: str


class UsageRecord(BaseModel):
    """Token use and a list-price estimate. Hypothetical when no API was called."""

    model_config = ConfigDict(extra="forbid")

    provider: ProviderName
    model: str
    priced_model: str
    input_tokens: int
    output_tokens: int
    token_source: TokenSource
    estimated_cost_usd: float
    hypothetical: bool
    pricing_note: str
    input_usd_per_million: float | None = None
    output_usd_per_million: float | None = None


class Medication(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    medication_name: FieldValue
    dose: FieldValue
    frequency: FieldValue
    start_date: FieldValue
    prescriber: FieldValue
    source_text: str
    source_page: int | None
    validation_status: ValidationStatus
    review_required: bool

    def field(self, name: FieldName) -> FieldValue:
        return getattr(self, name)


class Extraction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str
    synthetic: Literal[True] = True
    disclaimer: str = DISCLAIMER
    source_file: str
    mode: ProviderName
    model: str
    extracted_at: str
    page_count: int
    pages: list[PageRecord]
    medications: list[Medication]
    usage: UsageRecord
    warnings: list[str] = Field(default_factory=list)
    # Word boxes for scanned pages, keyed by page number. Set by extraction and
    # written to ocr_boxes.json, never to the extraction JSON or its schema.
    ocr_words: dict[str, list[dict]] = Field(default_factory=dict, exclude=True)


class AuditEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    ts: str
    reviewer: str
    case_id: str
    medication_id: str | None
    field: str | None
    action: Literal["edit", "approve", "reject", "undo", "reset", "route"]
    old_value: str | None = None
    new_value: str | None = None
    old_human_status: str | None = None
    new_human_status: str | None = None
