"""Shared protocol test data from protocol/vectors (same files web/test/vectors.ts reads)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

PROTOCOL_DIR = Path(os.environ.get("ESPFACE_PROTOCOL_DIR", Path(__file__).resolve().parents[3] / "protocol"))


def load_vectors() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for path in sorted((PROTOCOL_DIR / "vectors").glob("*.json")):
        out.extend(json.loads(path.read_text("utf-8")))
    return out
