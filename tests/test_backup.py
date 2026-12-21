"""Backups locked to a public key: what opens them and what must not."""

import io
import os

import pytest

from medextract.backup import CHUNK, BackupError, new_key_pair, open_stream, seal_stream
from medextract.bootstrap import bootstrap


@pytest.fixture
def keys(tmp_path):
    private, public = new_key_pair()
    (tmp_path / "backup.key").write_text(private, encoding="utf-8")
    (tmp_path / "backup.pub").write_text(public, encoding="utf-8")
    return tmp_path / "backup.key", tmp_path / "backup.pub"


def _seal(data: bytes, public) -> bytes:
    sink = io.BytesIO()
    assert seal_stream(io.BytesIO(data), sink, public) == len(data)
    return sink.getvalue()


def _open(sealed: bytes, private) -> bytes:
    sink = io.BytesIO()
    open_stream(io.BytesIO(sealed), sink, private)
    return sink.getvalue()


@pytest.mark.parametrize("size", [0, 1, CHUNK - 1, CHUNK, CHUNK + 1, 3 * CHUNK + 17])
def test_a_backup_of_any_size_comes_back_whole(size, keys):
    private, public = keys
    data = os.urandom(size)
    sealed = _seal(data, public)
    assert _open(sealed, private) == data
    assert data[:64] not in sealed or size < 8


def test_the_public_key_cannot_open_a_backup_and_neither_can_another_key(keys, tmp_path):
    private, public = keys
    sealed = _seal(b"Lisinopril 10 mg" * 100, public)
    assert b"Lisinopril" not in sealed
    with pytest.raises(BackupError):
        _open(sealed, public)
    other_private, _ = new_key_pair()
    (tmp_path / "other.key").write_text(other_private, encoding="utf-8")
    with pytest.raises(BackupError):
        _open(sealed, tmp_path / "other.key")


def test_a_cut_reordered_or_altered_backup_does_not_open(keys):
    private, public = keys
    sealed = _seal(os.urandom(2 * CHUNK + 500), public)
    first = 36 + 4 + CHUNK + 16
    second = first + 4 + CHUNK + 16
    damaged = {
        "last chunk dropped": sealed[:second],
        "cut mid-chunk": sealed[: second + 100],
        "first two chunks swapped": sealed[:36] + sealed[first:second] + sealed[36:first]
        + sealed[second:],
        "one byte changed": sealed[:5000] + bytes([sealed[5000] ^ 1]) + sealed[5001:],
        "extra data added": sealed + sealed[36:first],
        "not a backup": b"hello" * 20,
        "empty": b"",
    }
    for name, data in damaged.items():
        with pytest.raises(BackupError):
            _open(data, private)
        assert name


def test_two_backups_of_the_same_data_differ(keys):
    _, public = keys
    assert _seal(b"same", public) != _seal(b"same", public)


def test_the_stack_makes_a_backup_key_pair_and_keeps_the_private_half_apart(tmp_path):
    bootstrap(tmp_path, public_names=["localhost"])
    public, private = tmp_path / "app/backup.pub", tmp_path / "admin/backup.key"
    assert public.is_file() and private.is_file()
    assert not (tmp_path / "app/backup.key").exists()
    assert _open(_seal(b"round trip", public), private) == b"round trip"
    before = (public.read_bytes(), private.read_bytes())
    bootstrap(tmp_path, public_names=["localhost"])
    assert (public.read_bytes(), private.read_bytes()) == before
