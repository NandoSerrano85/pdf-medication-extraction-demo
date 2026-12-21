"""Read the rest of an order from its line: route, form, quantity, refills,
days supply and NDC.

The five extracted fields say what the drug is and how it is taken. A
pharmacy or a claim also asks how it is given and how much was dispensed.
These are read from the same line the medication was read from, by plain
patterns, and shown beside the medication with that line as the evidence.

They are worked out when the case is opened, from the saved extraction, so
nothing stored changes and no schema changes. They are not reviewed values:
there is no confirm step, nothing here is flagged when it is absent, and
neither hand-off list sends them. A quantity or refill count written on its
own line is given to the order directly above it and says so.
"""

from __future__ import annotations

import re
from typing import Any

from medextract.models import Extraction

NOTE = (
    "Read from the order's own line by pattern. Not reviewed, not sent to the "
    "insurance or the pharmacy, and blank when the line does not say."
)

# The first route that matches wins, so the specific ones come first. Each has
# words, matched in any case, and abbreviations, matched only as written:
# "PR" is a route, "Pr" at the start of a name is not.
_ROUTES: tuple[tuple[str, str, str | None], ...] = (
    ("sublingual", r"\bsublingual(?:ly)?\b|under the tongue", r"\bSL\b"),
    ("subcutaneous", r"\bsubcutaneous(?:ly)?\b|\bsubcut\b|\bsub-?q\b", r"\bS[CQ]\b"),
    ("intramuscular", r"\bintramuscular(?:ly)?\b", r"\bIM\b"),
    ("intravenous", r"\bintravenous(?:ly)?\b", r"\bIV(?:PB)?\b"),
    ("inhaled", r"\binhal(?:ed|ation|e)\b|\bneb(?:ulized|ulizer)?\b|\bpuffs?\b", r"\bINH\b"),
    ("nasal", r"\bintranasal(?:ly)?\b|\bnasal(?:ly)?\b|each nostril", None),
    ("eye", r"\bophthalmic\b|\b(?:in|to) (?:the |each |both |affected )?eyes?\b", r"\bO[DSU]\b"),
    ("ear", r"\botic\b|\b(?:in|to) (?:the |each |both |affected )?ears?\b", None),
    ("rectal", r"\brectal(?:ly)?\b|per rectum", r"\bPR\b"),
    ("vaginal", r"\bvaginal(?:ly)?\b", r"\bPV\b"),
    ("skin patch", r"\btransdermal(?:ly)?\b|\bpatch(?:es)?\b", None),
    ("on the skin", r"\btopical(?:ly)?\b|\bapply\b|to (?:the )?affected area", None),
    ("by mouth", r"\bby mouth\b|\boral(?:ly)?\b|\bper os\b|\bswallow\b", r"\bPO\b|\bp\.o\."),
)
_ROUTE_RES = tuple(
    (name, re.compile(words, re.IGNORECASE), re.compile(short) if short else None)
    for name, words, short in _ROUTES
)

_FORMS: tuple[tuple[str, str], ...] = (
    ("tablet", r"\btab(?:let)?s?\b"),
    ("capsule", r"\bcap(?:sule)?s?\b"),
    ("solution", r"\bsolution\b|\bsoln\b|\bliquid\b|\belixir\b|\bsyrup\b"),
    ("suspension", r"\bsuspension\b|\bsusp\b"),
    ("patch", r"\bpatch(?:es)?\b"),
    ("inhaler", r"\binhaler\b|\bMDI\b|\bHFA\b"),
    ("cream", r"\bcream\b"),
    ("ointment", r"\bointment\b|\boint\b"),
    ("gel", r"\bgel\b"),
    ("drops", r"\bdrops?\b|\bgtts?\b"),
    ("injection", r"\binjection\b|\binj\b|\bpen\b|\bvial\b|\bsyringe\b"),
    ("suppository", r"\bsuppositor(?:y|ies)\b|\bsupp\b"),
    ("spray", r"\bspray\b"),
)
_FORM_RES = tuple((name, re.compile(pattern, re.IGNORECASE)) for name, pattern in _FORMS)

