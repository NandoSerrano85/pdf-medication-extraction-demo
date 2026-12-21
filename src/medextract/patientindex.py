"""One record per patient, across every packet.

Until this module a patient was the name written on a packet: two packets
with the same name were one person, and a packet with a misspelt name was
somebody else. The index gives each patient a record with its own id
(``pt-`` and twelve characters). Packets point at a record, and the screens,
the assignments and the search group by that id instead of by the name.

**How a packet finds its record.** The first time a packet is seen, and again
when a person corrects its name, it is compared with the records on file:

* the same name, and nothing that rules the match out, joins the record. A
  different date of birth rules it out. So does a different record number
  when neither side gives a date of birth that agrees.
* the same record number with a name that looks or sounds close (the same
  0.78 the name check uses) joins the record, so a misread name follows its
  number.
* if two records fit equally well, or nothing fits, the packet gets a record
  of its own. Nothing is guessed.

**What a person can do.** Merge two records that are one patient, move a
packet out of a record it does not belong in, or say two records are not the
same person so the question is not asked again. A packet a person placed
stays where they put it: the automatic match never moves it. Every one of
these is an entry here that can be undone, and the API writes a signed entry
in the change log of each packet it touched.

Limits: the whole index is one document in the review store (the encrypted
database in the Docker stack), written again when it changes. That is fine
for tens of thousands of packets, not for millions. A packet with no readable
name has no record until a person gives it one.
"""

from __future__ import annotations

import difflib
import json
import re
import secrets
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from medextract.patientname import ALIKE, alike, name_key
from medextract.store import store_for

PATIENT_ID = re.compile(r"^pt-[0-9a-f]{12}$")
# How many merges, moves and answers are kept so they can be undone.
_KEPT_ACTIONS = 500
_MAX_RECORD_NUMBERS = 12
_MAX_NAMES = 12


class PatientIndexError(ValueError):
    """A change to the index that cannot be made, with words for the screen."""


def _digits(value: str | None) -> str:
    return re.sub(r"\D", "", value or "")


def _squash_id(value: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (value or "").lower())


def _squash(name: str | None) -> str:
    return re.sub(r"[^a-z]", "", (name or "").lower())


def fingerprint(patient: dict[str, Any] | None) -> list[str]:
    """What a packet says about who it is for: name, birth date, number."""

    patient = patient or {}
    return [
        name_key(patient.get("name")) or "",
        _digits(patient.get("date_of_birth")),
        _squash_id(patient.get("record_number")),
    ]


def is_patient_id(value: str | None) -> bool:
    return bool(value) and PATIENT_ID.match(value or "") is not None


def _now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def _empty() -> dict[str, Any]:
    return {"version": 1, "patients": {}, "packets": {}, "apart": [], "actions": []}


