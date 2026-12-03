"""Release check helpers (ota.ts), src resolution (Image.tsx, Stream.tsx), device clock (PROTOCOL.md 3.2) and chart points."""

from __future__ import annotations

import pytest

from custom_components.espface.client import (
    DeviceClock,
    DeviceState,
    Release,
    UiModel,
    compare_versions,
    decode_data_url,
    pick_release,
    release_url,
    resolve_src,
    valid_repo,
)


@pytest.mark.parametrize(
    ("a", "b", "want"),
    [
        ("1.2.3", "1.2.3", 0),
        ("v1.2.3", "1.2.3", 0),
        ("1.10.0", "1.9.9", 1),
        ("1.2", "1.2.0", 0),
        ("1.2.0-beta", "1.2.0", -1),
        ("1.2.0", "1.2.0-rc1", 1),
        ("2.0.0", "1.99.99", 1),
        ("0.1.0", "0.0.1-fake", 1),
        ("1.2.0-rc2", "1.2.0-rc1", 1),
        ("1.0.a", "1.0.b", -1),
        ("010", "9", 1),
        ("0x10", "15", 1),
        (" v2 ", "1.9", 1),
        ("", "", 0),
    ],
)
def test_compare_versions_like_the_web(a: str, b: str, want: int) -> None:
    assert compare_versions(a, b) == want
    assert compare_versions(b, a) == -want


def test_pick_release_like_the_web() -> None:
    rel = pick_release(
        {
            "tag_name": "v1.3.0",
            "html_url": "https://github.com/o/r/releases/tag/v1.3.0",
            "assets": [
                {"name": "notes.txt", "browser_download_url": "x"},
                {"name": "fw-esp32.BIN", "browser_download_url": "https://dl/fw-esp32.bin"},
                {"name": "fw-s3.bin", "browser_download_url": "https://dl/fw-s3.bin"},
            ],
        }
    )
    assert rel == Release("v1.3.0", "https://dl/fw-esp32.bin", "fw-esp32.BIN", "https://github.com/o/r/releases/tag/v1.3.0")
    assert pick_release({"tag_name": "v2", "assets": []}) == Release("v2", None, None, None)
    assert pick_release({"name": " 3.0 "}) == Release("3.0", None, None, None)
    assert pick_release({"tag_name": "", "name": "x"}) is None
    assert pick_release({}) is None
    assert pick_release([1]) is None
    assert pick_release({"tag_name": "v1", "assets": [{"name": "a.bin"}, 5]}) == Release("v1", None, "a.bin", None)


def test_repo_and_release_url() -> None:
    assert valid_repo("manzari/espFace") == "manzari/espFace"
    assert valid_repo("a.b/c-d_e") == "a.b/c-d_e"
    for bad in [None, 5, "", "noslash", "a/b/c", "../x", "a/..", "a/b?x=1", "a /b"]:
        assert valid_repo(bad) is None
    assert release_url("o/r") == "https://api.github.com/repos/o/r/releases/latest"


def test_resolve_src() -> None:
    assert resolve_src("192.168.1.5", 80, "/cam.jpg") == "http://192.168.1.5:80/cam.jpg"
    assert resolve_src("192.168.1.5", 8080, "img/a.png") == "http://192.168.1.5:8080/img/a.png"
    assert resolve_src("fe80::1", 80, "a.png") == "http://[fe80::1]:80/a.png"
    assert resolve_src("h", 80, "https://example.com/x.png") == "https://example.com/x.png"
    assert resolve_src("h", 80, "//cdn.example.com/x.png") == "http://cdn.example.com/x.png"
    assert resolve_src("h", 80, " http://192.168.1.60:81/stream ") == "http://192.168.1.60:81/stream"
    assert resolve_src("h", 80, "data:image/png;base64,AAAA") == "data:image/png;base64,AAAA"
    for bad in [None, "", "  ", 5, "javascript:alert(1)", "file:///etc/passwd", "ftp://x/y"]:
        assert resolve_src("h", 80, bad) is None


def test_decode_data_url() -> None:
    assert decode_data_url("data:image/png;base64,aGk=") == ("image/png", b"hi")
    assert decode_data_url("DATA:image/svg+xml,%3Csvg%2F%3E") == ("image/svg+xml", b"<svg/>")
    assert decode_data_url("data:,x") == ("text/plain", b"x")
    assert decode_data_url("data:image/png;base64") is None
    assert decode_data_url("http://x") is None


def test_device_clock_rebases_uptime() -> None:
    clock = DeviceClock()
    assert clock.to_wall(5, now_ms=123.0) == 123.0
    clock.sync(10_000, 1_000_000.0)
    assert clock.to_wall(9_000, 0) == 999_000.0
    assert clock.to_wall(12_000, 0) == 1_002_000.0
    assert clock.to_wall(2**40 + 7, 0) == float(2**40 + 7)
    clock.sync(-1, 5.0)
    clock.sync("x", 5.0)
    assert clock.to_wall(12_000, 0) == 1_002_000.0


def test_device_clock_survives_the_32_bit_wrap() -> None:
    clock = DeviceClock()
    clock.sync(2**32 - 1000, 1_000_000.0)
    assert clock.to_wall(500, 0) == 1_001_500.0
    assert clock.to_wall(2**32 - 2000, 0) == 999_000.0
    # Stamps that keep coming move the anchor, so a session longer than 24.8 days stays ordered.
    t, wall = 500, 1_001_500.0
    for _ in range(40):
        t = (t + 2**30) % 2**32
        wall += 2**30
        assert clock.to_wall(t, 0) == wall


def test_device_state_hello_and_info_anchor_the_clock() -> None:
    dev = DeviceState()
    dev.apply_hello({"t": "hello", "up": 5000, "fw": "1.2.0"}, now=100.0)
    assert dev.hello_at == 100_000.0
    assert dev.clock.to_wall(4000, 0) == 99_000.0
    assert dev.firmware == "1.2.0"
    dev.apply_info({"t": "sys", "cmd": "info", "up": 65_000}, now=160.0)
    assert dev.clock.to_wall(65_000, 0) == 160_000.0
    assert DeviceState(info={"fw": "2"}).firmware == "2"
    assert DeviceState(hello={"fw": ""}).firmware is None


def test_chart_points_model() -> None:
    m = UiModel()
    m.apply_ui({"t": "ui", "w": [{"id": "c", "ty": "chart"}]})
    wall = float
    assert m.apply_pts({"id": "c", "s": "a", "p": [[1, 1.0], [3, 3.0], [2, 2.0]]}, wall) == ("c", "a")
    assert m.charts["c"]["a"] == (3.0, 3.0)
    assert m.apply_pts({"id": "c", "s": "a", "p": [[3, 9.0]]}, wall) is None
    assert m.apply_pts({"id": "c", "s": 1, "p": []}, wall) is None
    assert m.apply_pts({"id": "c", "s": "a", "p": [[True, 1], [4, "x"], [5, float("nan")]]}, wall) is None
    assert m.apply_pts({"id": "other", "s": "a", "p": [[1, 1]]}, wall) == ("other", "a")
    m.apply_ui({"t": "ui", "w": [{"id": "c", "ty": "chart"}]})
    assert list(m.charts) == ["c"]
