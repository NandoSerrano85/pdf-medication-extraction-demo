"""Build the published-source library from the FDA's drug labels.

    python scripts/build_library.py --work /tmp/fda

The FDA publishes every drug label it holds as bulk files at
download.open.fda.gov (openFDA, public domain under CC0 1.0, see
https://open.fda.gov/license). This script reads those files, keeps one or
two current prescription labels for each generic name in
``config/drug_dictionary.txt``, keeps the sections a reviewer asks about,
and writes ``data/library/fda-labels.jsonl.gz``.

Nothing is rewritten: the text of each section is the label's own. Each
record keeps the label's set id, its date and the address of the same label
on DailyMed, so anything shown from it can be checked against the source.

The bulk files are about 2 GB to download and 8 GB unpacked, one at a time.
Reading one needs about 4 GB of memory.
"""

from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
import urllib.request
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from medextract.dictionary import dictionary  # noqa: E402

BULK = "https://download.open.fda.gov/drug/label/drug-label-{part:04d}-of-{parts:04d}.json.zip"
PARTS = 13
OUT = ROOT / "data" / "library" / "fda-labels.jsonl.gz"

# Label sections kept, in the order they are shown. The FDA's field name and
# the heading printed on the label.
SECTIONS = (
    ("boxed_warning", "Boxed warning"),
    ("indications_and_usage", "Indications and usage"),
    ("dosage_and_administration", "Dosage and administration"),
    ("contraindications", "Contraindications"),
    ("warnings_and_cautions", "Warnings and precautions"),
    ("warnings", "Warnings"),
    # Older labels keep interactions and use in older adults under this.
    ("precautions", "Precautions"),
    ("drug_interactions", "Drug interactions"),
    ("geriatric_use", "Geriatric use"),
    ("overdosage", "Overdosage"),
)
# A section longer than this is cut at a sentence end. Warnings on a few
# labels run to 60,000 characters, most of it study tables.
MOST_CHARACTERS = 12000
# Labels kept for one generic name: its most common forms ("metoprolol
# tartrate" and "metoprolol succinate" are different labels).
MOST_FORMS = 2

_SALTS = frozenset(
    """acetate anhydrous axetil besylate bitartrate bromide calcium citrate dihydrate
    dipropionate disodium fumarate furoate hcl hemihydrate hydrobromide hydrochloride
    magnesium maleate medoxomil mesylate monohydrate nitrate phosphate potassium propionate
    sodium succinate sulfate tartrate tromethamine valerate er xl extended release
    acetonide alafenamide disoproxil etexilate mofetil pivalate tosylate xinafoate""".split()
)
_WORD = re.compile(r"[a-z0-9]+")


def _generic(name: str, known: dict[str, str]) -> str | None:
    """The dictionary's generic for a label's generic name, or None."""

    words = _WORD.findall(name.lower())
    if " ".join(words) in known:
        return known[" ".join(words)]
    plain = " ".join(word for word in words if word not in _SALTS)
    return known.get(plain)


def _form(name: str) -> str:
    """A label's generic name as one spelling: "Metformin HCl" and
    "metformin hydrochloride" are the same form."""

    words = ["hydrochloride" if word == "hcl" else word for word in _tidy(name).lower().split()]
    return " ".join(words)


