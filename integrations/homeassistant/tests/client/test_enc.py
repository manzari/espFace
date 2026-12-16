"""Encrypted channel against protocol/enc/vectors.json."""

from __future__ import annotations

import json
from typing import Any

import pytest

from custom_components.espface.client import Channel, hmac_pin, initiate, psk_of
from custom_components.espface.client.enc import FLAG_BIN, FLAG_FIRST, FLAG_LAST, aead_open, aead_seal, x25519, x25519_public
from tests.vectors import PROTOCOL_DIR

V: dict[str, Any] = json.loads((PROTOCOL_DIR / "enc" / "vectors.json").read_text("utf-8"))
HS = {h["m"]: h for h in V["handshakes"]}
B = bytes.fromhex


def pair() -> tuple[Channel, Channel]:
    k1, k2 = bytes(range(32)), bytes(range(32, 64))
    return Channel(k1, k2), Channel(k2, k1)


@pytest.mark.parametrize("v", V["x25519"])
def test_x25519(v: dict[str, str]) -> None:
    assert x25519_public(B(v["priv"])) == B(v["pub"])
    assert x25519(B(v["priv"]), B(v["peer"])) == B(v["shared"])


def test_x25519_low_order_point_is_all_zero() -> None:
    assert x25519(B(V["x25519"][0]["priv"]), bytes(32)) == bytes(32)


@pytest.mark.parametrize("v", V["aead"])
def test_aead_vectors_and_tamper(v: dict[str, Any]) -> None:
    key, ad, plain, sealed = B(v["key"]), B(v["ad"]), B(v["plain"]), B(v["sealed"])
    assert aead_seal(key, v["n"], ad, plain) == sealed
    assert aead_open(key, v["n"], ad, sealed) == plain
    assert aead_open(key, v["n"], ad, sealed[:-1] + bytes([sealed[-1] ^ 1])) is None
    assert aead_open(key, v["n"] + 1, ad, sealed) is None
    assert aead_open(key, v["n"], ad + b"x", sealed) is None
    assert aead_open(key, v["n"], ad, sealed[:15]) is None


def test_psk_derivation() -> None:
    assert psk_of(V["psk"]["tok"]) == B(V["psk"]["psk"])


@pytest.mark.parametrize("method", ["nn", "psk"])
def test_handshake_byte_for_byte(method: str) -> None:
    v = HS[method]
    psk = psk_of(v["tok"]) if method == "psk" else None
    hs = initiate(method, psk, B(v["e_c"]))
    assert hs.msg1 == B(v["msg1"])
    keys = hs.finish(B(v["msg2"]))
    assert keys is not None
    assert (keys.c2d, keys.d2c, keys.h) == (B(v["c2d"]), B(v["d2c"]), v["h"])


@pytest.mark.parametrize("method", ["nn", "psk"])
def test_handshake_rejects_bad_reply(method: str) -> None:
    v = HS[method]
    psk = psk_of(v["tok"]) if method == "psk" else None
    msg2 = B(v["msg2"])
    for bad in (msg2[:-1], msg2 + b"\0", msg2[:-1] + bytes([msg2[-1] ^ 1]), bytes(32) + msg2[32:]):
        assert initiate(method, psk, B(v["e_c"])).finish(bad) is None


def test_psk_handshake_with_wrong_token_fails() -> None:
    v = HS["psk"]
    assert initiate("psk", psk_of("f" * 32), B(v["e_c"])).finish(B(v["msg2"])) is None


def test_method_and_psk_must_match() -> None:
    with pytest.raises(ValueError, match="do not match"):
        initiate("psk")
    with pytest.raises(ValueError, match="do not match"):
        initiate("nn", bytes(32))


def test_pin_proof_bound_to_handshake_hash() -> None:
    p = V["pin"]
    assert hmac_pin(p["pin"], p["nonce"], p["id"], p["h"]) == p["mac"]
    assert hmac_pin(p["pin"], p["nonce"], p["id"]) != p["mac"]


def test_open_vector_records() -> None:
    r = V["records"]
    rx = {"c2d": Channel(B(r["d2c"]), B(r["c2d"])), "d2c": Channel(B(r["c2d"]), B(r["d2c"]))}
    for rec in r["list"]:
        got = rx[rec["dir"]].open(B(rec["record"]))
        if "text" in rec:
            assert got is not None
            assert (got.binary, got.data) == (False, rec["text"].encode())
        elif "bin" in rec:
            assert got is not None
            assert (got.binary, got.data) == (True, B(rec["bin"]))
        else:
            assert got is None


