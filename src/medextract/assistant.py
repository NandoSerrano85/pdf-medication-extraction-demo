"""Ask a question about one packet: look up passages, then ask a small model.

This is retrieval-augmented generation in its plainest form, and every part
of it can be seen on the screen:

1. The packet's pages and its medication list are cut into short passages.
2. The passages that share the question's words are ranked (BM25), with a
   brand name also looking up its generic and the other way round. When an
   embedding service is set up, the passages are also ranked by meaning, so
   "blood thinner" finds the line that says warfarin, and the two rankings
   are combined.
3. Only the best few passages go to the model, numbered, with the question.
4. The model answers in a sentence or two and names the passages it used.
5. The answer is checked: a passage number that was not sent is dropped, and
   a number in the answer that is on none of the passages is called out.

The model is a small open one that runs in a service of its own and speaks
the chat API that llama.cpp, Ollama and most model servers share. Nothing is
sent anywhere unless ``MEDEXTRACT_ASSISTANT_URL`` names that service. When
no passage matches the question the model is not asked at all.

The answer is a way to find the place on the page. It is never written into
the medication list, the record or anything that is sent on.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
import threading
import time
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache

import httpx
import yaml

from medextract.dictionary import dictionary
from medextract.models import Extraction
from medextract.paths import config_dir

URL_ENV = "MEDEXTRACT_ASSISTANT_URL"
MODEL_ENV = "MEDEXTRACT_ASSISTANT_MODEL"
KEY_ENV = "MEDEXTRACT_ASSISTANT_KEY"
TIMEOUT_ENV = "MEDEXTRACT_ASSISTANT_TIMEOUT"
# The embedding service: a small model that turns a passage into numbers that
# sit close together for passages that mean the same. Optional. Without it
# the lookup matches words only.
EMBED_URL_ENV = "MEDEXTRACT_EMBED_URL"
EMBED_MODEL_ENV = "MEDEXTRACT_EMBED_MODEL"
EMBED_KEY_ENV = "MEDEXTRACT_EMBED_KEY"
# What the embedding model wants in front of a question. This is the one
# bge-small-en-v1.5 was trained with. Passages get nothing in front.
EMBED_QUESTION_ENV = "MEDEXTRACT_EMBED_QUESTION_PREFIX"
_BGE_QUESTION = "Represent this sentence for searching relevant passages: "
# A question that shares no word with the packet is still sent to the model
# when some passage is at least this close in meaning. Measured with
# bge-small on the sample packets: real questions scored 0.53 or more,
# questions about nothing in the packet 0.43 in the middle and 0.53 at most.
MEANING_FLOOR = 0.45
# How many packets' passage numbers are kept in memory.
_KEPT_PACKETS = 64

MAX_QUESTION = 300
# Passages sent with a question. A small model on a small processor reads
# about a hundred words a second, so every passage adds to the wait.
TOP_PASSAGES = 4
PASSAGE_WORDS = 60
ANSWER_TOKENS = 160
NOT_FOUND = "Not found in this packet."

SYSTEM_PROMPT = (
    "You answer questions about one fictional medical packet in a software demo. "
    "Use only the numbered passages you are given. "
    "Answer in one to three short sentences. "
    "After each fact, put the number of the passage it came from in square "
    "brackets, like [2]. "
    "Copy doses, dates and names exactly as the passage writes them. "
    "A line that starts with 'Drug class note:' comes from the app's own drug "
    "class list. Use it only to tell which drug on a passage belongs to the "
    "class the question names. "
    f"If the passages do not answer the question, reply exactly: {NOT_FOUND} "
    "Do not give medical advice and do not add anything the passages do not say."
)

_WORD = re.compile(r"[a-z0-9]+(?:[./-][0-9]+)*")
_CITED = re.compile(r"\[\s*(\d+(?:\s*,\s*\d+)*)\s*\]")
_THINKING = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_NUMBER = re.compile(r"\d+(?:[.,/-]\d+)*")
_STOP = frozenset(
    """a about an and any are as at be by can did do does for from has have how i in is it
    its me my of on or s she he her his their them they that the this to was were what when
    where which who whom why will with would you your there these those been being had not
    please tell show give patient packet page pages""".split()
)
# Words that ask about the medications as a whole. A question with one of
# them is also given the whole list in one passage, so "which medicines is
# she on" is not answered from the four rows that happened to rank first.
_WHOLE_LIST = frozenset("medication medicine med drug prescription list taking take".split())
_SAME = {"medicine": "medication", "med": "medication", "drug": "medication"}
_BANNER = re.compile(r"^(synthetic\b.*|page \d+ of \d+)$", re.IGNORECASE)


class AssistantOff(RuntimeError):
    """No model service is set up."""


class AssistantBusy(RuntimeError):
    """The model is answering someone else's question."""