class PatientIndex:
    """The records, which packet belongs to which, and what people changed."""

    # Not a valid case id, so it can never collide with a case.
    _KEY = ".patients"
    _CACHE_SECONDS = 2.0

    def __init__(self, root: Path) -> None:
        self._root = root
        self._kept: tuple[float, dict[str, Any], dict[str, Any]] | None = None
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    # Reading

    def _load(self, *, fresh: bool = False) -> dict[str, Any]:
        kept = self._kept
        if not fresh and kept and time.monotonic() - kept[0] < self._CACHE_SECONDS:
            return kept[1]
        found = store_for(self._root).read(self._KEY, "route")
        try:
            data = json.loads(found[0]) if found else {}
        except ValueError:
            data = {}
        state = _empty()
        if isinstance(data, dict):
            for part in ("patients", "packets"):
                if isinstance(data.get(part), dict):
                    state[part] = data[part]
            for part in ("apart", "actions"):
                if isinstance(data.get(part), list):
                    state[part] = data[part]
        self._keep(state)
        return state

    def _keep(self, state: dict[str, Any]) -> None:
        self._kept = (time.monotonic(), state, _lookups(state))

    def _lookups(self) -> dict[str, Any]:
        self._load()
        assert self._kept is not None
        return self._kept[2]

    def _save(self, state: dict[str, Any]) -> None:
        state["actions"] = state["actions"][-_KEPT_ACTIONS:]
        store_for(self._root).write(
            self._KEY, "route", json.dumps(state, sort_keys=True, separators=(",", ":"))
        )
        self._keep(state)

    def patient_of(self, case_id: str) -> str | None:
        """The record this packet belongs to, if it has one yet."""

        link = self._load()["packets"].get(case_id)
        return link["patient"] if link else None

    def get(self, patient_id: str | None) -> dict[str, Any] | None:
        """One record as the screens show it, or None."""

        if not patient_id:
            return None
        record = self._load()["patients"].get(patient_id)
        if record is None:
            return None
        return {
            "id": patient_id,
            "name": record.get("name"),
            "date_of_birth": record.get("date_of_birth"),
            "record_numbers": list(record.get("record_numbers") or []),
            "merged_into": record.get("merged_into"),
            "packets": len(self.packets_of(patient_id)),
        }

    def packets_of(self, patient_id: str) -> list[str]:
        return list(self._lookups()["by_patient"].get(patient_id, ()))

    def pinned(self, case_id: str) -> bool:
        link = self._load()["packets"].get(case_id)
        return bool(link and link.get("pinned"))

    def with_name_key(self, key: str) -> list[str]:
        """Records in use whose own name is this one. Used once, to carry
        over assignments that were made by written name."""

        state = self._load()
        return [
            pid
            for pid in self._lookups()["by_name"].get(key, ())
            if (state["patients"][pid].get("name_keys") or [""])[0] == key
        ]

    def counts(self) -> dict[str, int]:
        state = self._load()
        live = [pid for pid, packets in self._lookups()["by_patient"].items() if packets]
        return {
            "packets": len(state["packets"]),
            "patients": len(live),
            "placed_by_a_person": sum(
                1 for link in state["packets"].values() if link.get("pinned")
            ),
        }

    # ------------------------------------------------------------------
    # Automatic matching

    def needs_sync(self, case_id: str, patient: dict[str, Any] | None) -> bool:
        link = self._load()["packets"].get(case_id)
        mark = fingerprint(patient)
        if link is None:
            return bool(mark[0])
        return link.get("print") != mark

    def sync(self, lines: list[dict[str, Any]]) -> int:
        """Give every packet in ``lines`` its record. ``lines`` are
        ``{"case_id", "patient": {"name", "date_of_birth", "record_number"}}``.
        Packets already placed, whose name, birth date and number have not
        changed, cost a dictionary lookup. Returns how many were placed or
        moved. One write, however many packets."""

        waiting = [line for line in lines if self.needs_sync(line["case_id"], line.get("patient"))]
        if not waiting:
            return 0
        changed = 0
        with self._lock, store_for(self._root).exclusive("patients"):
            state = self._load(fresh=True)
            lookups = _lookups(state)
            for line in waiting:
                if _place(state, lookups, line["case_id"], line.get("patient") or {}):
                    changed += 1
            if changed:
                self._save(state)
        return changed

    def resolve(self, case_id: str, patient: dict[str, Any] | None) -> str | None:
        """The packet's record, placing the packet first if it is new or its
        name has changed."""

        if self.needs_sync(case_id, patient):
            self.sync([{"case_id": case_id, "patient": patient}])
        return self.patient_of(case_id)

    # ------------------------------------------------------------------
    # Possible matches

    def suggestions(
        self, patient_id: str | None, *, visible=None, limit: int = 3
    ) -> list[dict[str, Any]]:
        """Other records that may be the same person, best first.

        ``visible`` is a test on a record id: a person is only shown records
        they are allowed to see.
        """

        state = self._load()
        own = state["patients"].get(patient_id or "")
        if own is None:
            return []
        lookups = self._lookups()
        apart = lookups["apart"]
        wanted = _squash(own.get("name"))
        own_keys = set(own.get("name_keys") or [])
        own_records = {_squash_id(number) for number in own.get("record_numbers") or []}
        own_birth = _digits(own.get("date_of_birth"))
        matcher = difflib.SequenceMatcher(None, "", wanted) if wanted else None
        found: list[tuple[float, dict[str, Any]]] = []
        for pid, packets in lookups["by_patient"].items():
            if pid == patient_id or not packets or frozenset((pid, patient_id)) in apart:
                continue
            other = state["patients"].get(pid)
            if other is None:
                continue
            records = {_squash_id(number) for number in other.get("record_numbers") or []}
            same_record = bool(own_records & records)
            birth = _digits(other.get("date_of_birth"))
            births_differ = bool(own_birth and birth and own_birth != birth)
            same_name = bool(own_keys & set(other.get("name_keys") or []))
            score = 1.0 if same_name else 0.0
            if not same_name and matcher is not None:
                theirs = _squash(other.get("name"))
                if theirs and abs(len(theirs) - len(wanted)) <= 5:
                    matcher.set_seq1(theirs)
                    floor = ALIKE - 0.2
                    if matcher.real_quick_ratio() >= floor and matcher.quick_ratio() >= floor:
                        score = alike(own.get("name") or "", other.get("name") or "")
            if not same_record and (score < ALIKE or births_differ):
                continue
            if visible is not None and not visible(pid):
                continue
            same_birth = bool(own_birth and own_birth == birth)
            found.append(
                (
                    score + (1.0 if same_record else 0.0) + (0.5 if same_birth else 0.0),
                    {
                        "id": pid,
                        "name": other.get("name"),
                        "date_of_birth": other.get("date_of_birth"),
                        "record_numbers": list(other.get("record_numbers") or []),
                        "packets": len(packets),
                        "why": _why(same_name, same_record, same_birth, births_differ),
                    },
                )
            )
        found.sort(key=lambda item: (-item[0], item[1]["name"] or "", item[1]["id"]))
        return [entry for _score, entry in found[:limit]]

    # ------------------------------------------------------------------
    # What a person changes

    def merge(self, keep: str, other: str, *, by: str, case_id: str) -> dict[str, Any]:
        """Make ``other`` part of ``keep``: its packets move, and the names
        and numbers it was known by now lead to ``keep``."""

        if keep == other:
            raise PatientIndexError("These are already one record.")
        with self._lock, store_for(self._root).exclusive("patients"):
            state = self._load(fresh=True)
            target, source = _live(state, keep), _live(state, other)
            moves = []
            for packet, link in sorted(state["packets"].items()):
                if link["patient"] == other:
                    moves.append([packet, other, keep, bool(link.get("pinned"))])
                    link["patient"] = keep
                    # A person said so. The automatic match does not undo it.
                    link["pinned"] = True
            before = _snapshot(target)
            _absorb(target, source)
            source["merged_into"] = keep
            pair = sorted((keep, other))
            was_apart = pair in state["apart"]
            if was_apart:
                state["apart"].remove(pair)
            action = _action(
                state, "merge", by, case_id,
                moves=moves, patients=[keep, other], before={keep: before},
                was_apart=was_apart,
                text=_merge_text(source, target, len(moves)),
            )  # fmt: skip
            self._save(state)
            return action

    def move_out(self, case_id: str, patient: dict[str, Any] | None, *, by: str) -> dict[str, Any]:
        """Take one packet out of its record and give it a record of its own.
        The two records are noted as different people."""

        with self._lock, store_for(self._root).exclusive("patients"):
            state = self._load(fresh=True)
            link = state["packets"].get(case_id)
            if link is None:
                raise PatientIndexError("This packet is not in a patient record.")
            old = link["patient"]
            if sum(1 for item in state["packets"].values() if item["patient"] == old) < 2:
                raise PatientIndexError(
                    "This is the only packet in the record, so there is nothing to split."
                )
            origin = _live(state, old)
            mark = fingerprint(patient)
            new_id = _new_patient(state, patient or {}, mark)
            if not state["patients"][new_id].get("name"):
                state["patients"][new_id]["name"] = origin.get("name")
            moves = [[case_id, old, new_id, bool(link.get("pinned"))]]
            link.update(patient=new_id, pinned=True, print=mark)
            pair = sorted((old, new_id))
            state["apart"].append(pair)
            action = _action(
                state, "split", by, case_id,
                moves=moves, patients=[old, new_id], made=[new_id], apart=pair,
                text=f"Moved this packet out of the record of {origin.get('name') or 'a patient'}",
            )  # fmt: skip
            self._save(state)
            return action

    def place(self, case_id: str, patient: dict[str, Any] | None, to: str, *, by: str) -> dict:
        """Put one packet into a record a person chose. This is how a packet
        with no readable name gets a patient."""

        with self._lock, store_for(self._root).exclusive("patients"):
            state = self._load(fresh=True)
            target = _live(state, to)
            link = state["packets"].get(case_id)
            if link is not None and link["patient"] == to:
                raise PatientIndexError("This packet is already in that record.")
            if link is not None:
                raise PatientIndexError(
                    "This packet already has a record. Merge the two records instead."
                )
            state["packets"][case_id] = {
                "patient": to,
                "pinned": True,
                "print": fingerprint(patient),
            }
            action = _action(
                state, "place", by, case_id,
                moves=[[case_id, None, to, False]], patients=[to],
                text=f"Put this packet in the record of {target.get('name') or 'a patient'}",
            )  # fmt: skip
            self._save(state)
            return action

    def keep_apart(self, one: str, two: str, *, by: str, case_id: str) -> dict[str, Any]:
        """Note that two records are different people, so the question of
        merging them is not raised again."""

        if one == two:
            raise PatientIndexError("Choose two different records.")
        with self._lock, store_for(self._root).exclusive("patients"):
            state = self._load(fresh=True)
            first, second = _live(state, one), _live(state, two)
            pair = sorted((one, two))
            if pair in state["apart"]:
                raise PatientIndexError("These two are already noted as different people.")
            state["apart"].append(pair)
            action = _action(
                state, "apart", by, case_id,
                moves=[], patients=[one, two], apart=pair,
                text=(
                    f"Noted that {first.get('name') or 'this patient'} and "
                    f"{second.get('name') or 'another patient'} are different people"
                ),
            )  # fmt: skip
            self._save(state)
            return action

    def undo(self, action_id: str, *, by: str, case_id: str) -> dict[str, Any]:
        """Take back one merge, move or answer. Refused when something done
        since would be lost, with the reason."""

        with self._lock, store_for(self._root).exclusive("patients"):
            state = self._load(fresh=True)
            action = next((item for item in state["actions"] if item["id"] == action_id), None)
            if action is None or action["kind"] == "undo":
                raise PatientIndexError("This change is too old to undo here.")
            if action.get("undone"):
                raise PatientIndexError("This change was already undone.")
            for packet, _old, new, _pinned in action["moves"]:
                link = state["packets"].get(packet)
                if link is None or link["patient"] != new:
                    raise PatientIndexError(
                        "A packet has been moved again since. Undo the newer change first."
                    )
            for made in action.get("made") or []:
                others = [
                    packet
                    for packet, link in state["packets"].items()
                    if link["patient"] == made
                    and all(packet != move[0] for move in action["moves"])
                ]
                if others:
                    raise PatientIndexError(
                        "Other packets have joined the new record since. Move them first."
                    )
            for packet, old, _new, pinned in action["moves"]:
                if old is None:
                    del state["packets"][packet]
                else:
                    state["packets"][packet].update(patient=old, pinned=pinned)
            if action["kind"] == "merge":
                keep, other = action["patients"]
                state["patients"][other]["merged_into"] = None
                state["patients"][keep].update(action["before"][keep])
                if action.get("was_apart"):
                    state["apart"].append(sorted((keep, other)))
            for made in action.get("made") or []:
                state["patients"].pop(made, None)
            if action.get("apart") in state["apart"]:
                state["apart"].remove(action["apart"])
            action["undone"] = True
            undone = _action(
                state, "undo", by, case_id,
                moves=[[move[0], move[2], move[1], move[3]] for move in action["moves"]],
                patients=action["patients"], undoes=action_id,
                text=f"Undid: {action['text']}",
            )  # fmt: skip
            self._save(state)
            return {**undone, "undid": action}

    def actions_for(self, patient_id: str | None, case_id: str, *, limit: int = 3) -> list[dict]:
        """The newest changes people made that touch this record or packet
        and still stand, newest first."""

        found = []
        for action in reversed(self._load()["actions"]):
            if action["kind"] == "undo" or action.get("undone"):
                continue
            touches = (patient_id and patient_id in action["patients"]) or any(
                move[0] == case_id for move in action["moves"]
            )
            if touches:
                found.append(
                    {key: action[key] for key in ("id", "kind", "text", "by", "at", "case_id")}
                    | {"by_name": action.get("by_name"), "packets": len(action["moves"])}
                )
                if len(found) >= limit:
                    break
        return found

    def action(self, action_id: str) -> dict[str, Any] | None:
        return next((item for item in self._load()["actions"] if item["id"] == action_id), None)

    def keep_people(self, action_id: str, people: dict[str, list[str]]) -> None:
        """Remember who each record was assigned to before a merge, so an
        undo gives every record its own people back."""

        with self._lock, store_for(self._root).exclusive("patients"):
            state = self._load(fresh=True)
            for item in state["actions"]:
                if item["id"] == action_id:
                    item["people"] = people
                    self._save(state)
                    return

    def find(self, query: str, *, visible=None, limit: int = 8) -> tuple[list[dict], int]:
        """Records whose name, birth date or record number has every word of
        the search. The first ``limit`` by name, and how many there are."""

        words = query.lower().split()
        if not words:
            return [], 0
        state = self._load()
        found = []
        for pid, packets in self._lookups()["by_patient"].items():
            record = state["patients"].get(pid)
            if not packets or record is None:
                continue
            text = " ".join(
                [
                    record.get("name") or "",
                    record.get("date_of_birth") or "",
                    *(record.get("record_numbers") or []),
                ]
            ).lower()
            if all(word in text for word in words) and (visible is None or visible(pid)):
                found.append(self.get(pid))
        found.sort(key=lambda row: ((row["name"] or "").lower(), row["id"]))
        return found[:limit], len(found)

    def set_signer(self, action_id: str, name: str | None) -> None:
        """Keep the printed name of the person beside their account name."""

        if not name:
            return
        with self._lock, store_for(self._root).exclusive("patients"):
            state = self._load(fresh=True)
            for item in state["actions"]:
                if item["id"] == action_id:
                    item["by_name"] = name
                    self._save(state)
                    return


