"""Widget and value model of one device, mirroring web/src/store.ts."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from .codec import is_number

# Boot time estimates closer than this to the last one are treated as the same boot.
BOOT_TIME_TOLERANCE_S = 60.0


@dataclass
class UiModel:
    """The last `ui` with every `prop` merged in, plus the last value per widget id."""

    rev: int = -1
    widgets: dict[str, dict[str, Any]] = field(default_factory=dict)
    values: dict[str, Any] = field(default_factory=dict)
    received_ui: bool = False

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
        return True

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

    def apply_hello(self, msg: dict[str, Any], now: float | None = None) -> None:
        self.hello = dict(msg)
        self._update_boot_time(msg.get("up"), now)

    def apply_info(self, msg: dict[str, Any], now: float | None = None) -> None:
        self.info = {k: v for k, v in msg.items() if k not in ("t", "cmd")}
        self._update_boot_time(msg.get("up"), now)

    def _update_boot_time(self, up: Any, now: float | None) -> None:
        """Boot time from uptime in ms; kept stable unless it moves by more than the tolerance."""
        if not is_number(up) or up < 0:
            return
        boot = (time.time() if now is None else now) - up / 1000
        if self.boot_time is None or abs(boot - self.boot_time) > BOOT_TIME_TOLERANCE_S:
            self.boot_time = boot
