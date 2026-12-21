"""Which patients each person may see.

A nurse, a doctor or an adjuster sees only the patients an admin has assigned
to them. An admin sees every patient, so they can follow up on anyone's work,
and so does an account an admin has marked as seeing all patients (a charge
nurse, a medical director, a demo sign-in).

Two things can be assigned:

* **A patient**, by the id of their record in the patient index
  (``medextract.patientindex``). Every packet of that patient follows, the
  ones added later too, and the ones a person merges in.
* **One packet**, by its id. This is how a person keeps the packet they added
  themselves before its patient is assigned to anyone, and how a packet with
  no readable name can be given to someone.

The rule is checked on the server for every request that names a packet, and
the list of packets is cut down before it is sent. Hiding a row on the screen
is not the control.

Assignments made before the index existed were kept by written name. They
are carried over once: each name becomes the record or records that carry it,
so nobody loses a patient (``carry_over``). Assignments are kept in the
review store (the encrypted database in the Docker stack), and each change is
written to the access log.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

from medextract.patientindex import is_patient_id
from medextract.store import store_for

# How many people one patient or packet can be assigned to.
MAX_PEOPLE = 20


class AssignmentError(ValueError):
    """An assignment that cannot be made, with the reason for the person."""


class Assignments:
    """Who is assigned to which patient and packet."""

    # Not a valid case id, so it can never collide with a case.
    _KEY = ".assignments"
    _CACHE_SECONDS = 2.0

    def __init__(self, root: Path) -> None:
        self._root = root
        self._kept: tuple[float, dict[str, dict[str, list[str]]]] | None = None
        self._by_name = False
        self._lock = threading.Lock()

    def _load(self, *, fresh: bool = False) -> dict[str, dict[str, list[str]]]:
        kept = self._kept
        if not fresh and kept and time.monotonic() - kept[0] < self._CACHE_SECONDS:
            return kept[1]
        found = store_for(self._root).read(self._KEY, "route")
        try:
            data = json.loads(found[0]) if found else {}
        except ValueError:
            data = {}
        state = {
            kind: {
                str(key): sorted({str(name) for name in names})
                for key, names in (data.get(kind) or {}).items()
                if isinstance(names, list) and names
            }
            for kind in ("patients", "packets", "names")
        }
        self._kept = (time.monotonic(), state)
        self._by_name = any(not is_patient_id(key) for key in state["patients"])
        return state

    def by_name(self) -> bool:
        """Whether some assignments are still kept by written name, from
        before the patient index. See ``carry_over``."""

        self._load()
        return self._by_name

    def carry_over(self, records_named) -> int:
        """Move assignments made by written name onto patient records.

        ``records_named`` gives the record ids that carry a name. A name
        shared by two records gives its people both, because until now they
        saw both. A name no packet carries is set aside under ``names``: it
        opens nothing, and nothing is thrown away. Returns how many names
        were carried over."""

        store = store_for(self._root)
        moved = 0
        with self._lock, store.exclusive("assignments"):
            state = self._load(fresh=True)
            for key in [key for key in state["patients"] if not is_patient_id(key)]:
                people = state["patients"].pop(key)
                found = list(records_named(key))
                for record in found:
                    already = state["patients"].get(record, [])
                    state["patients"][record] = sorted({*already, *people})
                if found:
                    moved += 1
                else:
                    state["names"][key] = sorted({*state["names"].get(key, []), *people})
            store.write(self._KEY, "route", json.dumps(state, sort_keys=True))
            self._kept = (time.monotonic(), state)
            self._by_name = False
        return moved

    def set_patient_people(self, patient: str, people: list[str]) -> None:
        """Replace who a patient record is assigned to. Used when records
        are merged or split, and when that is undone."""

        store = store_for(self._root)
        with self._lock, store.exclusive("assignments"):
            state = self._load(fresh=True)
            kept = sorted(set(people))[:MAX_PEOPLE]
            if kept:
                state["patients"][patient] = kept
            else:
                state["patients"].pop(patient, None)
            store.write(self._KEY, "route", json.dumps(state, sort_keys=True))
            self._kept = (time.monotonic(), state)

    def patient_people(self, key: str | None) -> list[str]:
        return list(self._load()["patients"].get(key, [])) if key else []

    def packet_people(self, case_id: str) -> list[str]:
        return list(self._load()["packets"].get(case_id, []))

    def assigned(self, username: str, case_id: str, patient: str | None) -> bool:
        """Whether this person is assigned to the packet or to its patient."""

        state = self._load()
        if username in state["packets"].get(case_id, ()):
            return True
        return bool(patient) and username in state["patients"].get(patient, ())

    def change(
        self,
        username: str,
        *,
        patients: list[str] | tuple[str, ...] = (),
        packets: list[str] | tuple[str, ...] = (),
        assign: bool = True,
    ) -> int:
        """Assign one person to patients and packets, or take them off.
        Returns how many assignments changed. One step across every process."""

        store = store_for(self._root)
        changed = 0
        with self._lock, store.exclusive("assignments"):
            state = self._load(fresh=True)
            for kind, keys in (("patients", patients), ("packets", packets)):
                for key in dict.fromkeys(keys):
                    people = set(state[kind].get(key, []))
                    if assign == (username in people):
                        continue
                    if assign and len(people) >= MAX_PEOPLE:
                        raise AssignmentError(
                            f"A patient can be assigned to at most {MAX_PEOPLE} people."
                        )
                    people.add(username) if assign else people.discard(username)
                    changed += 1
                    if people:
                        state[kind][key] = sorted(people)
                    else:
                        state[kind].pop(key, None)
            if changed:
                store.write(self._KEY, "route", json.dumps(state, sort_keys=True))
            self._kept = (time.monotonic(), state)
        return changed

    def count(self, username: str) -> int:
        """How many patients and single packets this person is assigned to."""

        state = self._load()
        return sum(username in people for kind in state.values() for people in kind.values())

    def remove_person(self, username: str) -> int:
        """Take one person off every patient and packet, when their account
        is removed or becomes an admin's. Returns how many were taken off."""

        store = store_for(self._root)
        with self._lock, store.exclusive("assignments"):
            state = self._load(fresh=True)
            taken = 0
            for kind in state.values():
                for key in [key for key, people in kind.items() if username in people]:
                    left = [name for name in kind[key] if name != username]
                    taken += 1
                    if left:
                        kind[key] = left
                    else:
                        del kind[key]
            if taken:
                store.write(self._KEY, "route", json.dumps(state, sort_keys=True))
            self._kept = (time.monotonic(), state)
        return taken


