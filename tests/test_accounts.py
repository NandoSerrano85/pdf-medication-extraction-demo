"""The admin's account screen, and changing your own password."""

import time

from fastapi.testclient import TestClient

from medextract.auth import UserStore, totp_code
from test_auth import _log
from test_second_step import PASSWORD, _app, _sign_in


def _admin(tmp_path):
    client, secret = _app(tmp_path)
    assert _sign_in(client, username="boss").status_code == 200
    return client, secret


def _new(client):
    return TestClient(client.app)


def _login(client, username, password, secret):
    return client.post(
        "/api/login",
        json={"username": username, "password": password, "code": totp_code(secret)},
    )


def test_an_admin_adds_an_account_that_can_sign_in_with_password_and_code(tmp_path):
    admin, _secret = _admin(tmp_path)
    made = admin.post(
        "/api/accounts", json={"username": "Dana.R", "name": "Dana Reyes", "role": "adjuster"}
    )
    assert made.status_code == 200
    body = made.json()
    assert body["username"] == "dana.r" and len(body["password"]) >= 20
    assert body["totp_uri"].startswith("otpauth://totp/MedExtract%3Adana.r?secret=")

    person = _new(admin)
    # The password alone is not enough: every new account has a code.
    alone = person.post("/api/login", json={"username": "dana.r", "password": body["password"]})
    assert alone.status_code == 401
    assert _login(person, "dana.r", body["password"], body["totp_secret"]).status_code == 200
    assert person.get("/api/me").json()["user"]["role"] == "adjuster"

    rows = {row["username"]: row for row in admin.get("/api/accounts").json()["accounts"]}
    assert rows["dana.r"]["source"] == "screen" and rows["dana.r"]["second_step"] is True
    # The log says who added whom, and holds neither the password nor the secret.
    log = _log(tmp_path)
    added = next(e for e in log if e["action"] == "account_added")
    assert added["user"] == "boss" and added["detail"] == "dana.r"
    assert body["password"] not in str(log) and body["totp_secret"] not in str(log)


def test_what_is_stored_holds_no_readable_password(tmp_path):
    admin, _secret = _admin(tmp_path)
    body = admin.post("/api/accounts", json={"username": "dana", "role": "adjuster"}).json()
    stored = "".join(
        path.read_text(encoding="utf-8", errors="replace")
        for path in (tmp_path / "review").iterdir()
        if path.is_file()
    )
    assert body["password"] not in stored


def test_bad_new_accounts_are_refused_with_the_reason(tmp_path):
    admin, _secret = _admin(tmp_path)

    def add(username, role="adjuster"):
        return admin.post("/api/accounts", json={"username": username, "role": role})

    assert "already taken" in add("temp").json()["detail"]
    assert "username is 3 to 32" in add("a b").json()["detail"]
    assert add("newperson", role="owner").json()["detail"] == "Unknown role."
    assert all(add(name).status_code == 422 for name in ("x", "../etc", "UPPER CASE"))


def test_only_the_admin_can_manage_accounts(tmp_path):
    client, secret = _app(tmp_path)
    assert _sign_in(client, totp_code(secret)).status_code == 200
    sneaky = {"username": "sneaky", "role": "admin"}
    assert client.post("/api/accounts", json=sneaky).status_code == 403
    assert client.post("/api/accounts/boss", json={"action": "disable"}).status_code == 403
    assert _new(client).post("/api/accounts", json=sneaky).status_code == 401


