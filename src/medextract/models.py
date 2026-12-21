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
PageKind = Literal["text", "ocr", "handwriting", "voice"]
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


class PatientDecision(BaseModel):
    """The patient name a person confirmed or corrected for this packet.

    Kept on the review copy only. The pipeline never writes one.
    """

    model_config = ConfigDict(extra="forbid")

    name: str
    # What the reader had found, or None when it found no name.
    read: str | None = None
    action: Literal["confirmed", "corrected"]
    by: str
    by_name: str | None = None
    at: str


class WrittenOrder(BaseModel):
    """Marks a medication a doctor wrote in the app, not one read from a page.

    Kept on the review copy only. See medextract.orders.
    """

    model_config = ConfigDict(extra="forbid")

    medication_id: str
    by: str
    by_name: str | None = None
    at: str


class PriorAuth(BaseModel):
    """A prior authorization request a person prepared for one medication.

    Only what the person typed is kept. The rest of the request is built
    from the packet each time it is shown. See medextract.priorauth.
    """

    model_config = ConfigDict(extra="forbid")

    medication_id: str
    # The order as it read when the request was prepared (physician.prescription_key).
    order_key: str
    urgency: Literal["standard", "urgent"] = "standard"
    reason: str
    tried: str = ""
    diagnosis: str = ""
    quantity: str = ""
    by: str
    by_name: str | None = None
    by_role: str | None = None
    at: str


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
    # A person's choice of the patient's name. See medextract.patientname.
    patient_decision: PatientDecision | None = None
    # Orders a doctor wrote in the app and prior authorization requests a
    # person prepared. On the review copy only. The pipeline never writes one.
    written_orders: list[WrittenOrder] = Field(default_factory=list)
    prior_auths: list[PriorAuth] = Field(default_factory=list)
    # Word boxes for scanned pages, keyed by page number. Set by extraction and
    # written to ocr_boxes.json, never to the extraction JSON or its schema.
    ocr_words: dict[str, list[dict]] = Field(default_factory=dict, exclude=True)
    # Timed transcript segments for a voice note. Written to
    # voice_segments.json, never to the extraction JSON or its schema.
    voice_segments: list[dict] = Field(default_factory=list, exclude=True)


class AuditEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    ts: str
    reviewer: str
    case_id: str
    medication_id: str | None
    field: str | None
    action: Literal[
        "edit",
        "approve",
        "reject",
        "undo",
        "reset",
        "route",
        "confirm_check",
        "reopen_check",
        # A doctor's calls. See medextract.physician.
        "clear_warning",
        "restore_warning",
        "sign_off",
        "withdraw_sign_off",
        "confirm_prescription",
        "dispute_prescription",
        "reopen_prescription",
        # A person's choice of the patient's name. See medextract.patientname.
        "confirm_patient",
        "correct_patient",
        "undo_patient",
        # A person's change to which patient record a packet is in.
        # See medextract.patientindex.
        "merge_patient",
        "split_patient",
        "place_patient",
        "apart_patient",
        "undo_patient_link",
        # A try at sending the settled list outward. See medextract.outbound.
        "send",
        "send_failed",
        # An order a doctor wrote in the app. See medextract.orders.
        "add_order",
        "cancel_order",
        # A prior authorization request. See medextract.priorauth.
        "prepare_prior_auth",
        "withdraw_prior_auth",
    ]
    old_value: str | None = None
    new_value: str | None = None
    old_human_status: str | None = None
    new_human_status: str | None = None
    # For confirm_check and reopen_check: which medication history check.
    # For a warning or a prescription answer: the key of what was answered.
    check_key: str | None = None
    # The reason a doctor gave for clearing a warning or disputing an order.
    note: str | None = None
    # Who signed the entry and the signature itself. See ``medextract.signing``.
    # Entries written before signatures were added have none.
    signer_name: str | None = None
    signer_role: str | None = None
    signature: str | None = None
    signature_prev: str | None = None
    signature_key: str | None = None