def patient_rows(lines: list[dict[str, Any]], assignments: Assignments) -> list[dict[str, Any]]:
    """One row per patient for the assignment screen, from the packet list.

    ``lines`` are ``{"case_id", "title", "patient"}``. A packet with no
    readable name is its own row, assigned by packet.
    """

    rows: dict[str, dict[str, Any]] = {}
    for line in lines:
        patient = line.get("patient") or {}
        key = patient.get("key")
        row_id = f"patient:{key}" if key else f"packet:{line['case_id']}"
        row = rows.get(row_id)
        if row is None:
            row = rows[row_id] = {
                "id": row_id,
                "kind": "patient" if key else "packet",
                "key": key or line["case_id"],
                "name": patient.get("name") if key else None,
                "title": None if key else line.get("title"),
                "date_of_birth": patient.get("date_of_birth"),
                "record_number": patient.get("record_number"),
                "packets": 0,
                "case_ids": [],
                "people": (
                    assignments.patient_people(key)
                    if key
                    else assignments.packet_people(line["case_id"])
                ),
                "packet_people": {},
            }
        if key and not row["name"]:
            # A packet with no readable name that a person put in the record.
            row["name"] = patient.get("name")
        row["packets"] += 1
        row["case_ids"].append(line["case_id"])
        if key:
            # People who hold one packet of this patient without the patient.
            for name in assignments.packet_people(line["case_id"]):
                if name not in row["people"]:
                    row["packet_people"][name] = row["packet_people"].get(name, 0) + 1
    return sorted(
        rows.values(), key=lambda row: ((row["name"] or row["title"] or "").lower(), row["id"])
    )


def matches(row: dict[str, Any], query: str) -> bool:
    """Whether a row answers a search by name, record number or birth date."""

    words = query.lower().split()
    text = " ".join(
        str(row.get(field) or "")
        for field in ("name", "title", "record_number", "date_of_birth")
    ).lower()
    return all(word in text for word in words)
