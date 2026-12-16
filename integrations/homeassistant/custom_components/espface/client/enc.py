"""Encrypted channel (PROTOCOL.md 8): Noise NN / NNpsk0 handshake as initiator, and sealed records."""

from __future__ import annotations

import hashlib
import hmac
import os
from collections.abc import Callable
from dataclasses import dataclass

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305

PROLOGUE = b"espface/1"
METHODS = ("nn", "psk")
FLAG_LAST = 1
FLAG_FIRST = 2
FLAG_BIN = 4
CHUNK = 1024
MAX_BIN = 4096
MAX_TEXT = 8 * 1024 * 1024
MIN_RECORD = 25
_NAMES = {"nn": b"Noise_NN_25519_ChaChaPoly_SHA256", "psk": b"Noise_NNpsk0_25519_ChaChaPoly_SHA256"}
_RAW = serialization.Encoding.Raw, serialization.PublicFormat.Raw
_ZERO32 = bytes(32)

KeyGen = Callable[[], bytes]


def random_key() -> bytes:
    return os.urandom(32)


def _sha256(*parts: bytes) -> bytes:
    return hashlib.sha256(b"".join(parts)).digest()


def _hmac(key: bytes, *parts: bytes) -> bytes:
    return hmac.new(key, b"".join(parts), hashlib.sha256).digest()


def x25519_public(priv: bytes) -> bytes:
    return X25519PrivateKey.from_private_bytes(priv).public_key().public_bytes(*_RAW)


def x25519(priv: bytes, pub: bytes) -> bytes:
    """Shared secret; all zeros when the peer key is rejected, which the handshake treats as failure."""
    try:
        return X25519PrivateKey.from_private_bytes(priv).exchange(X25519PublicKey.from_public_bytes(pub))
    except ValueError:
        return _ZERO32


def _nonce(n: int) -> bytes:
    return bytes(4) + n.to_bytes(8, "little")


def aead_seal(key: bytes, n: int, ad: bytes, plain: bytes) -> bytes:
    return ChaCha20Poly1305(key).encrypt(_nonce(n), plain, ad)


def aead_open(key: bytes, n: int, ad: bytes, sealed: bytes) -> bytes | None:
    if len(sealed) < 16:
        return None
    try:
        return ChaCha20Poly1305(key).decrypt(_nonce(n), sealed, ad)
    except InvalidTag:
        return None


def psk_of(token: str) -> bytes:
    """The pre-shared key of the psk method, derived from the 32-character session token."""
    return _hmac(token.encode("utf-8"), PROLOGUE + b" psk")


class Symmetric:
    """Noise SymmetricState for the two patterns; payloads are always empty."""

    def __init__(self, method: str) -> None:
        name = _NAMES[method]
        self.h = name.ljust(32, b"\0") if len(name) <= 32 else _sha256(name)
        self.ck = self.h
        self.k: bytes | None = None
        self.psk = method == "psk"
        self.mix_hash(PROLOGUE)

    def mix_hash(self, data: bytes) -> None:
        self.h = _sha256(self.h, data)

    def _hkdf(self, ikm: bytes, n: int) -> list[bytes]:
        t = _hmac(self.ck, ikm)
        o1 = _hmac(t, b"\x01")
        o2 = _hmac(t, o1, b"\x02")
        return [o1, o2] if n == 2 else [o1, o2, _hmac(t, o2, b"\x03")]

    def mix_key(self, ikm: bytes) -> None:
        self.ck, self.k = self._hkdf(ikm, 2)

    def mix_key_and_hash(self, ikm: bytes) -> None:
        self.ck, temp_h, self.k = self._hkdf(ikm, 3)
        self.mix_hash(temp_h)

    def ephemeral(self, pub: bytes) -> None:
        self.mix_hash(pub)
        if self.psk:
            self.mix_key(pub)

    def seal(self) -> bytes:
        c = aead_seal(self.k, 0, self.h, b"") if self.k else b""
        self.mix_hash(c)
        return c

    def open(self, c: bytes) -> bool:
        if (aead_open(self.k, 0, self.h, c) is None) if self.k else c:
            return False
        self.mix_hash(c)
        return True

    def split(self) -> Keys:
        c2d, d2c = self._hkdf(b"", 2)
        return Keys(c2d, d2c, self.h.hex())


