"""GitHub release check of the sketch's `repo`, mirroring web/src/sys/ota.ts."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

_REPO = re.compile(r"[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}")
_VERSION = re.compile(r"v?([0-9A-Za-z.]*)(?:-([0-9A-Za-z.-]+))?")


def valid_repo(repo: Any) -> str | None:
    """`owner/name` as `sys info` reports it; anything else would change the API path."""
    if isinstance(repo, str) and _REPO.fullmatch(repo) and ".." not in repo:
        return repo
    return None


def release_url(repo: str) -> str:
    return f"https://api.github.com/repos/{repo}/releases/latest"


def _js_number(s: str) -> float | None:
    """JavaScript Number() for the strings _VERSION can capture; None for NaN and infinities."""
    try:
        n = float(s)
    except ValueError:
        try:
            n = float(int(s, 0)) if s[:2].lower() in ("0x", "0o", "0b") else math.nan
        except ValueError:
            n = math.nan
    return n if math.isfinite(n) else None


def _sign(a: Any, b: Any) -> int:
    return (a > b) - (a < b)


def compare_versions(a: str, b: str) -> int:
    """Loose semver: "v1.2.3-beta" < "1.2.3" < "1.10.0"; non-numeric segments compare as strings."""

    def parse(v: str) -> tuple[list[str], str]:
        m = _VERSION.match(v.strip())
        core, pre = (m.group(1), m.group(2) or "") if m else ("", "")
        return [s for s in core.split(".") if s], pre

    (xc, xp), (yc, yp) = parse(a), parse(b)
    for i in range(max(len(xc), len(yc))):
        p = xc[i] if i < len(xc) else "0"
        q = yc[i] if i < len(yc) else "0"
        np_, nq = _js_number(p), _js_number(q)
        c = _sign(np_, nq) if np_ is not None and nq is not None else _sign(p, q)
        if c:
            return c
    if xp and not yp:
        return -1
    if not xp and yp:
        return 1
    return _sign(xp, yp)


@dataclass(frozen=True)
class Release:
    version: str
    url: str | None
    asset: str | None
    page: str | None


def pick_release(r: Any) -> Release | None:
    """Tag as the version, the first `.bin` asset as the image (ota.ts pickRelease)."""
    if not isinstance(r, dict):
        return None
    raw = r.get("tag_name") if r.get("tag_name") is not None else r.get("name")
    version = raw.strip() if isinstance(raw, str) else ""
    if not version:
        return None
    assets = r.get("assets") if isinstance(r.get("assets"), list) else []
    binary = next(
        (a for a in assets if isinstance(a, dict) and isinstance(a.get("name"), str) and a["name"].lower().endswith(".bin")),
        None,
    )
    url = binary.get("browser_download_url") if binary else None
    page = r.get("html_url")
    return Release(
        version=version,
        url=url if isinstance(url, str) and url else None,
        asset=binary["name"] if binary else None,
        page=page if isinstance(page, str) and page else None,
    )