# ----------------------------------------------------------------------
# Working on the state


def _lookups(state: dict[str, Any]) -> dict[str, Any]:
    by_patient: dict[str, list[str]] = {}
    for packet, link in state["packets"].items():
        by_patient.setdefault(link["patient"], []).append(packet)
    by_name: dict[str, list[str]] = {}
    by_record: dict[str, list[str]] = {}
    for pid, record in state["patients"].items():
        if record.get("merged_into"):
            continue
        for key in record.get("name_keys") or []:
            by_name.setdefault(key, []).append(pid)
        for number in record.get("record_numbers") or []:
            by_record.setdefault(_squash_id(number), []).append(pid)
    return {
        "by_patient": by_patient,
        "by_name": by_name,
        "by_record": by_record,
        "apart": {frozenset(pair) for pair in state["apart"]},
    }


def _live(state: dict[str, Any], patient_id: str) -> dict[str, Any]:
    record = state["patients"].get(patient_id)
    if record is None or record.get("merged_into"):
        raise PatientIndexError(
            "That patient record has changed since the page was loaded. Reload and try again."
        )
    return record


def _snapshot(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "name_keys": list(record.get("name_keys") or []),
        "record_numbers": list(record.get("record_numbers") or []),
        "date_of_birth": record.get("date_of_birth"),
    }


