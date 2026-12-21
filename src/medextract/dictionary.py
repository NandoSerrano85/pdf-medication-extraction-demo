"""The drug dictionary: which words are a medication's name.

``config/drug_dictionary.txt`` holds generic names and brand names with the
generic each one is. It is used to *recognize* a name: in the medication
history, in the accuracy scorecard, and to turn a brand written alone into
its generic.

It is deliberately separate from ``config/drug_names.txt``, the short list a
misread word may be *corrected* to. Correcting toward a list of a thousand
names would find a near neighbour for almost any scrawl, so that list stays
short. A word that is already in the dictionary is never corrected.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from functools import lru_cache

from medextract.paths import config_dir


@dataclass(frozen=True)
class Dictionary:
    generics: frozenset[str]
    # Brand name to its ingredients. One ingredient for most, several for a
    # combination product.
    brands: dict[str, tuple[str, ...]]

    @property
    def names(self) -> frozenset[str]:
        return self.generics | frozenset(self.brands)


@lru_cache(maxsize=1)
def dictionary() -> Dictionary:
    path = config_dir() / "drug_dictionary.txt"
    generics: set[str] = set()
    brands: dict[str, tuple[str, ...]] = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.split("#")[0].strip().lower()
            if not line:
                continue
            if "=" in line:
                brand, _, generic = line.partition("=")
                parts = tuple(part.strip() for part in generic.split("/") if part.strip())
                if brand.strip() and parts:
                    brands[brand.strip()] = parts
            else:
                generics.add(line)
    return Dictionary(generics=frozenset(generics), brands=brands)


def is_known(name: str) -> bool:
    """Whether a word is a generic or brand name in the dictionary."""

    return name.strip().lower() in dictionary().names


def generic_for(brand: str) -> str | None:
    """The generic a brand name is, for a brand with one ingredient.

    A combination product is left as written: one name cannot stand for two
    drugs, and its dose ("5/325") belongs to the pair.
    """

    parts = dictionary().brands.get(brand.strip().lower())
    return parts[0] if parts and len(parts) == 1 else None


# How close a misread word must be to a listed name to be corrected to it.
_NAME_CUTOFF = 0.8


@lru_cache(maxsize=1)
def drug_names() -> tuple[str, ...]:
    path = config_dir() / "drug_names.txt"
    if not path.is_file():
        return ()
    names = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip().lower()
        if line and not line.startswith("#"):
            names.append(line)
    return tuple(names)


def closest_drug_name(word: str) -> str | None:
    """The listed drug name a misread word most likely is, or None.

    A word that is already a listed name, or is not close to one, is left as
    it is. The first letter must match so "morning" never becomes a drug.
    """

    names = drug_names()
    lowered = word.lower()
    if not names or lowered in names or is_known(lowered):
        # Already a drug name, on this list or in the wider dictionary. A
        # real name is never "corrected" to a different drug.
        return None
    close = difflib.get_close_matches(lowered, names, n=2, cutoff=_NAME_CUTOFF)
    if not close or close[0][0] != lowered[0]:
        return None
    if len(close) == 2:
        first = difflib.SequenceMatcher(None, lowered, close[0]).ratio()
        second = difflib.SequenceMatcher(None, lowered, close[1]).ratio()
        if first - second < 0.05:
            # Two listed names fit about equally. Guessing between two drugs
            # is worse than leaving the misspelling for the reviewer.
            return None
    return close[0].capitalize() if word[:1].isupper() else close[0]


@lru_cache(maxsize=1)
def known_name_pattern() -> re.Pattern[str]:
    """Every name the drug dictionary knows, longest first."""

    names = sorted((name for name in dictionary().names if len(name) >= 3), key=len, reverse=True)
    body = "|".join(re.escape(name).replace(r"\ ", r"\s+") for name in names)
    return re.compile(rf"(?<![A-Za-z])(?:{body})(?![A-Za-z])", re.IGNORECASE)
