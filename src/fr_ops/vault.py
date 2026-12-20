"""Encrypted files: AES-256-GCM in numbered pieces, with a key made from a password.

Every piece is checked before it is handed on. Its number and whether it is the last one are part of
the check, so a file that was cut short, rearranged or changed is refused.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from typing import BinaryIO

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

_MAGIC = b"FRBACKUP1\n"
_SALT_BYTES = 16
_PREFIX_BYTES = 7
_PIECE = 1024 * 1024
_TAG_BYTES = 16


class UnreadableBackup(Exception):
    pass


def _key(password: str, salt: bytes) -> bytes:
    return Scrypt(salt=salt, length=32, n=2**16, r=8, p=1).derive(password.encode())


def _nonce(prefix: bytes, number: int, last: bool) -> bytes:
    return prefix + number.to_bytes(4, "big") + bytes([last])


def _read_full(source: BinaryIO, size: int) -> bytes:
    """Pipes may give less than asked for; only the end of the data gives a short piece here."""
    pieces = []
    while size and (piece := source.read(size)):
        pieces.append(piece)
        size -= len(piece)
    return b"".join(pieces)


def encrypt(source: BinaryIO, target: BinaryIO, password: str) -> None:
    salt, prefix = os.urandom(_SALT_BYTES), os.urandom(_PREFIX_BYTES)
    header = _MAGIC + salt + prefix
    target.write(header)
    cipher = AESGCM(_key(password, salt))
    piece, number = _read_full(source, _PIECE), 0
    while True:
        following = _read_full(source, _PIECE)
        target.write(cipher.encrypt(_nonce(prefix, number, not following), piece, header))
        if not following:
            return
        piece, number = following, number + 1


def decrypt(source: BinaryIO, password: str) -> Iterator[bytes]:
    header = _read_full(source, len(_MAGIC) + _SALT_BYTES + _PREFIX_BYTES)
    if not header.startswith(_MAGIC) or len(header) != len(_MAGIC) + _SALT_BYTES + _PREFIX_BYTES:
        raise UnreadableBackup("this is not a backup file")
    salt, prefix = header[len(_MAGIC) : -_PREFIX_BYTES], header[-_PREFIX_BYTES:]
    cipher = AESGCM(_key(password, salt))
    piece, number = _read_full(source, _PIECE + _TAG_BYTES), 0
    while True:
        following = _read_full(source, _PIECE + _TAG_BYTES)
        try:
            yield cipher.decrypt(_nonce(prefix, number, not following), piece, header)
        except InvalidTag as exc:
            reason = "wrong BACKUP_PASSWORD, or the file is damaged" if number == 0 else "the file is damaged"
            raise UnreadableBackup(reason) from exc
        if not following:
            return
        piece, number = following, number + 1