def _absorb(target: dict[str, Any], source: dict[str, Any]) -> None:
    keys = list(dict.fromkeys([*(target.get("name_keys") or []), *(source.get("name_keys") or [])]))
    numbers = list(
        dict.fromkeys(
            [*(target.get("record_numbers") or []), *(source.get("record_numbers") or [])]
        )
    )
    target["name_keys"] = keys[:_MAX_NAMES]
    target["record_numbers"] = numbers[:_MAX_RECORD_NUMBERS]
    target["date_of_birth"] = target.get("date_of_birth") or source.get("date_of_birth")


def _merge_text(source: dict[str, Any], target: dict[str, Any], packets: int) -> str:
    count = f"{packets} packet" + ("" if packets == 1 else "s")
    one, two = source.get("name") or "a patient", target.get("name") or "a patient"
    if name_key(one) == name_key(two):
        return f"Merged two records of {two} into one ({count} moved)"
    return f"Merged the record of {one} into the record of {two} ({count} moved)"


def _action(state: dict[str, Any], kind: str, by: str, case_id: str, **more: Any) -> dict:
    action = {
        "id": "pa-" + secrets.token_hex(6),
        "kind": kind,
        "by": by,
        "at": _now(),
        "case_id": case_id,
        **more,
    }
    state["actions"].append(action)
    return action


