from __future__ import annotations

import io

import pytest

from fr_ops import vault
from fr_ops.vault import UnreadableBackup, decrypt, encrypt

PASSWORD = "a password for tests"


def _locked(content: bytes) -> bytes:
    target = io.BytesIO()
    encrypt(io.BytesIO(content), target, PASSWORD)
    return target.getvalue()


def _opened(content: bytes, password: str = PASSWORD) -> bytes:
    return b"".join(decrypt(io.BytesIO(content), password))


@pytest.fixture(autouse=True)
def small_pieces(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(vault, "_PIECE", 10)


@pytest.mark.unit
@pytest.mark.parametrize("size", [0, 1, 9, 10, 11, 20, 35])
def test_what_goes_in_comes_out(size: int) -> None:
    content = bytes(range(size))
    locked = _locked(content)
    assert _opened(locked) == content
    assert size < 9 or content not in locked
    assert locked != _locked(content)  # never the same twice


@pytest.mark.unit
def test_every_change_is_noticed() -> None:
    locked = _locked(b"0123456789" * 3)
    for position in range(len(locked)):
        changed = bytearray(locked)
        changed[position] ^= 1
        with pytest.raises(UnreadableBackup):
            _opened(bytes(changed))
    for length in range(len(locked)):
        with pytest.raises(UnreadableBackup):
            _opened(locked[:length])
    with pytest.raises(UnreadableBackup):
        _opened(locked + b"x")


@pytest.mark.unit
def test_pieces_cannot_be_swapped_or_left_out() -> None:
    locked = _locked(b"0123456789" * 3)
    start, piece = len(locked) - 3 * 26, 26
    first, second, third = (locked[start + i * piece : start + (i + 1) * piece] for i in range(3))
    for pieces in (second + first + third, first + third, first + second):
        with pytest.raises(UnreadableBackup, match="damaged"):
            _opened(locked[:start] + pieces)


@pytest.mark.unit
def test_wrong_password_is_named_as_a_reason() -> None:
    with pytest.raises(UnreadableBackup, match="wrong BACKUP_PASSWORD"):
        _opened(_locked(b"secret"), "another password")


@pytest.mark.unit
def test_a_slow_pipe_gives_the_same_result() -> None:
    class Slow(io.BytesIO):
        def read(self, size: int = -1) -> bytes:
            return super().read(min(size, 3))

    target = io.BytesIO()
    encrypt(Slow(b"0123456789" * 3), target, PASSWORD)
    assert b"".join(decrypt(Slow(target.getvalue()), PASSWORD)) == b"0123456789" * 3
