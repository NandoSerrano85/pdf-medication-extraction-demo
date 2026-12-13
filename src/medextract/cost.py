"""Token accounting and list-price estimates.

Offline runs still report a token estimate and a dollar figure so a reader can
see what the prompt would have cost. That figure is marked hypothetical.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml

from medextract.paths import config_dir


@lru_cache(maxsize=1)
def load_pricing() -> dict:
    path = config_dir() / "pricing.yaml"
    with path.open(encoding="utf-8") as handle:
        data = yaml.safe_load(handle)
    if not isinstance(data, dict) or "models" not in data:
        raise ValueError(f"Pricing file is missing a models table: {path}")
    return data


def load_settings() -> dict:
    path = Path(config_dir() / "settings.yaml")
    with path.open(encoding="utf-8") as handle:
        data = yaml.safe_load(handle)
    if not isinstance(data, dict):
        raise ValueError(f"Settings file is not a mapping: {path}")
    return data


def estimate_tokens(text: str) -> int:
    """Rough token count used only when the provider does not report usage."""

    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


def price_tokens(model: str, input_tokens: int, output_tokens: int) -> dict:
    """Return cost fields for ``model``. Unknown models are unpriced, not guessed."""

    table = load_pricing()
    entry = (table.get("models") or {}).get(model)
    note = str(table.get("note") or "").strip()
    if not entry:
        return {
            "estimated_cost_usd": 0.0,
            "input_usd_per_million": None,
            "output_usd_per_million": None,
            "pricing_note": (
                f"No list price is configured for {model}. "
                "Add it to config/pricing.yaml to estimate cost. " + note
            ).strip(),
        }
    input_rate = float(entry["input_per_million_usd"])
    output_rate = float(entry["output_per_million_usd"])
    cost = (input_tokens * input_rate + output_tokens * output_rate) / 1_000_000
    return {
        "estimated_cost_usd": round(cost, 6),
        "input_usd_per_million": input_rate,
        "output_usd_per_million": output_rate,
        "pricing_note": note,
    }


def default_priced_model() -> str:
    table = load_pricing()
    return str(table.get("default_model") or "claude-sonnet-5-5")
