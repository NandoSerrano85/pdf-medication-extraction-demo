"""LLM extraction (Anthropic by default, OpenAI optional) and offline routing.

Offline mode never calls a network API. If a recorded fixture exists for the
case it is replayed and then validated like a model response. Otherwise the
rules extractor runs. A configured key is not a silent fallback: if the live
call fails, the error is raised.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any

from medextract.cost import default_priced_model, estimate_tokens, load_settings, price_tokens
from medextract.models import UsageRecord
from medextract.pdftext import PageText
from medextract.rules import extract_rules

SYSTEM_PROMPT = """You extract medications from synthetic clinical documents for a software demo.
The documents are fictional. Do not invent facts that are not written on the page.
Return a single JSON object and no markdown.
Omit medications the page says were discontinued, stopped, or not prescribed.
Every medication needs source_page (1-based) and source_text,
a short verbatim snippet from that page.
Use null for any field the page does not state. Do not guess a dose, date, or prescriber.
Spell doses with a number and a unit. Leave the original wording.
Do not convert abbreviations unless you are sure.
"""

_JSON_FENCE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)


LIVE_ENV = "MEDEXTRACT_ALLOW_LIVE"


def live_calls_allowed() -> bool:
    """Whether document text may be sent to a hosted model at all.

    An API key in the environment is not consent. Sending chart text off the
    machine needs this second, deliberate switch.
    """

    return os.environ.get(LIVE_ENV, "").strip() == "1"


def resolve_provider(requested: str | None = None) -> str:
    choice = (requested or os.environ.get("MED_EXTRACT_PROVIDER") or "auto").strip().lower()
    if choice in {"anthropic", "openai"}:
        if not live_calls_allowed():
            raise RuntimeError(
                f"The {choice} provider sends document text to a hosted model. "
                f"Set {LIVE_ENV}=1 to allow that, or use --provider offline."
            )
        _require_key(choice)
        return choice
    if choice == "offline":
        return "offline"
    if choice != "auto":
        raise RuntimeError("Provider must be auto, offline, anthropic, or openai.")
    if not live_calls_allowed():
        return "offline"
    if os.environ.get("ANTHROPIC_API_KEY"):
        return "anthropic"
    if os.environ.get("OPENAI_API_KEY"):
        return "openai"
    return "offline"


def build_user_prompt(pages: list[PageText]) -> str:
    blocks = []
    for page in pages:
        kind = {
            "ocr": "ocr",
            "handwriting": "handwriting, read by a local model",
            "voice": "transcript of a dictated voice note",
        }.get(page.kind, "typed text")
        body = page.text if page.text.strip() else "(no text recovered from this page)"
        blocks.append(f"PAGE {page.number} ({kind})\n{body}")
    document = "\n\n".join(blocks)
    return f"""Extract every active medication from the document below.

JSON schema:
{{
  "medications": [
    {{
      "medication_name": "string",
      "dose": "string or null",
      "frequency": "string or null",
      "start_date": "string or null",
      "prescriber": "string or null",
      "source_page": 1,
      "source_text": "verbatim snippet from source_page",
      "field_pages": {{
        "medication_name": 1,
        "dose": 1,
        "frequency": 1,
        "start_date": 1,
        "prescriber": 1
      }}
    }}
  ]
}}

Use null inside field_pages for a field that is null.
source_page is the page the order is written on.

