"""Wait for the fake-device containers to listen before the first test."""

from __future__ import annotations

import os
import socket
import time
from urllib.parse import urlsplit

import pytest

VARS = [
    "ESPFACE_FAKE_WS",
    "ESPFACE_FAKE_WS_DROP",
    "ESPFACE_FAKE_WS_BUSY",
    "ESPFACE_FAKE_WS_FLAKY",
    "ESPFACE_FAKE_WS_LEGACY",
    "ESPFACE_FAKE_WS_NOENC",
    "ESPFACE_FAKE_WS_REQENC",
]


def _wait_listening(url: str, deadline: float) -> None:
    parts = urlsplit(url)
    while True:
        try:
            socket.create_connection((parts.hostname, parts.port or 80), timeout=1).close()
            return
        except OSError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.2)


@pytest.fixture(scope="session", autouse=True)
def fake_devices_listening() -> None:
    deadline = time.monotonic() + 30
    for var in VARS:
        if url := os.environ.get(var):
            _wait_listening(url, deadline)
