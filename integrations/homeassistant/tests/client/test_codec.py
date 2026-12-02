"""Codec, model and HMAC against protocol/vectors and PROTOCOL.md."""

from __future__ import annotations

import json
from typing import Any

import pytest

from custom_components.espface.client import EspFaceClient, UiModel, codec, decode, encode, hmac_pin
from custom_components.espface.client.codec import MessageTooLarge
from tests.vectors import load_vectors

VECTORS = load_vectors()
D2C = [v for v in VECTORS if v["dir"] == "d2c"]
C2D = [v for v in VECTORS if v["dir"] == "c2d"]


def vector(name: str) -> dict[str, Any]:
    return next(v["msg"] for v in VECTORS if v["name"] == name)


def test_vectors_found() -> None:
    assert len(D2C) > 20
    assert len(C2D) > 20


@pytest.mark.parametrize("vec", VECTORS, ids=lambda v: v["name"])
def test_every_vector_decodes(vec: dict[str, Any]) -> None:
    text = json.dumps(vec["msg"], separators=(",", ":"))
    assert decode(text) == vec["msg"]
    assert decode(text.encode()) == vec["msg"]


@pytest.mark.parametrize("vec", D2C, ids=lambda v: v["name"])
def test_every_d2c_vector_is_dispatched_without_error(vec: dict[str, Any]) -> None:
    client = EspFaceClient(lambda: None)  # type: ignore[arg-type,return-value]
    client._dispatch(decode(json.dumps(vec["msg"])))


def test_valid_d2c_vectors_in_sequence_build_a_model() -> None:
    client = EspFaceClient(lambda: None)  # type: ignore[arg-type,return-value]
    for vec in D2C:
        if vec.get("valid", True):
            client._dispatch(vec["msg"])
    assert client.model.received_ui
    assert len(client.model.widgets) > 0
    assert client.model.values["temp"] == 21.5
    assert client.device.info["chip"] == "ESP32-S3"


def test_decode_rejects_non_objects() -> None:
    assert decode('{"t":"upd","v":{}}') == {"t": "upd", "v": {}}
    for bad in ["nope", "[1]", '{"v":1}', "null", '{"t":5}', "", b"\xff"]:
        assert decode(bad) is None


def test_builders_match_valid_c2d_vectors() -> None:
    assert codec.auth(vector("client auth reference hmac")["mac"]) == vector("client auth reference hmac")
    assert codec.time_msg(1728700000, 120) == vector("client time with tz")
    assert codec.set_value("pump", True) == vector("set bool")
    assert codec.set_value("target", 65.5) == vector("set number")
    assert codec.set_value("note", "hello") == vector("set string")
    assert codec.ev("reset") == vector("ev plain button")
    assert codec.ev("horn", 1) == vector("ev hold press")
    assert codec.ev("horn", 0) == vector("ev hold release")
    assert codec.sys("info") == vector("sys info request")
    assert codec.sys("reboot") == vector("sys reboot")


def test_hello_and_page_all() -> None:
    assert codec.hello() == {"t": "hello", "v": 1, "client": "hub"}
    assert codec.hello("0123456789abcdef0123456789abcdef") == vector("client hello hub with token")
    assert codec.page_all() == vector("page all")


def test_encode_is_compact_and_bounded() -> None:
    text = encode(codec.set_value("n", "a\nb"))
    assert "\n" not in text
    assert " " not in text
    assert encode(codec.set_value("x", 3.0)) == '{"t":"set","id":"x","v":3}'
    with pytest.raises(MessageTooLarge):
        encode(codec.set_value("x", "y" * 2048))
    with pytest.raises(ValueError, match="Out of range"):
        encode(codec.set_value("x", float("nan")))


def test_hmac_protocol_vector() -> None:
    assert (
        hmac_pin("1234", "00112233445566778899aabbccddeeff", "a1b2c3") == "03cc85f2b0409c8d81d2648f5f68c212d8feea811ba59f01908e213163e596a8"
    )


def test_hmac_every_vector() -> None:
    with_hmac = [v for v in VECTORS if "hmac" in v]
    assert with_hmac
    for v in with_hmac:
        h = v["hmac"]
        assert hmac_pin(h["pin"], h["nonce"], h["id"]) == v["msg"]["mac"]


def test_is_number() -> None:
    assert codec.is_number(1)
    assert codec.is_number(1.5)
    assert codec.is_number(-3)
    for bad in [True, False, None, "1", float("nan"), float("inf"), [1]]:
        assert not codec.is_number(bad)


class TestModel:
    def test_ui_skips_bad_and_duplicate_widgets(self) -> None:
        m = UiModel()
        assert m.apply_ui(
            {"t": "ui", "rev": 3, "w": [{"id": "a", "ty": "label"}, {"id": "a", "ty": "gauge"}, {"id": "b"}, 7, {"id": "c", "ty": "x"}]}
        )
        assert list(m.widgets) == ["a", "c"]
        assert m.widgets["a"]["ty"] == "label"
        assert m.rev == 3
        assert not m.apply_ui({"t": "ui", "rev": 4})
        assert m.rev == 3

    def test_ui_is_never_skipped_on_rev(self) -> None:
        m = UiModel()
        m.apply_ui({"t": "ui", "rev": 9, "w": [{"id": "a", "ty": "label"}]})
        m.apply_ui({"t": "ui", "rev": 1, "w": [{"id": "b", "ty": "label"}]})
        assert list(m.widgets) == ["b"]
        assert m.rev == 1

    def test_prop_merges_but_keeps_id_and_type(self) -> None:
        m = UiModel()
        m.apply_ui(vector("ui full showcase"))
        assert m.apply_prop({"t": "prop", "id": "temp", "p": {"lbl": "Hot", "vis": False, "ty": "label", "id": "zz"}}) == "temp"
        assert m.widgets["temp"]["lbl"] == "Hot"
        assert m.widgets["temp"]["vis"] is False
        assert m.widgets["temp"]["ty"] == "gauge"
        assert m.widgets["temp"]["id"] == "temp"
        assert m.apply_prop({"t": "prop", "id": "nope", "p": {"lbl": "x"}}) is None
        assert m.apply_prop({"t": "prop", "id": "temp", "p": "bad"}) is None

    def test_upd_keeps_unknown_ids(self) -> None:
        m = UiModel()
        assert m.apply_upd({"t": "upd", "v": {"ghost": 1, "temp": 2}}) == ["ghost", "temp"]
        assert m.apply_upd({"t": "upd", "v": [1]}) == []

    def test_pages(self) -> None:
        m = UiModel()
        m.apply_ui(vector("ui full showcase"))
        assert m.page_count() == 2
        assert m.page_of("temp") == "main"
        assert m.page_of("name") == "setup"
        m.apply_ui(
            {
                "t": "ui",
                "rev": 1,
                "w": [
                    {"id": "a", "ty": "page"},
                    {"id": "b", "ty": "page"},
                    {"id": "g", "ty": "group", "page": "b"},
                    {"id": "r", "ty": "row", "grp": "g"},
                    {"id": "x", "ty": "label", "row": "r"},
                ],
            }
        )
        assert m.page_of("x") == "b"
