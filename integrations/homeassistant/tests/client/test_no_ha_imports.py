"""client/ must stay free of Home Assistant so it can become a PyPI package. bleak is allowed for the BLE transport."""

from __future__ import annotations

import ast
from pathlib import Path

CLIENT = Path(__file__).resolve().parents[2] / "custom_components" / "espface" / "client"


def test_client_has_no_homeassistant_imports() -> None:
    files = sorted(CLIENT.glob("*.py"))
    assert files
    for path in files:
        for node in ast.walk(ast.parse(path.read_text("utf-8"))):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            for name in names:
                assert not name.startswith("homeassistant"), f"{path.name} imports {name}"
                assert name.split(".")[0] in {
                    "aiohttp",
                    "asyncio",
                    "base64",
                    "binascii",
                    "bleak",
                    "contextlib",
                    "dataclasses",
                    "enum",
                    "hashlib",
                    "hmac",
                    "json",
                    "logging",
                    "math",
                    "random",
                    "re",
                    "time",
                    "typing",
                    "urllib",
                    "collections",
                    "abc",
                    "__future__",
                }, f"{path.name} imports {name}"
