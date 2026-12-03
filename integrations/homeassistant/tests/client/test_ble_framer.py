"""BLE framing: the cases of apps/mobile/test/ble_framer_test.dart and firmware test_ble_framer_*."""

from __future__ import annotations

import math

import pytest

from custom_components.espface.client.ble_framer import FLAG_FIRST, FLAG_LAST, MAX_MESSAGE, BleChunker, BleFeed, BleReassembler


def msg(n: int, seed: int = 0) -> bytes:
    return bytes((i * 7 + seed) & 0xFF for i in range(n))


def feed_all(r: BleReassembler, pkts: list[bytes]) -> list[BleFeed]:
    return [r.feed(p) for p in pkts]


def test_constants_match_firmware() -> None:
    assert (FLAG_LAST, FLAG_FIRST, MAX_MESSAGE) == (1, 2, 2048)


def test_mtu_clamps_and_payload_is_mtu_minus_5() -> None:
    c = BleChunker(mtu=10)
    assert c.payload_max == 18
    c.set_mtu(1000)
    assert c.payload_max == 507
    c.set_mtu(185)
    assert c.payload_max == 180
    assert all(len(p) <= 185 - 3 for p in c.chunk(msg(3000)))


def test_fit_keeps_whole_packets_within_one_att_value() -> None:
    c = BleChunker()
    for max_value in (20, 182, 244, 509):
        c.fit(max_value)
        assert c.payload_max == max_value - 2
        assert all(len(p) <= max_value for p in c.chunk(msg(3000)))
    c.fit(4000)
    assert c.payload_max == 507
    c.fit(1)
    assert c.payload_max == 18


def test_flags_first_last_and_both_on_a_single_packet() -> None:
    c = BleChunker(mtu=23)
    one = c.chunk(msg(18))
    assert len(one) == 1
    assert one[0][1] == FLAG_FIRST | FLAG_LAST
    many = c.chunk(msg(41))
    assert len(many) == 3
    assert [p[1] for p in many] == [FLAG_FIRST, 0, FLAG_LAST]
    assert [p[0] for p in many] == [1, 2, 3]
    assert len(many[2]) == 2 + 5


def test_empty_message_is_one_empty_first_last_packet() -> None:
    p = BleChunker(mtu=512).chunk(b"")
    assert p == [bytes((0, 3))]


@pytest.mark.parametrize("mtu", [23, 185, 512])
def test_roundtrip(mtu: int) -> None:
    c = BleChunker(mtu=mtu)
    r = BleReassembler(cap=8192)
    m = msg(5000)
    pkts = c.chunk(m)
    assert len(pkts) == math.ceil(5000 / (mtu - 5))
    assert all(len(p) <= mtu - 3 for p in pkts)
    res = feed_all(r, pkts)
    assert set(res[:-1]) == {BleFeed.NONE}
    assert res[-1] is BleFeed.MESSAGE
    assert r.message == m
    assert not r.partial
    # the second message continues the seq counter
    m2 = msg(10, 3)
    assert feed_all(r, c.chunk(m2)) == [BleFeed.MESSAGE]
    assert r.message == m2


def test_partial_flag_and_length_while_assembling() -> None:
    c = BleChunker(mtu=23)
    r = BleReassembler()
    pkts = c.chunk(msg(50))
    r.feed(pkts[0])
    assert r.partial
    assert r.partial_length == 18
    r.feed(pkts[1])
    r.feed(pkts[2])
    assert not r.partial
    assert r.partial_length == 0


def test_many_messages_wrap_seq_several_times() -> None:
    for mtu in (23, 185, 512, 1000):
        c = BleChunker(mtu)
        r = BleReassembler()
        pay = min(mtu, 512) - 5
        for i in range(300):
            m = msg(10 + (i * 37) % 1900, i)
            pkts = c.chunk(m)
            assert len(pkts) == math.ceil(len(m) / pay)
            assert all(pkts[k][0] == (pkts[k - 1][0] + 1) & 0xFF for k in range(1, len(pkts)))
            assert feed_all(r, pkts)[-1] is BleFeed.MESSAGE
            assert r.message == m


