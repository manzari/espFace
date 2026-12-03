"""BLE GATT framing (PROTOCOL.md 2), mirroring firmware BleFramer.h and the app's ble_framer.dart.

Packet layout: `[seq:1][flags:1][payload]`. flags bit0 = last chunk of the message, bit1 = first chunk;
seq counts packets per connection and direction and wraps 255 -> 0.
"""

from __future__ import annotations

from enum import Enum

FLAG_LAST = 1
FLAG_FIRST = 2

# Firmware limits: ESPFACE_MAX_MSG (C→D message) and ESPFACE_BLE_MTU.
MAX_MESSAGE = 2048
MAX_MTU = 512
MIN_MTU = 23


class BleFeed(Enum):
    NONE = "none"
    MESSAGE = "message"
    DROPPED = "dropped"
    OVERSIZE = "oversize"


class BleChunker:
    """Client → device: splits one message into packets of `mtu - 5` payload bytes (BleChunker)."""

    def __init__(self, mtu: int = MIN_MTU) -> None:
        self._max = MIN_MTU - 5
        self._seq = 0
        self._first = True
        self.set_mtu(mtu)

    def set_mtu(self, mtu: int) -> None:
        """Payload mtu - 5: one ATT value holds mtu - 3 bytes and the packet header takes 2 of them."""
        self._max = min(max(mtu, MIN_MTU), MAX_MTU) - 5

    def fit(self, max_value: int) -> None:
        """set_mtu() from the size of one ATT value (mtu - 3), which is what bleak reports."""
        self.set_mtu(max_value + 3)

    @property
    def payload_max(self) -> int:
        return self._max

    @property
    def seq(self) -> int:
        return self._seq

    def reset(self) -> None:
        self._first = True

    def chunk(self, message: bytes) -> list[bytes]:
        """Packets for one whole message; an empty message still produces one (first|last) packet."""
        out = []
        off = 0
        while True:
            take = min(len(message) - off, self._max)
            last = off + take >= len(message)
            flags = (FLAG_LAST if last else 0) | (FLAG_FIRST if self._first else 0)
            out.append(bytes((self._seq, flags)) + message[off : off + take])
            self._seq = (self._seq + 1) & 0xFF
            off += take
            self._first = last
            if last:
                return out


class BleReassembler:
    """Device → client: rebuilds messages (BleReassembler). A seq gap or a stray continuation drops the partial
    message, a repeated seq is ignored, an oversize message is skipped up to its last chunk."""

    def __init__(self, cap: int = MAX_MESSAGE) -> None:
        self.cap = cap
        self._buf = bytearray()
        self._ready: bytes | None = None
        self._expect = 0
        self._open = False
        self._skip = False

    @property
    def message(self) -> bytes | None:
        """The last complete message, valid until the next feed() that returns MESSAGE."""
        return self._ready

    @property
    def partial(self) -> bool:
        return self._open

    @property
    def partial_length(self) -> int:
        return len(self._buf) if self._open else 0

    def feed(self, pkt: bytes | bytearray) -> BleFeed:
        if len(pkt) < 2:
            return BleFeed.DROPPED
        seq, flags = pkt[0], pkt[1]
        if flags & FLAG_FIRST:
            self._open = True
            self._skip = False
            self._buf.clear()
        elif self._skip:
            if seq == self._expect:
                self._expect = (self._expect + 1) & 0xFF
                if flags & FLAG_LAST:
                    self._skip = False
            return BleFeed.NONE
        elif not self._open:
            return BleFeed.DROPPED
        elif seq == (self._expect - 1) & 0xFF:
            return BleFeed.NONE
        elif seq != self._expect:
            self._open = False
            self._buf.clear()
            return BleFeed.DROPPED
        self._expect = (seq + 1) & 0xFF
        if len(self._buf) + len(pkt) - 2 > self.cap:
            self._open = False
            self._skip = not flags & FLAG_LAST
            self._buf.clear()
            return BleFeed.OVERSIZE
        self._buf += pkt[2:]
        if flags & FLAG_LAST:
            self._open = False
            self._ready = bytes(self._buf)
            self._buf.clear()
            return BleFeed.MESSAGE
        return BleFeed.NONE

    def reset(self) -> None:
        self._open = self._skip = False
        self._buf.clear()
        self._ready = None