class AssistantFailed(RuntimeError):
    """The model service did not answer, or not in a usable way."""


@dataclass(frozen=True)
class Passage:
    page: int | None
    text: str
    # "page" for words on a page, "list" for a row of the medication list
    # the app read and a person may have corrected.
    kind: str = "page"
    medication_id: str | None = None


# A model service that sleeps when idle refuses the first connection and
# starts waking. Seen on the hosted demo: the first question after a sleep
# failed in a second, and the service was ready five seconds later. So a
# refused connection, or a "not ready yet" reply while the model loads, is
# tried again until the service has had this long to wake.
WAKE_SECONDS = 60.0
EMBED_WAKE_SECONDS = 20.0
_WAKE_PAUSE = 2.0
_NOT_READY = frozenset({502, 503})


def _post_waking(url: str, *, wake: float, **request) -> httpx.Response:
    """POST, waiting out a service that is waking up. Any other failure, and
    a wait past ``wake`` seconds, is raised as it came."""

    deadline = time.monotonic() + wake
    while True:
        try:
            response = httpx.post(url, **request)
            if response.status_code not in _NOT_READY or time.monotonic() >= deadline:
                return response
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.RemoteProtocolError):
            if time.monotonic() >= deadline:
                raise
        time.sleep(_WAKE_PAUSE)


def base_url() -> str:
    return os.environ.get(URL_ENV, "").strip().rstrip("/")


def enabled() -> bool:
    return bool(base_url())


def model_name() -> str:
    return os.environ.get(MODEL_ENV, "").strip() or "small-model"


def _timeout() -> float:
    try:
        return max(5.0, float(os.environ.get(TIMEOUT_ENV, "") or 120))
    except ValueError:
        return 120.0


def _headers() -> dict[str, str]:
    key = os.environ.get(KEY_ENV, "").strip()
    return {"Authorization": f"Bearer {key}"} if key else {}


# --- passages ---------------------------------------------------------------


def passages(extraction: Extraction) -> list[Passage]:
    """The packet cut into passages: a few lines of a page each, then one
    for each medication on the list as it stands after review."""

    found: list[Passage] = []
    seen_lines: set[str] = set()
    for page in extraction.pages:
        lines = []
        for raw in page.text.splitlines():
            line = " ".join(raw.split())
            if not line or _BANNER.match(line):
                continue
            # A heading that every page repeats (the patient's name, a
            # record number) is kept where it first appears.
            key = line.lower()
            if key in seen_lines and len(line.split()) <= 8:
                continue
            seen_lines.add(key)
            lines.append(line)
        for text in _windows(lines):
            found.append(Passage(page=page.page, text=text))
    rows = []
    for medication in extraction.medications:
        name = medication.medication_name.raw or medication.medication_name.normalized
        if not name:
            continue
        rows.append(
            " ".join(
                part
                for part in (
                    name,
                    medication.dose.raw or medication.dose.normalized,
                    medication.frequency.raw or medication.frequency.normalized,
                )
                if part
            )
        )
        parts = [f"Medication list: {name}"]
        for label, field in (
            ("dose", medication.dose),
            ("how often", medication.frequency),
            ("start date", medication.start_date),
            ("prescriber", medication.prescriber),
        ):
            value = field.raw or field.normalized
            parts.append(f"{label} {value}" if value else f"{label} not written")
        found.append(
            Passage(
                page=medication.source_page,
                text=", ".join(parts) + ".",
                kind="list",
                medication_id=medication.id,
            )
        )
    if rows:
        found.append(
            Passage(
                page=None,
                text=f"All {len(rows)} medications on the list the app read from this packet: "
                + "; ".join(rows)
                + ".",
                kind="whole_list",
            )
        )
    return found


