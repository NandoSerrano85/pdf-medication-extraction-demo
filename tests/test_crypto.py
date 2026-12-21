"""Sealing stored values: what opens, what must not, and changing keys."""

import base64
import secrets

import pytest

from medextract.crypto import KeyRing, SealError, is_sealed, keyring


def test_a_sealed_value_opens_only_in_its_own_place():
    keys = KeyRing.generate()
    sealed = keys.seal(b"Lisinopril 10 mg", context="review_state/review/abc")
    assert is_sealed(sealed)
    assert b"Lisinopril" not in sealed
    assert keys.open(sealed, context="review_state/review/abc") == b"Lisinopril 10 mg"
    # The same bytes copied onto another case's row do not open.
    with pytest.raises(SealError):
        keys.open(sealed, context="review_state/review/other")


def test_the_same_value_never_seals_to_the_same_bytes():
    keys = KeyRing.generate()
    assert keys.seal(b"same", context="c") != keys.seal(b"same", context="c")


@pytest.mark.parametrize("position", [0, 5, 12, 20, -1])
def test_any_changed_byte_is_refused(position):
    keys = KeyRing.generate()
    sealed = bytearray(keys.seal(b"Warfarin 5 mg nightly", context="c"))
    sealed[position] ^= 0x01
    with pytest.raises(SealError):
        keys.open(bytes(sealed), context="c")


def test_another_key_cannot_open_it():
    sealed = KeyRing.generate("a").seal(b"secret", context="c")
    with pytest.raises(SealError):
        KeyRing.generate("a").open(sealed, context="c")
    with pytest.raises(SealError):
        KeyRing.generate("b").open(sealed, context="c")
    with pytest.raises(SealError):
        KeyRing.generate().open(b"plain text", context="c")


def test_a_new_key_seals_new_values_and_old_values_still_open(tmp_path, monkeypatch):
    old, new = secrets.token_bytes(32), secrets.token_bytes(32)
    before = KeyRing([("2026", old)])
    sealed_before = before.seal(b"old value", context="c")
    lookup_before = before.lookup("case-123")

    # Changing keys: put the new key on the first line and keep the old one.
    key_file = tmp_path / "data.key"
    key_file.write_text(
        f"# newest first\n2027:{base64.b64encode(new).decode()}\n"
        f"2026:{base64.b64encode(old).decode()}\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("MEDEXTRACT_DATA_KEY_FILE", str(key_file))
    after = keyring()
    assert after.active_id == "2027"
    assert after.open(sealed_before, context="c") == b"old value"
    assert after.open(after.seal(b"new value", context="c"), context="c") == b"new value"
    with pytest.raises(SealError):
        before.open(after.seal(b"new value", context="c"), context="c")
    # Rows are still found by case after the change.
    assert after.lookup("case-123") == lookup_before
    # Log entries sealed with either key still link.
    assert after.link(sealed_before, bytes(32), stream="audit") == before.link(
        sealed_before, bytes(32), stream="audit"
    )


def test_lookup_hashes_reveal_nothing_without_the_key():
    one, two = KeyRing.generate(), KeyRing.generate()
    assert one.lookup("case-123") == one.lookup("case-123")
    assert one.lookup("case-123") != one.lookup("case-124")
    assert one.lookup("case-123") != two.lookup("case-123")


def test_bad_key_files_are_refused(tmp_path, monkeypatch):
    with pytest.raises(ValueError):
        KeyRing([])
    with pytest.raises(ValueError):
        KeyRing([("short", b"too short")])
    with pytest.raises(ValueError):
        KeyRing([("a", bytes(32)), ("a", bytes(32))])
    monkeypatch.delenv("MEDEXTRACT_DATA_KEY_FILE", raising=False)
    assert keyring() is None