def test_seq_wraps_inside_one_message() -> None:
    c = BleChunker(mtu=23)
    r = BleReassembler(cap=8192)
    m = msg(5400)
    pkts = c.chunk(m)
    assert len(pkts) == 300
    assert pkts[255][0] == 255
    assert pkts[256][0] == 0
    assert c.seq == 300 % 256
    assert feed_all(r, pkts)[-1] is BleFeed.MESSAGE
    assert r.message == m


def test_duplicate_packet_is_ignored() -> None:
    c = BleChunker(mtu=23)
    r = BleReassembler()
    m = msg(100)
    pkts = c.chunk(m)
    assert r.feed(pkts[0]) is BleFeed.NONE
    assert r.feed(pkts[1]) is BleFeed.NONE
    assert r.feed(pkts[1]) is BleFeed.NONE
    assert feed_all(r, pkts[2:])[-1] is BleFeed.MESSAGE
    assert r.message == m


def test_gap_drops_the_partial_message_until_the_next_first_chunk() -> None:
    c = BleChunker(mtu=23)
    r = BleReassembler()
    pkts = c.chunk(msg(100))
    assert r.feed(pkts[0]) is BleFeed.NONE
    assert r.feed(pkts[1]) is BleFeed.NONE
    assert r.feed(pkts[3]) is BleFeed.DROPPED
    assert not r.partial
    assert r.feed(pkts[4]) is BleFeed.DROPPED
    m2 = msg(30, 9)
    assert feed_all(r, c.chunk(m2)) == [BleFeed.NONE, BleFeed.MESSAGE]
    assert r.message == m2


def test_out_of_order_drops_and_a_fresh_start_recovers() -> None:
    c = BleChunker(mtu=23)
    r = BleReassembler(cap=100)
    m = msg(50, 1)
    pkts = c.chunk(m)
    assert len(pkts) == 3
    assert r.feed(pkts[0]) is BleFeed.NONE
    assert r.feed(pkts[2]) is BleFeed.DROPPED
    assert r.feed(pkts[1]) is BleFeed.DROPPED
    assert feed_all(r, pkts) == [BleFeed.NONE, BleFeed.NONE, BleFeed.MESSAGE]
    assert r.message == m


def test_continuation_without_an_open_message_and_runts_are_dropped() -> None:
    r = BleReassembler()
    assert r.feed(bytes((5, 0, 1, 2))) is BleFeed.DROPPED
    assert r.feed(bytes((6, FLAG_LAST, 1))) is BleFeed.DROPPED
    assert r.feed(bytes((1,))) is BleFeed.DROPPED
    assert r.feed(b"") is BleFeed.DROPPED


def test_oversize_is_reported_once_and_the_rest_is_skipped() -> None:
    c = BleChunker(mtu=23)
    r = BleReassembler(cap=50)
    res = feed_all(r, c.chunk(msg(150)))
    assert res.count(BleFeed.OVERSIZE) == 1
    assert res.index(BleFeed.OVERSIZE) == 2
    assert set(res[3:]) == {BleFeed.NONE}
    assert not r.partial
    m2 = msg(40, 1)
    assert feed_all(r, c.chunk(m2))[-1] is BleFeed.MESSAGE
    assert r.message == m2


def test_oversize_skip_ends_at_a_new_first_chunk() -> None:
    c = BleChunker(mtu=23)
    r = BleReassembler(cap=30)
    pkts = c.chunk(msg(100))
    assert feed_all(r, pkts[:2]) == [BleFeed.NONE, BleFeed.OVERSIZE]
    m2 = msg(10, 4)
    assert feed_all(r, c.chunk(m2)) == [BleFeed.MESSAGE]
    assert r.message == m2


def test_exactly_payload_max_bytes_is_a_single_packet() -> None:
    p = BleChunker(mtu=512).chunk(msg(507))
    assert len(p) == 1
    assert len(p[0]) == 509
    assert p[0][1] == 3


def test_reset_starts_a_new_message() -> None:
    c = BleChunker(mtu=23)
    c.chunk(msg(30))
    r = BleReassembler()
    r.feed(c.chunk(msg(30))[0])
    r.reset()
    assert not r.partial
    assert r.message is None
    c.reset()
    assert c.chunk(msg(5))[0][1] == FLAG_FIRST | FLAG_LAST