def _windows(lines: list[str]) -> list[str]:
    """Lines joined into passages of about PASSAGE_WORDS words. A long line
    with no breaks (a scanned paragraph) is cut by words."""

    pieces: list[str] = []
    for line in lines:
        words = line.split()
        while len(words) > PASSAGE_WORDS:
            pieces.append(" ".join(words[:PASSAGE_WORDS]))
            words = words[PASSAGE_WORDS:]
        if words:
            pieces.append(" ".join(words))
    out: list[str] = []
    current: list[str] = []
    count = 0
    for piece in pieces:
        size = len(piece.split())
        if current and count + size > PASSAGE_WORDS:
            out.append("\n".join(current))
            current, count = [], 0
        current.append(piece)
        count += size
    if current:
        out.append("\n".join(current))
    return out


# --- lookup -----------------------------------------------------------------


def _terms(text: str) -> list[str]:
    words = []
    for word in _WORD.findall(text.lower()):
        if word in _STOP:
            continue
        if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        words.append(_SAME.get(word, word))
    return words


def _terms_plain(text: str) -> list[str]:
    """Every word, small ones too, with plurals folded."""

    words = _WORD.findall(text.lower())
    return [*words, *(word[:-1] for word in words if word.endswith("s"))]


@lru_cache(maxsize=1)
def drug_classes() -> tuple[tuple[tuple[str, ...], tuple[str, ...]], ...]:
    """Class names and their drugs from ``config/drug_classes.yaml``: each
    entry is (the ways the class is named, its generic drugs)."""

    path = config_dir() / "drug_classes.yaml"
    if not path.exists():
        return ()
    listed = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("classes") or []
    return tuple(
        (
            tuple(str(name).lower() for name in entry.get("names") or ()),
            tuple(str(drug).lower() for drug in entry.get("members") or ()),
        )
        for entry in listed
    )