def _tidy(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _cut(text: str) -> str:
    if len(text) <= MOST_CHARACTERS:
        return text
    end = text.rfind(". ", 0, MOST_CHARACTERS)
    return text[: end + 1 if end > 0 else MOST_CHARACTERS]


def _fetch(part: int, work: Path) -> Path:
    path = work / f"part-{part:02d}.zip"
    if not path.exists():
        url = BULK.format(part=part, parts=PARTS)
        print(f"fetching {url}", flush=True)
        urllib.request.urlretrieve(url, path)  # noqa: S310 - a fixed https address
    return path


def candidates(work: Path, known: dict[str, str]) -> Path:
    """Every label for one known generic, cut to what is kept."""

    out = work / "candidates.jsonl"
    if out.exists():
        return out
    kept = 0
    with out.with_suffix(".part").open("w", encoding="utf-8") as sink:
        for part in range(1, PARTS + 1):
            path = _fetch(part, work)
            with zipfile.ZipFile(path) as archive, archive.open(archive.namelist()[0]) as raw:
                loaded = json.load(raw)
            exported = loaded.get("meta", {}).get("last_updated", "")
            for label in loaded["results"]:
                facts = label.get("openfda") or {}
                names = facts.get("generic_name") or []
                kinds = facts.get("product_type") or []
                if len(names) != 1 or kinds not in (
                    ["HUMAN PRESCRIPTION DRUG"],
                    ["HUMAN OTC DRUG"],
                ):
                    continue
                generic = _generic(names[0], known)
                set_id = (facts.get("spl_set_id") or [label.get("set_id")])[0]
                if not generic or not set_id or not label.get("indications_and_usage"):
                    continue
                sections = []
                for field, heading in SECTIONS:
                    text = _tidy(" ".join(label.get(field) or []))
                    if text:
                        sections.append({"heading": heading, "text": _cut(text)})
                sink.write(
                    json.dumps(
                        {
                            "generic": generic,
                            "form": _form(names[0]),
                            "counter": kinds == ["HUMAN OTC DRUG"],
                            "brand": _tidy((facts.get("brand_name") or [""])[0]),
                            "maker": _tidy((facts.get("manufacturer_name") or [""])[0]),
                            "routes": sorted(facts.get("route") or []),
                            "set_id": set_id,
                            "dated": label.get("effective_time", ""),
                            "exported": exported,
                            "sections": sections,
                        }
                    )
                    + "\n"
                )
                kept += 1
            del loaded
            path.unlink()
            print(f"part {part} of {PARTS}: {kept} labels kept so far", flush=True)
    out.with_suffix(".part").rename(out)
    return out


def _newest(labels: list[dict], usual: tuple[str, ...]) -> dict:
    """The newest label, taking the usual way the drug is given first."""

    return max(
        labels, key=lambda label: (tuple(label["routes"]) == usual, label["dated"], label["set_id"])
    )


def choose(found: Path) -> list[dict]:
    """One label for each of a generic's most common forms. A prescription
    label is taken before an over-the-counter one, the way the drug is most
    often given before a rarer one (acetaminophen tablets before the
    injection), and then the newest."""

    by_generic: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    with found.open(encoding="utf-8") as lines:
        for line in lines:
            label = json.loads(line)
            by_generic[label["generic"]][label["form"]].append(label)
    chosen = []
    for generic in sorted(by_generic):
        forms = by_generic[generic]
        # "warfarin" and "warfarin sodium" are one drug written two ways.
        # The two are counted together under the commoner spelling.
        for short in sorted(forms, key=len):
            longer = [
                form for form in forms if form != short and set(short.split()) < set(form.split())
            ]
            if short in forms and len(longer) == 1:
                keep, drop = sorted((short, longer[0]), key=lambda form: -len(forms[form]))
                forms[keep].extend(forms.pop(drop))
        everything = [label for labels in forms.values() for label in labels]
        on_script = [label for label in everything if not label["counter"]]
        picks: list[dict] = []
        if on_script:
            by_form: dict[str, list[dict]] = defaultdict(list)
            for label in on_script:
                by_form[label["form"]].append(label)
            # Group again by the merged spelling the label sits under.
            merged = {
                form: [label for label in labels if not label["counter"]]
                for form, labels in forms.items()
            }
            merged = {form: labels for form, labels in merged.items() if labels}
            usual = Counter(tuple(label["routes"]) for label in on_script).most_common(1)[0][0]
            for form, _count in Counter(
                {form: len(labels) for form, labels in merged.items()}
            ).most_common(MOST_FORMS):
                picks.append(_newest(merged[form], usual))
        counter = [label for label in everything if label["counter"]]
        # A drug mostly sold without a prescription (acetaminophen, whose only
        # prescription label is the injection) also gets that label.
        if counter and len(counter) >= 3 * len(on_script):
            usual = Counter(tuple(label["routes"]) for label in counter).most_common(1)[0][0]
            picks.append(_newest(counter, usual))
        for newest in picks:
            day = newest["dated"]
            title = f"FDA drug label: {newest['form']}"
            if newest["brand"].lower() not in (newest["form"], generic):
                title += f" ({newest['brand']})"
            if newest["routes"]:
                title += ", " + " and ".join(route.lower() for route in newest["routes"])
            if newest["counter"]:
                title += ", sold over the counter"
            chosen.append(
                {
                    "id": f"fda-label:{newest['set_id']}",
                    "kind": "label",
                    "publisher": "U.S. Food and Drug Administration",
                    "title": title,
                    "maker": newest["maker"],
                    "dated": f"{day[:4]}-{day[4:6]}-{day[6:8]}" if len(day) == 8 else day,
                    "url": "https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid="
                    + newest["set_id"],
                    "license": "Public domain (CC0 1.0, openFDA)",
                    "exported": newest["exported"],
                    "drugs": [generic],
                    "sections": newest["sections"],
                }
            )
    return chosen


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--work", type=Path, required=True, help="a folder for the downloads")
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    args.work.mkdir(parents=True, exist_ok=True)
    # Looked up by its plain words, so "ado-trastuzumab" is found.
    known = {" ".join(_WORD.findall(name)): name for name in dictionary().generics}
    chosen = choose(candidates(args.work, known))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    # mtime=0 so the same labels give the same file.
    with (
        args.out.open("wb") as raw,
        gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as packed,
    ):
        for label in chosen:
            packed.write((json.dumps(label, sort_keys=True) + "\n").encode("utf-8"))
    drugs = {label["drugs"][0] for label in chosen}
    print(f"{len(chosen)} labels for {len(drugs)} of {len(known)} generic names")
    print(f"{args.out} is {args.out.stat().st_size / 1e6:.1f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