@dataclass(frozen=True)
class Keys:
    c2d: bytes
    d2c: bytes
    h: str


class Initiator:
    """Client side of the handshake: send `msg1` as kx.d, then pass the device's d to `finish`."""

    def __init__(self, method: str, psk: bytes | None = None, e_priv: bytes | None = None) -> None:
        if method not in METHODS or (method == "psk") != (psk is not None):
            raise ValueError("method and psk do not match")
        self._s = Symmetric(method)
        self._e = e_priv if e_priv is not None else random_key()
        if psk is not None:
            self._s.mix_key_and_hash(psk)
        pub = x25519_public(self._e)
        self._s.ephemeral(pub)
        self.msg1 = pub + self._s.seal()

    def finish(self, msg2: bytes) -> Keys | None:
        """Keys after the device's reply; None when it is malformed, fails to verify or the DH output is all zero."""
        if len(msg2) != 48:
            return None
        re = msg2[:32]
        self._s.ephemeral(re)
        dh = x25519(self._e, re)
        if dh == _ZERO32:
            return None
        self._s.mix_key(dh)
        return self._s.split() if self._s.open(msg2[32:]) else None


def initiate(method: str, psk: bytes | None = None, e_priv: bytes | None = None) -> Initiator:
    return Initiator(method, psk, e_priv)


@dataclass(frozen=True)
class Message:
    binary: bool
    data: bytes


class Channel:
    """Record layer of one side: seal() numbers records, open() reassembles messages (PROTOCOL.md 8.3)."""

    def __init__(self, tx_key: bytes, rx_key: bytes, max_text: int = MAX_TEXT, max_bin: int = MAX_BIN) -> None:
        self._tx_key = tx_key
        self._rx_key = rx_key
        self._tx = 0
        self._last = -1
        self._part: tuple[bool, list[bytes], int] | None = None
        self._max_text = max_text
        self._max_bin = max_bin

    def seal(self, flags: int, payload: bytes) -> bytes:
        rec = self._tx.to_bytes(8, "little") + aead_seal(self._tx_key, self._tx, b"", bytes([flags]) + payload)
        self._tx += 1
        return rec

    def seal_message(self, data: bytes, binary: bool = False, chunk: int = CHUNK) -> list[bytes]:
        if binary:
            return [self.seal(FLAG_FIRST | FLAG_LAST | FLAG_BIN, data)]
        out = []
        for off in range(0, max(len(data), 1), chunk):
            end = min(len(data), off + chunk)
            flags = (FLAG_FIRST if off == 0 else 0) | (FLAG_LAST if end >= len(data) else 0)
            out.append(self.seal(flags, data[off:end]))
        return out

    def open(self, rec: bytes) -> Message | None:
        """The message this record completes, or None when it was dropped or the message is unfinished."""
        if len(rec) < MIN_RECORD:
            return None
        ctr = int.from_bytes(rec[:8], "little")
        if ctr <= self._last:
            return None
        plain = aead_open(self._rx_key, ctr, b"", rec[8:])
        if plain is None:
            return None
        prev, self._last = self._last, ctr
        flags, payload = plain[0], plain[1:]
        if flags & FLAG_FIRST:
            self._part = (bool(flags & FLAG_BIN), [], 0)
        elif self._part is None or ctr != prev + 1:
            self._part = None
            return None
        binary, chunks, size = self._part
        chunks.append(payload)
        size += len(payload)
        self._part = (binary, chunks, size)
        if size > (self._max_bin if binary else self._max_text):
            self._part = None
            return None
        if not flags & FLAG_LAST:
            return None
        self._part = None
        return Message(binary, b"".join(chunks))