def _singular(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def classes_asked(question: str) -> list[tuple[str, tuple[str, ...]]]:
    """The drug classes a question names, each with its drugs. "Which beta
    blockers" and "beta-blocker" both name the class "beta blocker"."""

    words = [_singular(word) for word in _WORD.findall(question.lower())]
    spaced = " " + " ".join(words) + " "
    hits = []
    for names, members in drug_classes():
        for name in names:
            wanted = " ".join(_singular(word) for word in _WORD.findall(name))
            if wanted and f" {wanted} " in spaced:
                hits.append((names[0], members))
                break
    return hits


def class_notes(question: str, chosen: list[Passage]) -> list[str]:
    """For each class the question names: which drugs on the chosen passages
    belong to it. Only drugs the passages themselves name are listed."""

    notes = []
    on_passages = set()
    for item in chosen:
        on_passages.update(_WORD.findall(item.text.lower()))
    for name, members in classes_asked(question):
        there = [drug for drug in members if set(drug.split()) <= on_passages]
        if there:
            verb = "is" if len(there) == 1 else "are each"
            notes.append(f"{', '.join(there)} {verb} a kind of {name}.")
    return notes


def _question_terms(question: str) -> list[str]:
    """The question's words, with a brand name also looking for its generic,
    a generic for its brands, and a drug class for its drugs."""

    terms = _terms(question)
    book = dictionary()
    extra: list[str] = []
    asked = set(_WORD.findall(question.lower()))
    for _name, members in classes_asked(question):
        for drug in members:
            extra.extend(_terms(drug))
            asked.add(drug)
    for word in asked:
        for generic in book.brands.get(word, ()):
            extra.extend(_terms(generic))
    for brand, generics in book.brands.items():
        if len(generics) == 1 and generics[0] in asked:
            extra.extend(_terms(brand))
    return list(dict.fromkeys([*terms, *extra]))


def retrieve(
    question: str, found: list[Passage], *, limit: int = TOP_PASSAGES
) -> list[tuple[Passage, float]]:
    """The passages that best match the question, best first (BM25)."""

    asked = _question_terms(question)
    if not asked or not found:
        return []
    docs = [_terms(item.text) for item in found]
    average = sum(len(doc) for doc in docs) / len(docs) or 1.0
    in_docs = Counter(term for doc in docs for term in set(doc))
    scored: list[tuple[Passage, float]] = []
    for item, doc in zip(found, docs, strict=True):
        counts = Counter(doc)
        score = 0.0
        for term in asked:
            seen = counts.get(term, 0)
            if not seen:
                continue
            idf = math.log(1 + (len(docs) - in_docs[term] + 0.5) / (in_docs[term] + 0.5))
            score += idf * seen * 2.5 / (seen + 1.5 * (0.25 + 0.75 * len(doc) / average))
        if score > 0:
            scored.append((item, score))
    scored.sort(key=lambda pair: -pair[1])
    scored = _room_for_pages(scored, limit)
    whole = [item for item in found if item.kind == "whole_list"]
    if whole and _WHOLE_LIST & set(_terms_plain(question)):
        rest = [pair for pair in scored if pair[0].kind != "whole_list"]
        return [(whole[0], math.inf), *rest[: limit - 1]]
    return scored[:limit]


# Rows of the medication list among the passages sent, at most. Every row
# has the words "dose" and "start date", so a question with one of them
# ranked rows of other drugs above the page that answers, and the answer then
# had no page to show. Measured on the sample packets for "What is the dose
# of X?": a page naming the drug was sent for 49 of 66 before this, and for
# 63 of 66 after.
MOST_LIST_ROWS = 2


def _room_for_pages(ranked: list[tuple[Passage, float]], limit: int) -> list[tuple[Passage, float]]:
    """The ranking with list rows past the first few moved behind the page
    passages, so the pages keep a place among the first ``limit``."""

    if limit >= len(ranked):
        return ranked
    front: list[tuple[Passage, float]] = []
    held: list[tuple[Passage, float]] = []
    rows = 0
    for pair in ranked:
        if pair[0].kind == "list":
            rows += 1
            if rows > MOST_LIST_ROWS:
                held.append(pair)
                continue
        front.append(pair)
    return [*front, *held]


def _best_line(question: str, item: Passage) -> str:
    asked = set(_question_terms(question))
    lines = item.text.splitlines()
    return max(lines, key=lambda line: len(asked & set(_terms(line))))


def _lines_by_meaning(question: str, chosen: list[Passage]) -> dict[int, str]:
    """For each page passage, the line closest in meaning to the question.
    Keyed by the passage's place. Measured on the sample packets, this picks
    the line with the drug for 38 of 53 reworded questions where counting
    shared words picks it for 15, and for 76 of 76 plain ones."""

    wanted = [
        (place, item.text.splitlines())
        for place, item in enumerate(chosen)
        if item.kind == "page" and "\n" in item.text
    ]
    lines = [line for _place, group in wanted for line in group]
    if not lines:
        return {}
    prefix = os.environ.get(EMBED_QUESTION_ENV, _BGE_QUESTION)
    vectors = _embed([prefix + question, *lines])
    close = [sum(a * b for a, b in zip(vectors[0], vector, strict=True)) for vector in vectors[1:]]
    picked: dict[int, str] = {}
    at = 0
    for place, group in wanted:
        scores = close[at : at + len(group)]
        picked[place] = group[scores.index(max(scores))]
        at += len(group)
    return picked


# --- lookup by meaning --------------------------------------------------------


def embed_url() -> str:
    return os.environ.get(EMBED_URL_ENV, "").strip().rstrip("/")


def embed_model() -> str:
    return os.environ.get(EMBED_MODEL_ENV, "").strip() or "embedding-model"


def _embed(texts: list[str]) -> list[list[float]]:
    """One list of numbers for each text, each scaled to length one."""

    key = os.environ.get(EMBED_KEY_ENV, "").strip()
    try:
        response = _post_waking(
            f"{embed_url()}/embeddings",
            wake=EMBED_WAKE_SECONDS,
            json={"model": embed_model(), "input": texts},
            headers={"Authorization": f"Bearer {key}"} if key else {},
            timeout=httpx.Timeout(60.0, connect=30.0),
        )
        response.raise_for_status()
        rows = sorted(response.json()["data"], key=lambda row: row["index"])
        vectors = [[float(value) for value in row["embedding"]] for row in rows]
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        raise AssistantFailed("The embedding service did not answer.") from exc
    if len(vectors) != len(texts):
        raise AssistantFailed("The embedding service did not answer.")
    out = []
    for vector in vectors:
        length = math.sqrt(sum(value * value for value in vector)) or 1.0
        out.append([value / length for value in vector])
    return out


# The embedding service takes at most 512 pieces of text at a time and
# refuses a longer one, which turned the lookup by meaning off for the whole
# packet. A page of dates and codes reached 540 pieces in 964 characters.
# Words past this still count for the lookup by words.
EMBED_CHARS = 600

_kept: dict[str, list[list[float]]] = {}
_kept_lock = threading.Lock()


def _passage_vectors(found: list[Passage]) -> list[list[float]]:
    """The passages' numbers, worked out once for a packet as it stands. A
    corrected medication list changes its passages, and so the key."""

    key = hashlib.sha256("\x1e".join(item.text for item in found).encode()).hexdigest()
    with _kept_lock:
        if key in _kept:
            return _kept[key]
    vectors: list[list[float]] = []
    for start in range(0, len(found), 32):
        vectors.extend(_embed([item.text[:EMBED_CHARS] for item in found[start : start + 32]]))
    with _kept_lock:
        while len(_kept) >= _KEPT_PACKETS:
            _kept.pop(next(iter(_kept)))
        _kept[key] = vectors
    return vectors


def retrieve_by_meaning(question: str, found: list[Passage]) -> list[tuple[Passage, float]]:
    """Every passage with how close it is in meaning to the question (1 is
    the same, 0 is unrelated), closest first."""

    if not found:
        return []
    vectors = _passage_vectors(found)
    prefix = os.environ.get(EMBED_QUESTION_ENV, _BGE_QUESTION)
    asked = _embed([prefix + question])[0]
    scored = [
        (item, sum(a * b for a, b in zip(asked, vector, strict=True)))
        for item, vector in zip(found, vectors, strict=True)
    ]
    scored.sort(key=lambda pair: -pair[1])
    return scored


def retrieve_combined(
    question: str, found: list[Passage], *, limit: int = TOP_PASSAGES
) -> list[tuple[Passage, float]]:
    """The word ranking and the meaning ranking joined: a passage scores by
    its place in each (reciprocal rank fusion), so one that both rankings
    put near the top comes first. An exact drug name still wins by words,
    and a reworded question is still found by meaning."""

    by_words = retrieve(question, found, limit=len(found))
    by_meaning = retrieve_by_meaning(question, found)
    if not by_words and (not by_meaning or by_meaning[0][1] < MEANING_FLOOR):
        return []
    place: dict[int, float] = {}
    for ranking in (by_words, by_meaning):
        for rank, (item, _score) in enumerate(ranking):
            if item.kind == "whole_list":
                continue
            place[id(item)] = place.get(id(item), 0.0) + 1.0 / (60 + rank)
    ranked = _room_for_pages(
        sorted(
            ((item, place[id(item)]) for item in found if id(item) in place),
            key=lambda pair: -pair[1],
        ),
        limit,
    )
    # The whole list keeps its rule from the word ranking: first, when the
    # question is about the medications in general.
    if by_words and by_words[0][0].kind == "whole_list" and by_words[0][1] == math.inf:
        return [by_words[0], *ranked[: limit - 1]]
    return ranked[:limit]


# --- the model --------------------------------------------------------------


def build_prompt(question: str, chosen: list[Passage]) -> str:
    blocks = []
    for number, item in enumerate(chosen, start=1):
        where = getattr(item, "where", None) or (
            f"page {item.page}" if item.page else "whole packet"
        )
        blocks.append(f"[{number}] ({where}) {item.text}")
    notes = "".join(f"\n\nDrug class note: {note}" for note in class_notes(question, chosen))
    return "Passages:\n" + "\n\n".join(blocks) + f"{notes}\n\nQuestion: {question}\nAnswer:"


# One question at a time. The model service has one small processor, and a
# second question would only make both slower.
_ONE_AT_A_TIME = threading.Lock()


def _post_chat(prompt: str, *, system: str = SYSTEM_PROMPT) -> dict:
    body = {
        "model": model_name(),
        "temperature": 0,
        "max_tokens": ANSWER_TOKENS,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ],
        # For model servers that take it: answer straight away instead of
        # writing out reasoning first. Others ignore it.
        "chat_template_kwargs": {"enable_thinking": False},
    }
    try:
        response = _post_waking(
            f"{base_url()}/chat/completions",
            wake=WAKE_SECONDS,
            json=body,
            headers=_headers(),
            timeout=httpx.Timeout(_timeout(), connect=30.0),
        )
        response.raise_for_status()
        return response.json()
    except httpx.TimeoutException as exc:
        raise AssistantFailed("The model took too long to answer.") from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise AssistantFailed("The model service did not answer.") from exc