def test_turning_an_account_off_signs_the_person_out_and_keeps_them_out(tmp_path):
    admin, secret = _admin(tmp_path)
    person = _new(admin)
    assert _sign_in(person, totp_code(secret)).status_code == 200
    assert admin.post("/api/accounts/temp", json={"action": "disable"}).status_code == 200
    # The open session stops working, and so does a new sign-in.
    assert person.get("/api/me").status_code == 401
    again = _new(admin).post("/api/login", json={"username": "temp", "password": PASSWORD})
    assert again.status_code == 401 and "x-second-step" not in again.headers
    rows = {row["username"]: row for row in admin.get("/api/accounts").json()["accounts"]}
    assert rows["temp"]["disabled"] is True
    # Turned back on, the same password and code work again.
    assert admin.post("/api/accounts/temp", json={"action": "enable"}).status_code == 200
    assert _new(admin).post(
        "/api/login", json={"username": "temp", "password": PASSWORD}
    ).headers.get("x-second-step") == "code"
    actions = [e["action"] for e in _log(tmp_path)]
    assert "account_disabled" in actions and "account_enabled" in actions


def test_an_admin_cannot_lock_everyone_out(tmp_path):
    admin, _secret = _admin(tmp_path)
    own = admin.post("/api/accounts/boss", json={"action": "disable"})
    assert own.status_code == 422 and "your own account" in own.json()["detail"]
    # A second admin cannot turn off the last other admin and then be the
    # only one left to be turned off: the store refuses the last admin.
    store = UserStore(tmp_path / "users.yaml", root=tmp_path / "review")
    try:
        store.set_disabled("boss", True)
    except ValueError as exc:
        assert "last admin" in str(exc)
    else:
        raise AssertionError("the last admin was turned off")
    assert admin.post("/api/accounts/nobody", json={"action": "disable"}).status_code == 422


def test_resetting_a_password_or_code_replaces_the_old_one_at_once(tmp_path):
    admin, secret = _admin(tmp_path)
    person = _new(admin)
    assert _sign_in(person, totp_code(secret)).status_code == 200

    new_password = admin.post("/api/accounts/temp", json={"action": "reset_password"}).json()[
        "password"
    ]
    assert person.get("/api/me").status_code == 401
    assert new_password != PASSWORD
    old = _new(admin).post("/api/login", json={"username": "temp", "password": PASSWORD})
    assert old.status_code == 401 and "x-second-step" not in old.headers

    new_secret = admin.post("/api/accounts/temp", json={"action": "reset_code"}).json()[
        "totp_secret"
    ]
    assert new_secret != secret
    store = UserStore(tmp_path / "users.yaml", root=tmp_path / "review")
    assert store.totp_secret("temp") == new_secret
    assert store.authenticate("temp", new_password) is not None
    actions = [e["action"] for e in _log(tmp_path)]
    assert "account_password_reset" in actions and "account_code_reset" in actions
    assert new_password not in str(_log(tmp_path)) and new_secret not in str(_log(tmp_path))


def test_a_person_changes_their_own_password_under_the_rules(tmp_path):
    client, secret = _app(tmp_path)
    assert _sign_in(client, totp_code(secret)).status_code == 200

    def change(current, new):
        return client.post("/api/me/password", json={"current": current, "new": new})

    wrong = change("not it", "four quiet otters sing")
    assert "current password is wrong" in wrong.json()["detail"]
    assert "at least 12" in change(PASSWORD, "short").json()["detail"]
    assert "not using now" in change(PASSWORD, PASSWORD).json()["detail"]
    assert change(PASSWORD, "four quiet otters sing").status_code == 200

    store = UserStore(tmp_path / "users.yaml", root=tmp_path / "review")
    assert store.authenticate("temp", PASSWORD) is None
    assert store.authenticate("temp", "four quiet otters sing") is not None
    # The code set up in the accounts file still belongs to the account.
    assert store.totp_secret("temp") == secret
    log = _log(tmp_path)
    assert [e["action"] for e in log if e["action"].startswith("password_")] == [
        "password_change_refused", "password_change_refused", "password_change_refused",
        "password_changed",
    ]  # fmt: skip
    assert "four quiet otters sing" not in str(log)
    signed_out = _new(client).post("/api/me/password", json={"current": "a", "new": "b"})
    assert signed_out.status_code == 401