def _new_patient(
    state: dict[str, Any],
    patient: dict[str, Any],
    mark: list[str],
    lookups: dict[str, Any] | None = None,
) -> str:
    patient_id = "pt-" + secrets.token_hex(6)
    while patient_id in state["patients"]:
        patient_id = "pt-" + secrets.token_hex(6)
    record = patient.get("record_number")
    state["patients"][patient_id] = {
        "name": patient.get("name"),
        "name_keys": [mark[0]] if mark[0] else [],
        "date_of_birth": patient.get("date_of_birth") if mark[1] else None,
        "record_numbers": [record] if record and mark[2] else [],
    }
    if lookups is not None:
        if mark[0]:
            lookups["by_name"].setdefault(mark[0], []).append(patient_id)
        if mark[2]:
            lookups["by_record"].setdefault(mark[2], []).append(patient_id)
    return patient_id


def _fits(record: dict[str, Any], mark: list[str], name: str | None) -> float:
    """How well a packet fits a record: 0 when it does not, higher the more
    of name, birth date and record number agree."""

    key, birth, number = mark
    theirs = _digits(record.get("date_of_birth"))
    if birth and theirs and birth != theirs:
        return 0.0
    same_birth = bool(birth and birth == theirs)
    numbers = {_squash_id(item) for item in record.get("record_numbers") or []}
    same_number = bool(number and number in numbers)
    numbers_differ = bool(number and numbers and not same_number)
    if key and key in (record.get("name_keys") or []):
        if numbers_differ and not same_birth:
            return 0.0
        return 1.0 + (2.0 if same_birth else 0.0) + (2.0 if same_number else 0.0)
    if key and same_number and alike(name or "", record.get("name") or "") >= ALIKE:
        return 0.5 + (2.0 if same_birth else 0.0) + 2.0
    return 0.0