def _checked(
    text: str, chosen: list, *, not_found: str = NOT_FOUND, go_by: str = "the page"
) -> tuple[str, list[int], list[str]]:
    """The model's words with what could be checked: which of the passages it
    named, and what to tell the reader when something does not hold up."""

    answer = _THINKING.sub("", text).strip()
    cited: list[int] = []

    def keep(match: re.Match) -> str:
        numbers = [int(part) for part in match.group(1).split(",")]
        good = [n for n in numbers if 1 <= n <= len(chosen)]
        cited.extend(n for n in good if n not in cited)
        return "[" + ", ".join(str(n) for n in good) + "]" if good else ""

    answer = " ".join(_CITED.sub(keep, answer).split())
    notes: list[str] = []
    if not answer:
        raise AssistantFailed("The model gave an empty answer.")
    if not_found.rstrip(".").lower() in answer.lower():
        # Small models often add a sentence around the words they were told
        # to use. It means the same thing.
        return not_found, [], notes
    sent = " ".join(item.text for item in chosen).lower()
    plain = _CITED.sub(" ", answer)
    missing = [
        number for number in dict.fromkeys(_NUMBER.findall(plain)) if number.lower() not in sent
    ]
    if missing:
        notes.append(
            "The answer has a number that is on none of the passages below: "
            + ", ".join(missing[:4])
            + f". Go by {go_by}."
        )
    if not cited:
        notes.append("The model did not say which passage it used. Check the passages below.")
    return answer, cited, notes