_UNIT = r"(?:tab(?:let)?s?|cap(?:sule)?s?|m[lL]|g|gm|patch(?:es)?|inhalers?|pens?|vials?|units?)"
_QUANTITY = re.compile(
    rf"(?:\b(?:qty|quantity|disp(?:ense)?|dispensed)\b\.?\s*[:#]?\s*#?\s*(?P<a>\d{{1,4}}(?:\.\d+)?)"
    rf"(?:\s*(?P<au>{_UNIT})\b)?|(?<![\w/])#\s?(?P<b>\d{{1,4}})\b(?!\s*of\b)(?:\s*(?P<bu>{_UNIT})\b)?)",
    re.IGNORECASE,
)
_REFILLS = re.compile(
    r"\b(?:refills?|rf)\b\.?\s*[:x×]?\s*(?P<n>\d{1,2}|none|no|zero)\b|"
    r"\b(?P<m>\d{1,2}|no|zero)\s+refills?\b|\b(?P<none>no refills?|NR)\b",
    re.IGNORECASE,
)
_DAYS = re.compile(
    r"\b(?P<n>\d{1,3})[\s-]*(?:day|d)s?\b[\s-]*(?:supply|supp)\b|"
    r"\bdays?\s*supply\s*[:#]?\s*(?P<m>\d{1,3})\b",
    re.IGNORECASE,
)
# An NDC is three groups of digits in a 4-4-2, 5-3-2, 5-4-1 or 5-4-2 layout,
# or eleven digits after the letters NDC.
_NDC = re.compile(
    r"\bNDC\b\s*[:#]?\s*(?P<a>\d{4,5}-\d{3,4}-\d{1,2}|\d{10,11})\b|"
    r"(?<![\d-])(?P<b>\d{5}-\d{4}-\d{1,2}|\d{5}-\d{3}-\d{2}|\d{4}-\d{4}-\d{2})(?![\d-])"
)
_FIELDS = ("route", "form", "quantity", "refills", "days_supply", "ndc")


def _details_only(line: str) -> bool:
    """True for a line like "Refills: 3" or "Qty 30, RF 2": dispensing details
    and nothing else."""

    left = line
    for pattern in (_QUANTITY, _REFILLS, _DAYS, _NDC):
        left = pattern.sub(" ", left)
    return left != line and not re.search(r"[A-Za-z0-9]", left)


def read_line(text: str) -> dict[str, str | None]:
    """What one line says about route, form, quantity, refills, supply and NDC."""

    found: dict[str, str | None] = dict.fromkeys(_FIELDS)
    for name, words, short in _ROUTE_RES:
        if words.search(text) or (short and short.search(text)):
            found["route"] = name
            break
    for name, pattern in _FORM_RES:
        if pattern.search(text):
            found["form"] = name
            break
    quantity = _QUANTITY.search(text)
    if quantity:
        number = quantity.group("a") or quantity.group("b")
        unit = quantity.group("au") or quantity.group("bu")
        found["quantity"] = f"{number} {unit.lower()}" if unit else number
    refills = _REFILLS.search(text)
    if refills:
        value = (refills.group("n") or refills.group("m") or "0").lower()
        found["refills"] = "0" if value in {"none", "no", "zero"} else str(int(value))
    days = _DAYS.search(text)
    if days:
        found["days_supply"] = str(int(days.group("n") or days.group("m")))
    ndc = _NDC.search(text)
    if ndc:
        found["ndc"] = ndc.group("a") or ndc.group("b")
    return found


def _line_below(page_text: str, source: str, others: set[str]) -> str | None:
    """A details-only line directly under an order's line, if there is one."""

    lines = [line.strip() for line in page_text.splitlines()]
    wanted = _squash(source)
    for index, line in enumerate(lines[:-1]):
        if not line or _squash(line) not in wanted:
            continue
        below = lines[index + 1]
        if below and _squash(below) not in others and _details_only(below):
            return below
    return None


def _squash(text: str) -> str:
    return re.sub(r"[\W_]+", "", text).lower()


def order_details(extraction: Extraction) -> dict[str, Any]:
    """The extra order details for each medication in a case, by medication id."""

    pages = {page.page: page.text for page in extraction.pages}
    sources = {_squash(med.source_text) for med in extraction.medications}
    items: dict[str, dict[str, Any]] = {}
    for medication in extraction.medications:
        line = medication.source_text or ""
        found = read_line(line)
        below = None
        page_text = pages.get(medication.source_page or 0)
        if page_text and (found["quantity"] is None or found["refills"] is None):
            below = _line_below(page_text, line, sources - {_squash(line)})
        from_below: list[str] = []
        if below:
            extra = read_line(below)
            for name in ("quantity", "refills", "days_supply", "ndc"):
                if found[name] is None and extra[name] is not None:
                    found[name] = extra[name]
                    from_below.append(name)
        if not any(found.values()):
            continue
        items[medication.id] = {
            **found,
            "page": medication.source_page,
            "source_text": line,
            # Details that came from the line under the order, with that line.
            "from_line_below": from_below,
            "line_below": below if from_below else None,
        }
    return {"case_id": extraction.case_id, "note": NOTE, "items": items}
