import json

from medextract.cost import estimate_tokens, price_tokens
from medextract.llm import parse_model_json, resolve_provider


def test_sonnet_list_price_is_labeled_estimate():
    priced = price_tokens("claude-sonnet-5-5", 1_000_000, 1_000_000)
    assert priced["estimated_cost_usd"] == 12.0
    assert priced["input_usd_per_million"] == 2.0
    assert priced["output_usd_per_million"] == 10.0
    assert "estimate" in priced["pricing_note"].lower() or "Estimate" in priced["pricing_note"]

    small = price_tokens("claude-sonnet-5-5", 2000, 400)
    assert small["estimated_cost_usd"] == round((2000 * 2 + 400 * 10) / 1_000_000, 6)


def test_unknown_model_is_not_given_a_guessed_price():
    priced = price_tokens("not-a-real-model", 1000, 1000)
    assert priced["estimated_cost_usd"] == 0.0
    assert priced["input_usd_per_million"] is None
    assert "No list price" in priced["pricing_note"]


def test_token_estimate_is_about_four_characters():
    assert estimate_tokens("abcd" * 10) == 10


def test_provider_auto_is_offline_without_keys(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("MED_EXTRACT_PROVIDER", raising=False)
    assert resolve_provider("auto") == "offline"
    assert resolve_provider(None) == "offline"


def test_anthropic_wins_when_both_keys_exist(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setenv("MEDEXTRACT_ALLOW_LIVE", "1")
    monkeypatch.delenv("MED_EXTRACT_PROVIDER", raising=False)
    assert resolve_provider("auto") == "anthropic"
    assert resolve_provider("openai") == "openai"


def test_a_key_alone_never_turns_on_live_calls(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.delenv("MEDEXTRACT_ALLOW_LIVE", raising=False)
    monkeypatch.delenv("MED_EXTRACT_PROVIDER", raising=False)
    assert resolve_provider("auto") == "offline"
    assert resolve_provider(None) == "offline"
    for name in ("anthropic", "openai"):
        try:
            resolve_provider(name)
        except RuntimeError as exc:
            assert "MEDEXTRACT_ALLOW_LIVE" in str(exc)
        else:
            raise AssertionError("a live provider was allowed without the switch")


def test_openai_requires_a_key(monkeypatch):
    monkeypatch.setenv("MEDEXTRACT_ALLOW_LIVE", "1")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    try:
        resolve_provider("openai")
    except RuntimeError as exc:
        assert "OPENAI_API_KEY" in str(exc)
    else:
        raise AssertionError("expected a missing-key error")


def test_parse_fenced_json():
    text = 'Sure\n```json\n{"medications": [{"medication_name": "Lisinopril"}]}\n```'
    payload, warnings = parse_model_json(text)
    assert warnings == []
    assert payload["medications"][0]["medication_name"] == "Lisinopril"


def test_parse_failure_does_not_invent_medications():
    payload, warnings = parse_model_json("this is not json")
    assert payload["medications"] == []
    assert warnings
    json.dumps(payload)