def answer_from(
    question: str, chosen: list, *, system: str, not_found: str, go_by: str
) -> tuple[str, list[int], list[str], float, dict]:
    """Ask the model one question over the passages chosen. Gives the checked
    answer, the passage numbers it named, notes for the reader, the seconds
    it took and the token counts."""

    if not _ONE_AT_A_TIME.acquire(blocking=False):
        raise AssistantBusy("The model is answering another question.")
    try:
        started = time.monotonic()
        reply = _post_chat(build_prompt(question, chosen), system=system)
        seconds = time.monotonic() - started
    finally:
        _ONE_AT_A_TIME.release()
    try:
        text = reply["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError) as exc:
        raise AssistantFailed("The model service did not answer.") from exc
    answer, cited, notes = _checked(text, chosen, not_found=not_found, go_by=go_by)
    usage = reply.get("usage") if isinstance(reply.get("usage"), dict) else {}
    tokens = {"question": usage.get("prompt_tokens"), "answer": usage.get("completion_tokens")}
    return answer, cited, notes, round(seconds, 1), tokens


def ask(extraction: Extraction, question: str) -> dict:
    """Answer one question from this packet's own words."""

    if not enabled():
        raise AssistantOff("No model service is set up.")
    question = " ".join(question.split())[:MAX_QUESTION]
    found = passages(extraction)
    lookup_notes: list[str] = []
    lookup = "words"
    if embed_url():
        try:
            ranked = retrieve_combined(question, found)
            lookup = "words and meaning"
        except AssistantFailed:
            # The word match needs no service, so a question is still
            # answered, and the reader is told what was left out.
            ranked = retrieve(question, found)
            lookup_notes.append(
                "The lookup by meaning was not available, so passages were matched by "
                "their words only. A reworded question may have missed its passage."
            )
    else:
        ranked = retrieve(question, found)
    chosen = [item for item, _score in ranked]
    meant: dict[int, str] = {}
    if lookup != "words":
        try:
            meant = _lines_by_meaning(question, chosen)
        except AssistantFailed:
            meant = {}
    sources = [
        {
            "number": number,
            "page": item.page,
            "text": item.text,
            # The one line to show on the page: the line of the passage that
            # shares the most words with the question.
            "line": (meant.get(number - 1) or _best_line(question, item))
            if item.kind == "page"
            else None,
            "kind": item.kind,
            "medication_id": item.medication_id,
            "used": False,
        }
        for number, item in enumerate(chosen, start=1)
    ]
    if not chosen:
        # Nothing to ground an answer in, so the model is not asked.
        return {
            "scope": "packet",
            "answer": NOT_FOUND,
            "found": False,
            "asked_model": False,
            "sources": [],
            "notes": [
                *lookup_notes,
                "No part of this packet matches the question."
                if lookup != "words"
                else "No part of this packet shares a word with the question.",
            ],
            "lookup": lookup,
            "model": model_name(),
            "seconds": 0.0,
            "tokens": None,
        }
    answer, cited, notes, seconds, tokens = answer_from(
        question, chosen, system=SYSTEM_PROMPT, not_found=NOT_FOUND, go_by="the page"
    )
    for source in sources:
        source["used"] = source["number"] in cited
    return {
        "scope": "packet",
        "answer": answer,
        "found": answer != NOT_FOUND,
        "asked_model": True,
        "sources": sources,
        "notes": [*lookup_notes, *notes],
        "lookup": lookup,
        "model": model_name(),
        "seconds": seconds,
        "tokens": tokens,
    }


# --- is it there ------------------------------------------------------------

_status_lock = threading.Lock()
_status: tuple[float, bool] | None = None
_STATUS_KEPT = 20.0


def reachable(*, fresh: bool = False) -> bool:
    """Whether the model service answers. Kept for a few seconds so a screen
    that asks often does not keep a sleeping service awake for nothing."""

    global _status
    if not enabled():
        return False
    now = time.monotonic()
    with _status_lock:
        if not fresh and _status is not None and now - _status[0] < _STATUS_KEPT:
            return _status[1]
    try:
        response = httpx.get(f"{base_url()}/models", headers=_headers(), timeout=20.0)
        ok = response.status_code == 200
    except httpx.HTTPError:
        ok = False
    with _status_lock:
        _status = (now, ok)
    return ok


def status() -> dict:
    from medextract import library

    return {
        "enabled": enabled(),
        "model": model_name() if enabled() else None,
        "lookup_by_meaning": bool(enabled() and embed_url()),
        "published": library.summary() if enabled() else None,
    }