def _rows(admin):
    return {row["username"]: row for row in admin.get("/api/accounts").json()["accounts"]}


def _add(admin, username, role):
    made = admin.post("/api/accounts", json={"username": username, "role": role})
    assert made.status_code == 200
    return made.json()


def test_changing_a_role_takes_effect_at_once_and_is_logged(tmp_path):
    admin, secret = _admin(tmp_path)
    person = _new(admin)
    assert _sign_in(person, totp_code(secret)).status_code == 200
    assert "review" in person.get("/api/me").json()["user"]["permissions"]

    changed = admin.post("/api/accounts/temp", json={"action": "set_role", "role": "adjuster"})
    assert changed.status_code == 200
    assert changed.json()["was"] == "clinician" and changed.json()["role"] == "adjuster"
    # The open session ends, so nothing goes on under the old role.
    assert person.get("/api/me").status_code == 401
    # Sessions from the second of the change are ended too, so wait it out.
    time.sleep(1.1)
    again = _new(admin)
    assert _sign_in(again, totp_code(secret, step=_next_step())).status_code == 200
    me = again.get("/api/me").json()["user"]
    assert me["role"] == "adjuster" and "review" not in me["permissions"]
    entry = next(e for e in _log(tmp_path) if e["action"] == "account_role_changed")
    assert entry["user"] == "boss" and entry["detail"] == "temp: adjuster"