DOCUMENT
========
{document}
"""


def run_extraction(
    pages: list[PageText],
    *,
    provider: str,
    case_id: str,
    fixture: dict[str, Any] | None = None,
) -> tuple[list[dict], UsageRecord, list[str]]:
    prompt = build_user_prompt(pages)
    warnings: list[str] = []
    if provider == "offline":
        if fixture is not None:
            warnings.append(
                "Replayed a recorded fixture instead of the rules extractor. "
                "The fixture is still schema-validated."
            )
            raw, parse_warnings = payload_to_raw(fixture)
            warnings.extend(parse_warnings)
            usage = _hypothetical_usage(prompt, json.dumps(fixture))
            return raw, usage, warnings
        raw = extract_rules(pages)
        rendered = json.dumps({"medications": raw}, default=str)
        return raw, _hypothetical_usage(prompt, rendered), warnings

    if provider == "anthropic":
        text, input_tokens, output_tokens, model = call_anthropic(prompt)
    elif provider == "openai":
        text, input_tokens, output_tokens, model = call_openai(prompt)
    else:
        raise RuntimeError(f"Unknown provider {provider}")

    payload, parse_warnings = parse_model_json(text)
    warnings.extend(parse_warnings)
    raw, more = payload_to_raw(payload)
    warnings.extend(more)
    usage = _live_usage(
        provider=provider,
        model=model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
    )
    return raw, usage, warnings


def call_anthropic(prompt: str) -> tuple[str, int, int, str]:
    import anthropic

    settings = load_settings()
    model = os.environ.get("ANTHROPIC_MODEL") or settings["anthropic_model"]
    client = anthropic.Anthropic()
    try:
        message = client.messages.create(
            model=model,
            max_tokens=int(settings.get("max_output_tokens") or 4096),
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": prompt}],
        )
    except Exception as exc:  # noqa: BLE001 — surface a single actionable error
        raise RuntimeError(
            "Anthropic API call failed. No extraction file was written. "
            "Check ANTHROPIC_API_KEY and the model id, or rerun with "
            "--provider offline. "
            f"Details: {exc}"
        ) from exc
    # A cut-off or declined reply parses to zero medications. Writing that as a
    # result would look like an empty chart, so fail instead.
    if message.stop_reason in {"max_tokens", "refusal"}:
        raise RuntimeError(
            f"Anthropic reply ended with stop_reason={message.stop_reason}. "
            "No extraction file was written. For max_tokens, raise "
            "max_output_tokens in config/settings.yaml."
        )
    parts = [getattr(block, "text", "") for block in message.content]
    text = "\n".join(part for part in parts if part)
    usage = message.usage
    return text, int(usage.input_tokens), int(usage.output_tokens), model


def call_openai(prompt: str) -> tuple[str, int, int, str]:
    import openai

    settings = load_settings()
    model = os.environ.get("OPENAI_MODEL") or settings["openai_model"]
    client = openai.OpenAI()
    try:
        response = client.chat.completions.create(
            model=model,
            temperature=0,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
        )
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(
            "OpenAI API call failed. No extraction file was written. "
            "Check OPENAI_API_KEY and the model id, or rerun with "
            "--provider offline. "
            f"Details: {exc}"
        ) from exc
    choice = response.choices[0]
    if choice.finish_reason in {"length", "content_filter"}:
        raise RuntimeError(
            f"OpenAI reply ended with finish_reason={choice.finish_reason}. "
            "No extraction file was written."
        )
    text = choice.message.content or ""
    usage = response.usage
    input_tokens = int(usage.prompt_tokens if usage else 0)
    output_tokens = int(usage.completion_tokens if usage else 0)
    return text, input_tokens, output_tokens, model


def parse_model_json(text: str) -> tuple[dict[str, Any], list[str]]:
    warnings: list[str] = []
    body = text.strip()
    fenced = _JSON_FENCE.search(body)
    if fenced:
        body = fenced.group(1).strip()
    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        start = body.find("{")
        end = body.rfind("}")
        if start >= 0 and end > start:
            try:
                payload = json.loads(body[start : end + 1])
            except json.JSONDecodeError:
                payload = None
        else:
            payload = None
    if not isinstance(payload, dict):
        return {"medications": []}, [
            "Model output was not a JSON object. No medications were accepted."
        ]
    return payload, warnings


def payload_to_raw(payload: dict[str, Any]) -> tuple[list[dict], list[str]]:
    warnings: list[str] = []
    items = payload.get("medications")
    if items is None:
        return [], ["Model JSON had no medications array."]
    if not isinstance(items, list):
        return [], ["Model JSON medications field was not a list."]
    raws: list[dict] = []
    for item in items:
        if not isinstance(item, dict):
            warnings.append("Skipped a medication entry that was not an object.")
            continue
        page = _as_int(item.get("source_page"))
        field_pages = item.get("field_pages") if isinstance(item.get("field_pages"), dict) else {}
        snippet = item.get("source_text")
        snippet = snippet.strip() if isinstance(snippet, str) else None
        entry: dict[str, Any] = {
            "source_page": page,
            "source_text": snippet or "",
            "field_pages": {},
            "field_sources": {},
        }
        for key in ("medication_name", "dose", "frequency", "start_date", "prescriber"):
            value = item.get(key)
            if isinstance(value, str):
                value = value.strip() or None
            elif value is not None:
                value = str(value)
            entry[key] = value
            cited = _as_int(field_pages.get(key)) if field_pages else None
            if cited is None and value is not None:
                cited = page
            entry["field_pages"][key] = cited
            entry["field_sources"][key] = snippet if value is not None else None
        raws.append(entry)
    return raws, warnings


def _hypothetical_usage(prompt: str, output_text: str) -> UsageRecord:
    model = default_priced_model()
    input_tokens = estimate_tokens(SYSTEM_PROMPT + "\n" + prompt)
    output_tokens = estimate_tokens(output_text)
    priced = price_tokens(model, input_tokens, output_tokens)
    note = (
        "Hypothetical: offline mode did not call an API and nothing was billed. "
        "Token counts estimate about 4 characters per token. "
        + priced["pricing_note"]
    )
    return UsageRecord(
        provider="offline",
        model="rules-fallback",
        priced_model=model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        token_source="char_estimate",
        estimated_cost_usd=priced["estimated_cost_usd"],
        hypothetical=True,
        pricing_note=note,
        input_usd_per_million=priced["input_usd_per_million"],
        output_usd_per_million=priced["output_usd_per_million"],
    )


def _live_usage(
    *,
    provider: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
) -> UsageRecord:
    priced = price_tokens(model, input_tokens, output_tokens)
    note = "Live call. Token counts come from the provider. " + priced["pricing_note"]
    return UsageRecord(
        provider=provider,  # type: ignore[arg-type]
        model=model,
        priced_model=model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        token_source="provider_usage",
        estimated_cost_usd=priced["estimated_cost_usd"],
        hypothetical=False,
        pricing_note=note,
        input_usd_per_million=priced["input_usd_per_million"],
        output_usd_per_million=priced["output_usd_per_million"],
    )


def _require_key(provider: str) -> None:
    env = "ANTHROPIC_API_KEY" if provider == "anthropic" else "OPENAI_API_KEY"
    if not os.environ.get(env):
        raise RuntimeError(
            f"{env} is not set. Export it to use the {provider} provider, "
            "or run with --provider offline."
        )


def _as_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None
