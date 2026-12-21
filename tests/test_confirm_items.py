"""A reviewer can settle packet check and opioid findings, like history checks.

Settling records who looked. It never removes a finding, never moves the
opioid total and never clears a medication rule.
"""

from medextract.checks import check_key
from medextract.opioids import opioid_checks, opioid_view, with_settled_opioids
from medextract.packet import check_packet, packet_checks, with_settled_packet
from medextract.record import build_record
from test_clinical_rules import _case, _line
from test_history import _history_client

DUPES = "/api/cases/dupes-chen-knee"
MORENO = "/api/cases/history-moreno-back"


def _packet_marks(packet):
    return [
        item["check"]
        for part in ("other_patient", "missing", "near")
        for item in packet[part]
    ]


def test_every_packet_finding_has_its_own_key_and_starts_open(sample_extractions):
    by_id, _destination = sample_extractions
    packet = check_packet(by_id["dupes-chen-knee"])
    checks = packet_checks(packet)
    assert len(checks) == packet["attention"] > 0
    assert len({item["key"] for item in checks}) == len(checks)
    marked = with_settled_packet(packet, {})
    assert marked["attention"] == packet["attention"]
    assert marked["settled_checks"] == 0
    assert all(not mark["settled"] for mark in _packet_marks(marked))
    # Copies need no decision, so they carry no check.
    assert all("check" not in item for item in marked["copies"])


def test_settling_a_packet_finding_counts_down_and_names_the_person(
    tmp_path, sample_extractions
):
    _by_id, destination = sample_extractions
    client = _history_client(tmp_path, destination)
    packet = client.get(DUPES).json()["packet"]
    before = packet["attention"]
    first = _packet_marks(packet)[0]
    body = client.post(f"{DUPES}/checks", json={"key": first["key"], "action": "confirm"}).json()
    after = body["packet"]
    assert after["attention"] == before - 1
    assert after["settled_checks"] == 1
    mark = next(item for item in _packet_marks(after) if item["key"] == first["key"])
    assert mark["settled"] and mark["settled_by"] == "nurse" and mark["settled_at"]
    assert body["event"]["action"] == "confirm_check"
    assert body["event"]["new_value"].startswith("Packet check: ")
    # Nothing was removed from the packet check.
    for part in ("other_patient", "missing", "near", "copies"):
        assert len(after[part]) == len(packet[part])
    # Taking it back opens it again.
    reopened = client.post(
        f"{DUPES}/checks", json={"key": first["key"], "action": "reopen"}
    ).json()["packet"]
    assert reopened["attention"] == before and reopened["settled_checks"] == 0


def test_a_settled_packet_finding_leaves_the_record_open_items(tmp_path, sample_extractions):
    _by_id, destination = sample_extractions
    client = _history_client(tmp_path, destination)
    reviews = tmp_path / "review"

    def packet_items():
        record = build_record(
            "dupes-chen-knee", exported_by="nurse", outputs=destination, reviews=reviews
        )
        return [item for item in record["open_items"] if item["kind"] == "Packet check"]

    before = packet_items()
    first = _packet_marks(client.get(DUPES).json()["packet"])[0]
    client.post(f"{DUPES}/checks", json={"key": first["key"], "action": "confirm"})
    assert len(packet_items()) == len(before) - 1


def test_an_adjuster_can_see_but_not_settle(tmp_path, sample_extractions):
    _by_id, destination = sample_extractions
    adjuster = _history_client(tmp_path, destination, user="adjuster")
    first = _packet_marks(adjuster.get(DUPES).json()["packet"])[0]
    refused = adjuster.post(f"{DUPES}/checks", json={"key": first["key"], "action": "confirm"})
    assert refused.status_code == 403


def test_opioid_findings_each_get_a_check():
    case = _case(
        _line("Oxycodone 30 mg by mouth every 6 hours.")
        + _line("Morphine 5 mL by mouth twice daily.")
        + _line("Lorazepam 1 mg by mouth at bedtime.")
    )
    view = opioid_view(case)
    checks = opioid_checks(view)
    parts = [item["part"] for item in checks]
    assert parts.count("total") == 1
    assert parts.count("uncounted") == len(view["uncounted"]) == 1
    assert parts.count("sedative") == len(view["sedatives"]) == 1
    assert len({item["key"] for item in checks}) == len(checks)
    marked = with_settled_opioids(view, {})
    assert marked["attention"] == len(checks) and marked["settled_checks"] == 0


def test_settling_an_opioid_finding_never_moves_the_total():
    case = _case(_line("Oxycodone 30 mg by mouth every 6 hours."))
    view = opioid_view(case)
    total = next(item for item in opioid_checks(view) if item["part"] == "total")
    marked = with_settled_opioids(view, {total["key"]: {"by": "nurse", "at": "2026-12-17"}})
    assert marked["attention"] == 0 and marked["settled_checks"] == 1
    assert marked["total_mme"] == view["total_mme"] and marked["level"] == view["level"]


def test_a_changed_dose_brings_a_settled_opioid_total_back():
    first = opioid_view(_case(_line("Oxycodone 30 mg by mouth every 6 hours.")))
    second = opioid_view(_case(_line("Oxycodone 40 mg by mouth every 6 hours.")))
    key = next(item["key"] for item in opioid_checks(first) if item["part"] == "total")
    marked = with_settled_opioids(second, {key: {"by": "nurse", "at": "2026-12-17"}})
    assert marked["attention"] == 1


def test_a_case_with_no_opioid_has_no_opioid_checks():
    assert opioid_checks(opioid_view(_case(_line("Lisinopril 10 mg by mouth daily.")))) == []


def test_settling_an_opioid_finding_in_the_app_keeps_the_rule_flag(tmp_path, sample_extractions):
    _by_id, destination = sample_extractions
    client = _history_client(tmp_path, destination)
    detail = client.get(MORENO).json()
    checks = detail["opioids"]["checks"]
    assert checks, "the sample case should raise at least one opioid finding"
    flags = [item for item in detail["findings"]["findings"] if item["status"] == "flag"]
    for item in checks:
        body = client.post(f"{MORENO}/checks", json={"key": item["key"], "action": "confirm"})
        assert body.status_code == 200
    after = client.get(MORENO).json()
    assert after["opioids"]["attention"] == 0
    assert after["opioids"]["settled_checks"] == len(checks)
    assert after["opioids"]["total_mme"] == detail["opioids"]["total_mme"]
    still = [item for item in after["findings"]["findings"] if item["status"] == "flag"]
    assert len(still) == len(flags)
    # Starting the review over reopens every check.
    reset = client.post(f"{MORENO}/reset").json()
    assert reset["opioids"]["settled_checks"] == 0


def test_history_and_packet_keys_never_collide():
    assert check_key("gabapentin", 2, "x") != check_key("packet missing", 2, "x")
