"""Reconnect backoff shared by every espFace client (web/src/transport/ws.ts)."""

from __future__ import annotations

import random
from collections.abc import Callable

BACKOFF_BASE_MS = 500
BACKOFF_CAP_MS = 30000


def backoff_delay(attempt: int, rand: Callable[[], float] = random.random) -> float:
    """Seconds to wait: 500 ms * 2^attempt, capped at 30 s, with +-25 % jitter."""
    exp = min(BACKOFF_CAP_MS, BACKOFF_BASE_MS * 2 ** min(max(attempt, 0), 10))
    return min(BACKOFF_CAP_MS, round(exp * (0.75 + rand() * 0.5))) / 1000
