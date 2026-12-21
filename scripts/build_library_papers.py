"""Add published papers and guidelines to the library, from PubMed Central.

    python scripts/build_library_papers.py

Reads ``config/library_papers.yaml``, fetches each article from PubMed
Central (National Library of Medicine), checks the license the article
itself states, and writes ``data/library/papers.jsonl.gz``.

An article is kept only when its own license is public domain, CC0, CC BY,
CC BY-SA or CC BY-ND. Anything else stops the build with the article named:
free to read is not free to reuse. The text is the article's own, cut only
into its sections; tables, figures and the reference list are left out.
"""

from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
LIST = ROOT / "config" / "library_papers.yaml"
OUT = ROOT / "data" / "library" / "papers.jsonl.gz"
FETCH = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"

# License addresses that allow reuse in a commercial product, and how each
# is written on screen. Checked against the address the article gives.
ALLOWED = (
    (re.compile(r"creativecommons\.org/publicdomain/zero/"), "Public domain (CC0 1.0)"),
    (re.compile(r"creativecommons\.org/publicdomain/mark/"), "Public domain"),
    (re.compile(r"creativecommons\.org/licenses/by/(\d\.\d)"), "CC BY {}"),
    (re.compile(r"creativecommons\.org/licenses/by-sa/(\d\.\d)"), "CC BY-SA {}"),
    (re.compile(r"creativecommons\.org/licenses/by-nd/(\d\.\d)"), "CC BY-ND {}"),
)
_SKIP = {"table-wrap", "fig", "ref-list", "xref", "supplementary-material", "disp-formula"}
_SKIP_TITLES = re.compile(
    r"^(references|acknowledg|conflicts? of interest|funding|author contributions|"
    r"supplement|abbreviations|disclosure)",
    re.IGNORECASE,
)


class NotFree(RuntimeError):
    """The article's own license does not allow this use."""


def _tag(node: ET.Element) -> str:
    return node.tag.rsplit("}", 1)[-1]


def _text(node: ET.Element) -> str:
    """A node's words without tables, figures or citation marks."""

    parts: list[str] = []

    def walk(item: ET.Element) -> None:
        if _tag(item) in _SKIP:
            if item.tail:
                parts.append(item.tail)
            return
        if item.text:
            parts.append(item.text)
        for child in item:
            walk(child)
        if item.tail:
            parts.append(item.tail)

    walk(node)
    text = re.sub(r"\s+", " ", "".join(parts)).strip()
    # What a dropped citation leaves behind: "( , )" and "[ ]".
    text = re.sub(r"\s*[\[(][\s,;–-]*[\])]", "", text)
    # And a run of commas where several citations stood: "inconclusive., , ,".
    text = re.sub(r"([.;:!?])(\s*,)+", r"\1", text)
    return re.sub(r"(\s*,){2,}", ",", text)


def license_of(article: ET.Element) -> str:
    found = article.find(".//permissions")
    addresses: list[str] = []
    if found is not None:
        for node in found.iter():
            if _tag(node) == "license_ref" and node.text:
                addresses.append(node.text)
            for name, value in node.attrib.items():
                if name.endswith("href"):
                    addresses.append(value)
        if "public domain" in _text(found).lower():
            addresses.append("https://creativecommons.org/publicdomain/mark/1.0/")
    for address in addresses:
        for pattern, name in ALLOWED:
            match = pattern.search(address)
            if match:
                return name.format(*match.groups())
    raise NotFree("its license is " + (", ".join(sorted(set(addresses))) or "not stated"))


def read(xml: bytes, entry: dict) -> dict:
    root = ET.fromstring(xml)  # noqa: S314 - from the National Library of Medicine
    article = root.find(".//article")
    if article is None:
        raise RuntimeError("no article came back")
    pmcid = entry["pmcid"]
    try:
        license_name = license_of(article)
    except NotFree as exc:
        raise NotFree(f"{pmcid} is left out: {exc}") from exc
    meta = article.find(".//article-meta")
    title = _text(meta.find(".//article-title"))
    journal = _text(article.find(".//journal-title"))
    year = min(
        (
            node.text
            for date in meta.findall("pub-date")
            for node in date
            if _tag(node) == "year" and node.text
        ),
        default="",
    )
    names = [_text(node) for node in meta.findall(".//contrib[@contrib-type='author']//surname")]
    authors = names[0] + (" and others" if len(names) > 1 else "") if names else ""
    doi = next(
        (node.text for node in meta.findall("article-id") if node.get("pub-id-type") == "doi"),
        "",
    )
    sections: list[dict] = []
    summary = meta.find(".//abstract")
    if summary is not None and _text(summary):
        sections.append({"heading": "Summary", "text": _text(summary)})
    body = article.find("body")
    for part in body if body is not None else ():
        if _tag(part) == "p" and _text(part):
            sections.append({"heading": "Text", "text": _text(part)})
        if _tag(part) != "sec":
            continue
        heading = _text(part.find("title")) if part.find("title") is not None else "Text"
        if _SKIP_TITLES.match(heading):
            continue
        words = " ".join(
            _text(node)
            for node in part.iter()
            if _tag(node) in ("p", "title") and node is not part.find("title")
        )
        if words.strip():
            sections.append({"heading": heading, "text": words.strip()})
    ended = title if title.endswith(("?", "!")) else title.rstrip(".") + "."
    citation = " ".join(
        bit for bit in (authors + "." if authors else "", ended, f"{journal} {year}")
    )
    return {
        "id": f"pmc:{pmcid}",
        "kind": entry.get("kind", "study"),
        "publisher": journal,
        "title": citation,
        "dated": year,
        "url": f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/",
        "doi": doi,
        "license": license_name,
        "drugs": sorted(entry.get("drugs") or []),
        "topics": sorted(str(topic).lower() for topic in entry.get("topics") or []),
        "why": entry.get("why", ""),
        "sections": sections,
    }


def fetch(pmcid: str) -> bytes:
    query = urllib.parse.urlencode({"db": "pmc", "id": pmcid.removeprefix("PMC"), "retmode": "xml"})
    for wait in (0, 3, 10):
        time.sleep(1 + wait)
        try:
            with urllib.request.urlopen(f"{FETCH}?{query}", timeout=120) as reply:  # noqa: S310
                return reply.read()
        except OSError:
            continue
    raise RuntimeError(f"{pmcid} could not be fetched")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--list", type=Path, default=LIST)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    entries = yaml.safe_load(args.list.read_text(encoding="utf-8"))["papers"]
    kept = []
    for entry in entries:
        try:
            paper = read(fetch(entry["pmcid"]), entry)
        except NotFree as exc:
            print(exc, file=sys.stderr)
            return 1
        kept.append(paper)
        size = sum(len(part["text"]) for part in paper["sections"])
        print(
            f"{entry['pmcid']} | {paper['license']} | {size:,} characters | {paper['title'][:90]}"
        )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as packed:
        for paper in kept:
            packed.write((json.dumps(paper, sort_keys=True) + "\n").encode("utf-8"))
    print(f"{len(kept)} papers, {args.out} is {args.out.stat().st_size / 1e3:.0f} KB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