def _match(
    state: dict[str, Any], lookups: dict[str, Any], mark: list[str], name: str | None,
    *, skip: str | None = None,
) -> str | None:  # fmt: skip
    candidates = dict.fromkeys(
        [
            *lookups["by_name"].get(mark[0], ()),
            *(lookups["by_record"].get(mark[2], ()) if mark[2] else ()),
        ]
    )
    scored = []
    for pid in candidates:
        if pid == skip:
            continue
        record = state["patients"].get(pid)
        if record is None or record.get("merged_into"):
            continue
        score = _fits(record, mark, name)
        if score > 0:
            scored.append((score, pid))
    if not scored:
        return None
    scored.sort(reverse=True)
    if len(scored) > 1 and scored[0][0] == scored[1][0]:
        # Two records fit equally well. A person decides, not the software.
        return None
    return scored[0][1]


def _learn(
    lookups: dict[str, Any], record: dict[str, Any], pid: str, patient: dict, mark: list[str]
) -> None:
    """A packet that joined a record adds what it knows to the record."""

    keys = record.setdefault("name_keys", [])
    if mark[0] and mark[0] not in keys and len(keys) < _MAX_NAMES:
        keys.append(mark[0])
        lookups["by_name"].setdefault(mark[0], []).append(pid)
    if not record.get("date_of_birth") and mark[1]:
        record["date_of_birth"] = patient.get("date_of_birth")
    numbers = record.setdefault("record_numbers", [])
    if mark[2] and mark[2] not in {_squash_id(item) for item in numbers}:
        if len(numbers) < _MAX_RECORD_NUMBERS:
            numbers.append(patient.get("record_number"))
            lookups["by_record"].setdefault(mark[2], []).append(pid)
    if not record.get("name"):
        record["name"] = patient.get("name")


