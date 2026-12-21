"""Keys locked by a key service: any host's, reached through one setting."""

import base64
import secrets
import sys

import pytest

from medextract import crypto
from medextract.bootstrap import new_key_line
from medextract.cli import main
from medextract.paths import read_text, write_text_atomic

# A stand-in for a host's key service tool: it locks and unlocks with a
# secret only it holds. Real ones are `aws kms`, `gcloud kms`, `az keyvault`.
SERVICE = '''
import sys
secret = bytes.fromhex("{secret}")
data = sys.stdin.buffer.read()
if sys.argv[1] == "lock":
    out = b"SVC1" + bytes(a ^ b for a, b in zip(data, secret))
else:
    assert data.startswith(b"SVC1"), "not locked by this service"
    out = bytes(a ^ b for a, b in zip(data[4:], secret))
sys.stdout.buffer.write({encode}(out))
'''


@pytest.fixture
def key_file(tmp_path, monkeypatch):
    path = tmp_path / "data.key"
    path.write_text(new_key_line("first"), encoding="utf-8")
    monkeypatch.setenv("MEDEXTRACT_DATA_KEY_FILE", str(path))
    for name in (crypto.UNLOCK_ENV, crypto.UNLOCK_COMMAND_ENV, crypto.LOCK_COMMAND_ENV,
                 crypto.MASTER_FILE_ENV):  # fmt: skip
        monkeypatch.delenv(name, raising=False)
    return path


def _use_command_service(tmp_path, monkeypatch, *, encode="bytes"):
    script = tmp_path / "service.py"
    script.write_text(
        SERVICE.format(secret=secrets.token_bytes(32).hex(), encode=encode), encoding="utf-8"
    )
    monkeypatch.setenv(crypto.UNLOCK_ENV, "command")
    monkeypatch.setenv(crypto.LOCK_COMMAND_ENV, f"{sys.executable} {script} lock")
    monkeypatch.setenv(crypto.UNLOCK_COMMAND_ENV, f"{sys.executable} {script} unlock")
    return script


def _use_master_file(tmp_path, monkeypatch):
    master = tmp_path / "elsewhere" / "master.key"
    master.parent.mkdir()
    master.write_text(base64.b64encode(secrets.token_bytes(32)).decode(), encoding="utf-8")
    monkeypatch.setenv(crypto.UNLOCK_ENV, "master-file")
    monkeypatch.setenv(crypto.MASTER_FILE_ENV, str(master))
    return master


@pytest.mark.parametrize("service", ["command-raw", "command-base64", "master-file"])
def test_locking_the_keys_changes_nothing_that_was_stored(
    service, key_file, tmp_path, monkeypatch, capsys
):
    stored = tmp_path / "case" / "extraction.json"
    write_text_atomic(stored, "Warfarin 5 mg")
    plain_key = crypto.read_key_file(key_file)[0][2]

    if service == "master-file":
        _use_master_file(tmp_path, monkeypatch)
    else:
        encode = "bytes" if service == "command-raw" else "__import__('base64').b64encode"
        _use_command_service(tmp_path, monkeypatch, encode=encode)
    assert main(["key", "lock"]) == 0
    assert "Locked 1 keys" in capsys.readouterr().out

    # The file no longer holds the key, in any encoding.
    text = key_file.read_text(encoding="utf-8")
    assert text.startswith("first:locked:")
    assert base64.b64encode(plain_key).decode() not in text
    assert plain_key not in base64.b64decode(text.strip().rpartition(":")[2])
    assert oct(key_file.stat().st_mode & 0o777) == "0o400"

    # What was stored still opens, and new values use the same key.
    assert read_text(stored) == "Warfarin 5 mg"
    write_text_atomic(stored, "Warfarin 2.5 mg")
    assert read_text(stored) == "Warfarin 2.5 mg"
    assert main(["key", "lock"]) == 0
    assert "Locked 0 keys. 1 were already locked" in capsys.readouterr().out
    assert main(["key", "status"]) == 0
    out = capsys.readouterr().out
    assert "locked by the key service" in out and "Every key opens." in out
    assert base64.b64encode(plain_key).decode() not in out


def test_a_copied_key_file_is_useless_without_the_key_service(key_file, tmp_path, monkeypatch):
    stored = tmp_path / "case" / "extraction.json"
    write_text_atomic(stored, "Warfarin 5 mg")
    master = _use_master_file(tmp_path, monkeypatch)
    assert main(["key", "lock"]) == 0

    # Someone has the disk: the data and the key file, but not the master key.
    monkeypatch.delenv(crypto.UNLOCK_ENV)
    with pytest.raises(RuntimeError, match="locked key"):
        read_text(stored)
    monkeypatch.setenv(crypto.UNLOCK_ENV, "master-file")
    master.write_text(base64.b64encode(secrets.token_bytes(32)).decode(), encoding="utf-8")
    key_file.touch()
    with pytest.raises(RuntimeError, match="does not unlock"):
        read_text(stored)


def test_a_new_key_is_added_locked_and_old_data_still_opens(
    key_file, tmp_path, monkeypatch, capsys
):
    _use_command_service(tmp_path, monkeypatch)
    assert main(["key", "lock"]) == 0
    old_file = tmp_path / "case" / "old.json"
    write_text_atomic(old_file, "stored with the first key")

    assert main(["key", "new"]) == 0
    entries = crypto.read_key_file(key_file)
    assert len(entries) == 2 and entries[1][0] == "first"
    assert all(locked for _key_id, locked, _material in entries)
    ring = crypto.keyring()
    assert ring.active_id == entries[0][0] != "first"
    new_file = tmp_path / "case" / "new.json"
    write_text_atomic(new_file, "stored with the new key")
    assert entries[0][0].encode() in new_file.read_bytes()[:40]
    assert read_text(old_file) == "stored with the first key"
    assert read_text(new_file) == "stored with the new key"


def test_a_failing_key_service_stops_the_app_and_leaks_nothing(key_file, tmp_path, monkeypatch):
    script = _use_command_service(tmp_path, monkeypatch)
    assert main(["key", "lock"]) == 0
    script.write_text(
        "import sys; sys.stderr.write('SECRET-DETAIL'); sys.exit(3)", encoding="utf-8"
    )
    key_file.touch()
    with pytest.raises(RuntimeError) as failure:
        crypto.keyring()
    assert "status 3" in str(failure.value) and "SECRET-DETAIL" not in str(failure.value)

    monkeypatch.setenv(crypto.UNLOCK_COMMAND_ENV, "/no/such/key-tool")
    with pytest.raises(RuntimeError, match="could not run"):
        crypto.KeyRing.from_file(key_file)
    monkeypatch.setenv(crypto.UNLOCK_ENV, "some-cloud")
    with pytest.raises(RuntimeError, match="command or master-file"):
        crypto.KeyRing.from_file(key_file)


def test_locking_refuses_to_replace_the_file_if_the_key_would_not_come_back(
    key_file, tmp_path, monkeypatch
):
    before = key_file.read_text(encoding="utf-8")
    script = _use_command_service(tmp_path, monkeypatch)
    # A misconfigured pair: the unlock command answers with a different key.
    monkeypatch.setenv(
        crypto.UNLOCK_COMMAND_ENV,
        f"{sys.executable} -c 'import sys; sys.stdout.buffer.write(bytes(32))'",
    )
    assert script.is_file()
    assert main(["key", "lock"]) == 1
    assert key_file.read_text(encoding="utf-8") == before
    monkeypatch.delenv(crypto.UNLOCK_ENV)
    assert main(["key", "lock"]) == 2