def _next_step():
    return int(time.time() // 30) + 1


def test_a_role_change_that_cannot_be_made_is_refused_with_the_reason(tmp_path):
    admin, _secret = _admin(tmp_path)

    def role(username, value):
        return admin.post(f"/api/accounts/{username}", json={"action": "set_role", "role": value})

    assert role("temp", "owner").json()["detail"] == "Unknown role."
    assert "already has this role" in role("temp", "clinician").json()["detail"]
    assert "your own account" in role("boss", "clinician").json()["detail"]
    assert role("nobody", "doctor").status_code == 422
    assert admin.post("/api/accounts/temp", json={"action": "set_role"}).status_code == 422
    # The last admin keeps the role, whoever asks.
    store = UserStore(tmp_path / "users.yaml", root=tmp_path / "review")
    for attempt in (lambda: store.set_role("boss", "doctor"), lambda: store.remove("boss")):
        try:
            attempt()
        except ValueError as exc:
            assert "last admin" in str(exc)
        else:
            raise AssertionError("the last admin was lost")
    assert _rows(admin)["boss"]["role"] == "admin"


def test_a_second_admin_can_be_demoted_or_removed_but_not_both_admins(tmp_path):
    admin, _secret = _admin(tmp_path)
    _add(admin, "second", "admin")
    store = UserStore(tmp_path / "users.yaml", root=tmp_path / "review")
    store.set_role("boss", "clinician")
    try:
        store.set_role("second", "clinician")
    except ValueError as exc:
        assert "last admin" in str(exc)
    else:
        raise AssertionError("no admin was left")
    # An admin that is turned off does not count as one who can sign in.
    store.set_role("boss", "admin")
    store.set_disabled("second", True)
    try:
        store.remove("boss")
    except ValueError as exc:
        assert "last admin" in str(exc)
    else:
        raise AssertionError("no admin was left")
    assert store.remove("second")["removed"] is True


def test_removing_an_account_keeps_the_person_on_record_and_out(tmp_path):
    admin, secret = _admin(tmp_path)
    person = _new(admin)
    assert _sign_in(person, totp_code(secret)).status_code == 200
    own = admin.post("/api/accounts/boss", json={"action": "remove"})
    assert own.status_code == 422 and "your own account" in own.json()["detail"]

    gone = admin.post("/api/accounts/temp", json={"action": "remove"})
    assert gone.status_code == 200 and gone.json()["name"] == "Temp"
    assert person.get("/api/me").status_code == 401
    # The accounts file still lists temp with its password. It stays out.
    again = _new(admin).post("/api/login", json={"username": "temp", "password": PASSWORD})
    assert again.status_code == 401 and "x-second-step" not in again.headers
    listed = admin.get("/api/accounts").json()
    assert "temp" not in {row["username"] for row in listed["accounts"]}
    kept = listed["removed"][0]
    assert (kept["username"], kept["name"], kept["role"]) == ("temp", "Temp", "clinician")
    assert kept["removed_by"] == "boss" and kept["removed_at"]
    # Nothing of the removed account can be changed or brought back, and
    # the username is never handed to someone else.
    for action in ("enable", "reset_password", "reset_code", "remove"):
        refused = admin.post("/api/accounts/temp", json={"action": action})
        assert refused.status_code == 422 and "was removed" in refused.json()["detail"]
    taken = admin.post("/api/accounts", json={"username": "temp", "role": "adjuster"})
    assert taken.status_code == 422 and "was removed" in taken.json()["detail"]
    # A new server process reads the same.
    store = UserStore(tmp_path / "users.yaml", root=tmp_path / "review")
    assert store.get("temp") is None and store.totp_secret("temp") is None
    stored = (tmp_path / "review").rglob("*")
    assert secret not in "".join(
        path.read_text(encoding="utf-8", errors="replace") for path in stored if path.is_file()
    )
    entry = next(e for e in _log(tmp_path) if e["action"] == "account_removed")
    assert entry["user"] == "boss" and entry["detail"] == "temp"


def test_removal_and_a_move_to_admin_give_the_patients_back(tmp_path):
    from medextract.assignments import Assignments

    admin, _secret = _admin(tmp_path)
    _add(admin, "dana", "doctor")
    _add(admin, "omar", "clinician")
    kept = Assignments(tmp_path / "review")
    kept.change("dana", patients=["ana lopez", "li wei"], packets=["case-1"])
    kept.change("omar", patients=["ana lopez"])
    rows = _rows(admin)
    assert rows["dana"]["assigned"] == 3 and rows["omar"]["assigned"] == 1

    # A nurse who becomes a doctor keeps the same patients.
    moved = admin.post("/api/accounts/omar", json={"action": "set_role", "role": "doctor"})
    assert "unassigned" not in moved.json()
    # An admin sees everyone, so nothing stays assigned to one.
    up = admin.post("/api/accounts/omar", json={"action": "set_role", "role": "admin"})
    assert up.json()["unassigned"] == 1
    assert admin.post("/api/accounts/dana", json={"action": "remove"}).json()["unassigned"] == 3
    fresh = Assignments(tmp_path / "review")
    assert fresh.patient_people("ana lopez") == [] and fresh.packet_people("case-1") == []
    assert fresh.count("dana") == 0


def test_what_a_removed_person_signed_stays_signed_under_their_name(tmp_path):
    import test_assignments as helper
    from medextract.review import change_log
    from medextract.signing import VALID

    app = helper._app(tmp_path)
    admin, nurse = helper._as(app, "boss"), helper._as(app, "nina")
    assert helper._assign(admin, "nina", helper._pid(app, "Marisol Reyes")).status_code == 200
    med = nurse.get("/api/cases/reyes").json()["extraction"]["medications"][0]["id"]
    decided = nurse.post(
        "/api/cases/reyes/decisions",
        json={"medication_id": med, "field": "dose", "action": "approve", "value": None},
    )
    assert decided.status_code == 200, decided.text

    # The nurse becomes an adjuster, and later the account is removed.
    for change in ({"action": "set_role", "role": "adjuster"}, {"action": "remove"}):
        assert admin.post("/api/accounts/nina", json=change).status_code == 200
    log = change_log("reyes", reviews=tmp_path / "review")
    entry = log["audit"][0]
    # The entry still says who signed it and under which role, and it checks.
    assert (entry["reviewer"], entry["signer_name"]) == ("nina", "Nina Nurse")
    assert entry["signer_role"] == "clinician" and entry["signature_status"] == VALID
    assert log["signatures"]["ok"] is True
    # The admin can still read it, and can name the person from the record.
    assert admin.get("/api/cases/reyes").status_code == 200
    kept = admin.get("/api/accounts").json()["removed"]
    assert [(row["username"], row["name"]) for row in kept] == [("nina", "Nina Nurse")]


def _recovery(client, current=PASSWORD):
    return client.post("/api/me/recovery-codes", json={"current": current})


def test_a_person_makes_recovery_codes_and_each_signs_in_once(tmp_path):
    client, secret = _app(tmp_path)
    assert _sign_in(client, totp_code(secret)).status_code == 200
    assert client.get("/api/me/recovery-codes").json() == {
        "available": True, "left": 0, "size": 8,
    }  # fmt: skip
    wrong = _recovery(client, "not it")
    assert wrong.status_code == 422 and "current password is wrong" in wrong.json()["detail"]
    codes = _recovery(client).json()["codes"]
    assert len(set(codes)) == 8 and all(len(code) == 11 and code[5] == "-" for code in codes)
    assert client.get("/api/me/recovery-codes").json()["left"] == 8

    # Without the phone: the password and one recovery code, typed loosely.
    lost = _new(client)
    used = _sign_in(lost, f" {codes[0].upper().replace('-', ' ')} ")
    assert used.status_code == 200 and used.json()["recovery_codes_left"] == 7
    # The same code does not work twice. Another one does.
    twice = _sign_in(_new(client), codes[0])
    assert twice.status_code == 401 and twice.headers["x-second-step"] == "code"
    assert "works once" in twice.json()["detail"]
    assert _sign_in(_new(client), codes[1]).json()["recovery_codes_left"] == 6
    assert _sign_in(_new(client), "abcde-fghjk").status_code == 401

    log = _log(tmp_path)
    assert [e["detail"] for e in log if e["action"] == "login"].count("recovery code") == 2
    assert [e["action"] for e in log if e["action"].startswith("recovery_")] == [
        "recovery_codes_refused", "recovery_codes_made",
    ]  # fmt: skip
    failed = [e["detail"] for e in log if e["action"] == "login_failed"]
    assert failed == ["wrong recovery code", "wrong recovery code"]
    # Neither the log nor the store holds a code that can be read.
    stored = "".join(
        path.read_text(encoding="utf-8", errors="replace")
        for path in (tmp_path / "review").rglob("*")
        if path.is_file()
    )
    assert not any(code in stored or code.replace("-", "") in stored for code in codes)


def test_a_new_set_or_a_new_phone_ends_the_old_recovery_codes(tmp_path):
    client, secret = _app(tmp_path)
    assert _sign_in(client, totp_code(secret)).status_code == 200
    first = _recovery(client).json()["codes"]
    second = _recovery(client).json()["codes"]
    assert _sign_in(_new(client), first[0]).status_code == 401
    assert _sign_in(_new(client), second[0]).status_code == 200

    admin = _new(client)
    assert _sign_in(admin, username="boss").status_code == 200
    assert _rows(admin)["temp"]["recovery_codes"] == 7
    # The admin sets up a new phone. The codes made for the old one stop.
    assert admin.post("/api/accounts/temp", json={"action": "reset_code"}).status_code == 200
    assert _rows(admin)["temp"]["recovery_codes"] == 0
    assert _sign_in(_new(client), second[1]).status_code == 401


def test_recovery_codes_need_a_sign_in_code_to_stand_in_for(tmp_path):
    client, _secret = _app(tmp_path, with_code=False)
    assert _sign_in(client).status_code == 200
    assert client.get("/api/me/recovery-codes").json()["available"] is False
    refused = _recovery(client)
    assert refused.status_code == 422 and "has none set up" in refused.json()["detail"]
    assert _new(client).get("/api/me/recovery-codes").status_code == 401