def test_seal_vector_records() -> None:
    r = V["records"]
    keys = {"c2d": B(r["c2d"]), "d2c": B(r["d2c"])}
    chans = {d: Channel(k, bytes(32)) for d, k in keys.items()}
    for direction in keys:
        recs = [x for x in r["list"] if x["dir"] == direction]
        for msg in sorted({x["msg"] for x in recs}):
            group = [x for x in recs if x["msg"] == msg]
            last = group[-1]
            if "bin" in last:
                sealed = chans[direction].seal_message(B(last["bin"]), binary=True)
            else:
                chunk = len(B(group[0]["record"])) - 25 if len(group) > 1 else 1024
                sealed = chans[direction].seal_message(last["text"].encode(), chunk=chunk)
            assert [x.hex() for x in sealed] == [x["record"] for x in group]


def test_json_is_split_at_1024_bytes() -> None:
    tx, rx = pair()
    data = b"x" * 2500
    recs = tx.seal_message(data)
    assert len(recs) == 3
    assert [len(r) - 8 - 16 - 1 for r in recs] == [1024, 1024, 452]
    assert rx.open(recs[0]) is None
    assert rx.open(recs[1]) is None
    assert rx.open(recs[2]).data == data  # type: ignore[union-attr]


def test_empty_message_is_one_record() -> None:
    tx, rx = pair()
    (rec,) = tx.seal_message(b"")
    assert rx.open(rec).data == b""  # type: ignore[union-attr]


def test_binary_is_one_record_with_flags_7() -> None:
    tx, rx = pair()
    (rec,) = tx.seal_message(b"\x01\x02", binary=True)
    got = rx.open(rec)
    assert got is not None
    assert got.binary
    assert got.data == b"\x01\x02"


def test_short_record_dropped() -> None:
    _, rx = pair()
    assert rx.open(bytes(24)) is None


def test_replay_and_reorder_dropped() -> None:
    tx, rx = pair()
    a, b = tx.seal(3, b"a"), tx.seal(3, b"b")
    assert rx.open(b).data == b"b"  # type: ignore[union-attr]
    assert rx.open(b) is None
    assert rx.open(a) is None
    assert rx.open(tx.seal(3, b"c")).data == b"c"  # type: ignore[union-attr]


def test_altered_record_dropped_and_does_not_count() -> None:
    tx, rx = pair()
    rec = tx.seal(3, b"a")
    assert rx.open(rec[:-1] + bytes([rec[-1] ^ 1])) is None
    assert rx.open(rec).data == b"a"  # type: ignore[union-attr]


def test_gap_in_a_message_drops_it() -> None:
    tx, rx = pair()
    recs = tx.seal_message(b"y" * 2500)
    assert rx.open(recs[0]) is None
    assert rx.open(recs[2]) is None
    assert rx.open(tx.seal(3, b"z")).data == b"z"  # type: ignore[union-attr]


def test_continuation_without_open_message_dropped() -> None:
    tx, rx = pair()
    recs = tx.seal_message(b"y" * 2500)
    assert rx.open(recs[1]) is None
    assert rx.open(recs[2]) is None


def test_new_first_record_discards_unfinished_message() -> None:
    tx, rx = pair()
    recs = tx.seal_message(b"y" * 2500)
    assert rx.open(recs[0]) is None
    assert rx.open(tx.seal(FLAG_FIRST | FLAG_LAST, b"fresh")).data == b"fresh"  # type: ignore[union-attr]
    assert rx.open(recs[2]) is None


def test_oversize_message_dropped() -> None:
    k = bytes(32)
    tx, rx = Channel(k, k), Channel(k, k, max_text=100)
    recs = tx.seal_message(b"y" * 150, chunk=60)
    assert [rx.open(r) for r in recs] == [None, None, None]
    assert rx.open(tx.seal(FLAG_FIRST | FLAG_LAST, b"ok")).data == b"ok"  # type: ignore[union-attr]


def test_other_flag_bits_ignored() -> None:
    tx, rx = pair()
    assert rx.open(tx.seal(FLAG_FIRST | FLAG_LAST | 0x40, b"q")).data == b"q"  # type: ignore[union-attr]
    assert FLAG_BIN == 4
