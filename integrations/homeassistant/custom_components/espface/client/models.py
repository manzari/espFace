"""Widget and value model of one device, mirroring web/src/store.ts."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .codec import is_number

# Boot time estimates closer than this to the last one are treated as the same boot.
BOOT_TIME_TOLERANCE_S = 60.0
# PROTOCOL.md 3.2: timestamps below 2^40 are device uptime in ms, the rest unix ms.
UPTIME_LIMIT = 2**40
_U32 = 2**32


class DeviceClock:
    """Device timestamps to wall ms (PROTOCOL.md 3.2). Firmware uptime is 32 bits and wraps after 49.7 days."""

    def __init__(self) -> None:
        self._ref: tuple[int, float] | None = None

    def sync(self, up: Any, wall_ms: float) -> None:
        """Anchor: the device reported uptime `up` at wall time `wall_ms` (hello, sys info)."""
        if is_number(up) and up >= 0:
            self._ref = (int(up) % _U32, wall_ms)

    def to_wall(self, ts: float, now_ms: float) -> float:
        if ts >= UPTIME_LIMIT:
            return float(ts)
        if self._ref is None:
            return now_ms
        up, wall = self._ref
        delta = (int(ts) - up + 2**31) % _U32 - 2**31
        if delta > 0:
            # Follow newer stamps so the signed 32-bit difference never spans more than one wrap.
            self._ref = (int(ts) % _U32, wall + delta)
        return wall + delta


@dataclass
class Dialog:
    """An open `dlg` (PROTOCOL.md 4.12)."""

    id: str
    kind: str
    message: str
    title: str | None = None
    default: str | None = None
    timeout: int = 60

    def same_as(self, other: Dialog) -> bool:
        return (self.kind, self.message, self.title, self.default) == (other.kind, other.message, other.title, other.default)


@dataclass
class OtaState:
    """Progress of a firmware update as the device reports it (`sys ota.*`)."""

    pct: int = 0
    done: bool = False
    ok: bool | None = None
    msg: str | None = None


@dataclass
class UiModel:
    """The last `ui` with every `prop` merged in, the last value per widget id and the newest chart point per series."""

    rev: int = -1
    widgets: dict[str, dict[str, Any]] = field(default_factory=dict)
    values: dict[str, Any] = field(default_factory=dict)
    received_ui: bool = False
    # chart id -> series id -> (wall ms, value) of the newest point
    charts: dict[str, dict[str, tuple[float, float]]] = field(default_factory=dict)

    def apply_ui(self, msg: dict[str, Any]) -> bool:
        """Replace the widget list. Never skipped on `rev`: it restarts at 1 after a reboot."""
        widgets = msg.get("w")
        if not isinstance(widgets, list):
            return False
        if isinstance(msg.get("rev"), int):
            self.rev = msg["rev"]
        self.widgets = {}
        for w in widgets:
            if not isinstance(w, dict) or not isinstance(w.get("id"), str) or not isinstance(w.get("ty"), str):
                continue
            if w["id"] in self.widgets:
                continue
            self.widgets[w["id"]] = dict(w)
        self.received_ui = True
        for cid in [c for c in self.charts if c not in self.widgets]:
            del self.charts[cid]
        return True

    def apply_pts(self, msg: dict[str, Any], to_wall: Callable[[float], float]) -> tuple[str, str] | None:
        """Keep the newest point of a series; points not newer than the one kept are skipped (store.ts onPts)."""
        cid, sid, points = msg.get("id"), msg.get("s"), msg.get("p")
        if not isinstance(cid, str) or not isinstance(sid, str) or not isinstance(points, list):
            return None
        newest = self.charts.get(cid, {}).get(sid)
        changed = False
        for p in points:
            if not isinstance(p, list) or len(p) < 2 or not is_number(p[0]) or not is_number(p[1]):
                continue
            ts = to_wall(p[0])
            if newest is not None and ts <= newest[0]:
                continue
            newest = (ts, p[1])
            changed = True
        if not changed or newest is None:
            return None
        self.charts.setdefault(cid, {})[sid] = newest
        return cid, sid

    def apply_upd(self, msg: dict[str, Any]) -> list[str]:
        values = msg.get("v")
        if not isinstance(values, dict):
            return []
        changed = []
        for wid, value in values.items():
            if isinstance(wid, str):
                self.values[wid] = value
                changed.append(wid)
        return changed

    def apply_prop(self, msg: dict[str, Any]) -> str | None:
        """Merge props into a known widget; `id` and `ty` cannot change."""
        wid = msg.get("id")
        props = msg.get("p")
        widget = self.widgets.get(wid) if isinstance(wid, str) else None
        if widget is None or not isinstance(props, dict):
            return None
        widget.update({k: v for k, v in props.items() if k not in ("id", "ty")})
        return wid

    def page_count(self) -> int:
        return sum(1 for w in self.widgets.values() if w["ty"] == "page")

    def page_of(self, widget_id: str) -> str:
        """Page id of a widget: its own, its row's or its group's, else the first page (store.ts pageOf)."""
        first = next((wid for wid, w in self.widgets.items() if w["ty"] == "page"), "")
        w = self.widgets.get(widget_id) or {}
        if w.get("page"):
            return w["page"]
        row = self.widgets.get(w.get("row") or "") or {}
        if row.get("page"):
            return row["page"]
        grp = self.widgets.get(w.get("grp") or "") or self.widgets.get(row.get("grp") or "") or {}
        return grp.get("page") or first


@dataclass
class DeviceState:
    """What the device told about itself: hello fields and the last `sys info` reply."""

    hello: dict[str, Any] = field(default_factory=dict)
    info: dict[str, Any] = field(default_factory=dict)
    boot_time: float | None = None
    clock: DeviceClock = field(default_factory=DeviceClock)
    # Wall time in ms at which the last hello arrived.
    hello_at: float = 0.0

    @property
    def device_id(self) -> str | None:
        return self.hello.get("id")

    @property
    def name(self) -> str | None:
        return self.hello.get("name")

    @property
    def caps(self) -> list[str]:
        caps = self.hello.get("caps")
        return [c for c in caps if isinstance(c, str)] if isinstance(caps, list) else []

    def has_cap(self, cap: str) -> bool:
        return cap in self.caps

    @property
    def firmware(self) -> str | None:
        fw = self.hello.get("fw") or self.info.get("fw")
        return fw if isinstance(fw, str) and fw else None

    def apply_hello(self, msg: dict[str, Any], now: float | None = None) -> None:
        self.hello = dict(msg)
        now = time.time() if now is None else now
        self.hello_at = now * 1000
        self.clock.sync(msg.get("up"), self.hello_at)
        self._update_boot_time(msg.get("up"), now)

    def apply_info(self, msg: dict[str, Any], now: float | None = None) -> None:
        self.info = {k: v for k, v in msg.items() if k not in ("t", "cmd")}
        now = time.time() if now is None else now
        self.clock.sync(msg.get("up"), now * 1000)
        self._update_boot_time(msg.get("up"), now)

    def _update_boot_time(self, up: Any, now: float | None) -> None:
        """Boot time from uptime in ms; kept stable unless it moves by more than the tolerance."""
        if not is_number(up) or up < 0:
            return
        boot = (time.time() if now is None else now) - up / 1000
        if self.boot_time is None or abs(boot - self.boot_time) > BOOT_TIME_TOLERANCE_S:
            self.boot_time = boot