def _forget(lookups: dict[str, Any], record: dict[str, Any], pid: str) -> None:
    for key in record.get("name_keys") or []:
        if pid in lookups["by_name"].get(key, []):
            lookups["by_name"][key].remove(pid)
    for number in record.get("record_numbers") or []:
        squashed = _squash_id(number)
        if pid in lookups["by_record"].get(squashed, []):
            lookups["by_record"][squashed].remove(pid)


def _place(state: dict[str, Any], lookups: dict[str, Any], case_id: str, patient: dict) -> bool:
    """Place one packet, or move it after its name changed. True when the
    state changed."""

    mark = fingerprint(patient)
    name = patient.get("name")
    link = state["packets"].get(case_id)
    if link is not None and link.get("print") == mark:
        return False
    by_patient = lookups["by_patient"]
    if link is None:
        if not mark[0]:
            return False
        found = _match(state, lookups, mark, name)
        if found is None:
            found = _new_patient(state, patient, mark, lookups)
        else:
            _learn(lookups, state["patients"][found], found, patient, mark)
        state["packets"][case_id] = {"patient": found, "print": mark, "pinned": False}
        by_patient.setdefault(found, []).append(case_id)
        return True
    link["print"] = mark
    if link.get("pinned"):
        # A person put this packet here. A corrected name does not move it.
        return True
    current = link["patient"]
    record = state["patients"].get(current) or {}
    alone = len(by_patient.get(current, [])) <= 1
    if not mark[0]:
        # The name was taken away. The packet no longer names a patient.
        del state["packets"][case_id]
        by_patient[current].remove(case_id)
        if alone:
            _forget(lookups, record, current)
            state["patients"].pop(current, None)
        return True
    if not alone and _fits(record, mark, name) > 0:
        _learn(lookups, record, current, patient, mark)
        return True
    found = _match(state, lookups, mark, name, skip=current)
    if found is None and alone:
        # Its own record, with a corrected name: the record is renamed, so
        # the people assigned to it keep it.
        _forget(lookups, record, current)
        record.update(
            name=name,
            name_keys=[mark[0]],
            date_of_birth=patient.get("date_of_birth"),
            record_numbers=[patient["record_number"]] if mark[2] else [],
        )
        lookups["by_name"].setdefault(mark[0], []).append(current)
        if mark[2]:
            lookups["by_record"].setdefault(mark[2], []).append(current)
        return True
    if found is None:
        found = _new_patient(state, patient, mark, lookups)
    else:
        _learn(lookups, state["patients"][found], found, patient, mark)
    link["patient"] = found
    by_patient[current].remove(case_id)
    by_patient.setdefault(found, []).append(case_id)
    if alone:
        _forget(lookups, record, current)
        state["patients"].pop(current, None)
    return True


def _why(same_name: bool, same_record: bool, same_birth: bool, births_differ: bool) -> str:
    if same_record and same_name:
        return "Same name and record number"
    if same_record:
        text = "Same record number, different name"
        return text + " and date of birth" if births_differ else text
    if same_name and same_birth:
        return "Same name and date of birth, different record number"
    if same_name:
        return "Same name, different record number"
    return "The name is close" + (" and the date of birth is the same" if same_birth else "")


def report(lines: list[dict[str, Any]]) -> dict[str, Any]:
    """What the index would hold for these packets, without saving anything.
    Used to say how existing data carries over before a deploy."""

    state = _empty()
    lookups = _lookups(state)
    names: dict[str, set[str]] = {}
    unnamed = 0
    for line in lines:
        patient = line.get("patient") or {}
        if not fingerprint(patient)[0]:
            unnamed += 1
            continue
        _place(state, lookups, line["case_id"], patient)
        names.setdefault(fingerprint(patient)[0], set()).add(
            state["packets"][line["case_id"]]["patient"]
        )
    live = {pid: packets for pid, packets in lookups["by_patient"].items() if packets}
    return {
        "packets": len(lines),
        "packets_without_a_name": unnamed,
        "patients": len(live),
        "patients_with_more_than_one_packet": sum(
            1 for packets in live.values() if len(packets) > 1
        ),
        "written_names": len(names),
        # One written name that is now more than one person.
        "names_kept_apart": sum(1 for found in names.values() if len(found) > 1),
    }
