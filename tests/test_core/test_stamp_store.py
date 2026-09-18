"""Headless unit tests for ``core/stamp_store.py`` (quick-260917-x3j Task 1).

Qt-free (the ``unit`` marker): the store is stdlib-only + loguru +
``project_io._atomic_write_bytes``, exactly like ``core/text_style.py``.
Coverage: round-trip fidelity (incl. a realistic ``TextStyle.to_dict()``
style block), the tolerant loader's [] / partial-skip contracts, the
save-time empty-text rejection, the atomic-write surface, style-dict
isolation, the non-ASCII (``ensure_ascii=False``) round-trip, and the
``global_stamps_path`` shape over a monkeypatched home.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from manga_ai_studio.core.stamp_store import (
    STAMPS_FILENAME,
    STAMPS_SCHEMA_VERSION,
    Stamp,
    global_stamps_path,
    load_stamps,
    save_stamps,
)
from manga_ai_studio.core.text_style import TextStyle


def _stamp(name: str = "BOOM", text: str = "BOOM!!", **style_kw) -> Stamp:
    """A stamp whose style block is a REAL TextStyle projection.

    ``style_*`` kwargs map onto the ``bold``-style flags (``style_bold`` ->
    ``bold``) to keep the call sites unambiguous.
    """
    mapped = {k.removeprefix("style_"): v for k, v in style_kw.items()}
    return Stamp(name=name, text=text, style=TextStyle(**mapped).to_dict())


# ----------------------------------------------------------------- round-trip


@pytest.mark.unit
def test_save_then_load_round_trips_names_texts_styles(tmp_path: Path) -> None:
    """Two stamps (one realistic TextStyle style) survive save -> load."""
    a = _stamp("BOOM", "BOOM!!", bold=True, color="#ff2222")
    b = _stamp(
        "heart",
        "♥",
        font_family="Some Font",
        outline={"enabled": True, "color": "#ffffff", "width_px": 4.0},
    )
    path = tmp_path / STAMPS_FILENAME

    save_stamps(path, [a, b])
    loaded = load_stamps(path)

    assert [s.name for s in loaded] == ["BOOM", "heart"]
    assert [s.text for s in loaded] == ["BOOM!!", "♥"]
    assert loaded[0].style == a.style
    assert loaded[1].style == b.style


@pytest.mark.unit
def test_written_file_carries_schema_version_one(tmp_path: Path) -> None:
    path = tmp_path / STAMPS_FILENAME
    save_stamps(path, [_stamp()])
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["version"] == STAMPS_SCHEMA_VERSION == 1
    assert isinstance(data["stamps"], list) and len(data["stamps"]) == 1


@pytest.mark.unit
def test_ensure_ascii_false_round_trip_japanese(tmp_path: Path) -> None:
    """A Japanese name/text survives LITERALLY (ensure_ascii=False, UTF-8)."""
    path = tmp_path / STAMPS_FILENAME
    raw_bytes = path  # noqa: F841 — (name shadow guard; real use below)
    target = tmp_path / "jp.json"
    save_stamps(target, [_stamp("ドン", "ドン!!")])

    raw = target.read_bytes()
    assert "ドン".encode("utf-8") in raw, "text must be stored literally, not \\u-escaped"

    loaded = load_stamps(target)
    assert loaded[0].name == "ドン"
    assert loaded[0].text == "ドン!!"


# ------------------------------------------------------------ tolerant load


@pytest.mark.unit
def test_missing_file_loads_empty(tmp_path: Path) -> None:
    assert load_stamps(tmp_path / "nope.json") == []


@pytest.mark.unit
def test_malformed_json_loads_empty_no_raise(tmp_path: Path) -> None:
    path = tmp_path / STAMPS_FILENAME
    path.write_bytes(b"{ not json !!")
    assert load_stamps(path) == []


@pytest.mark.unit
def test_top_level_not_a_dict_loads_empty(tmp_path: Path) -> None:
    path = tmp_path / STAMPS_FILENAME
    path.write_bytes(json.dumps([1, 2, 3]).encode("utf-8"))
    assert load_stamps(path) == []


@pytest.mark.unit
def test_newer_schema_version_loads_empty(tmp_path: Path) -> None:
    """version 999 (> supported 1) is ignored wholesale — never raised on."""
    path = tmp_path / STAMPS_FILENAME
    payload = {
        "version": 999,
        "stamps": [{"name": "future", "text": "x", "style": {}}],
    }
    path.write_bytes(json.dumps(payload).encode("utf-8"))
    assert load_stamps(path) == []


@pytest.mark.unit
def test_tolerant_entries_partial_skip(tmp_path: Path) -> None:
    """Non-dicts / missing keys / empty-text entries are skipped; good ones
    load."""
    path = tmp_path / STAMPS_FILENAME
    payload = {
        "version": 1,
        "stamps": [
            42,  # non-dict -> skip
            {"name": "ok", "text": "hello", "style": {"bold": True}, "extra": 1},
            {"text": "no name"},  # missing name -> still loads (coerced "")
            {"name": "empty", "text": ""},  # empty text -> skip
            {"name": "ws", "text": "   "},  # whitespace-only text -> skip
            {"name": "badstyle", "text": "x", "style": "garbage"},  # style -> {}
        ],
    }
    path.write_bytes(json.dumps(payload).encode("utf-8"))

    loaded = load_stamps(path)
    assert [s.text for s in loaded] == ["hello", "no name", "x"]
    assert loaded[0].style == {"bold": True}
    assert loaded[0].name == "ok"
    # unknown keys ignored, non-dict style degrades to {}
    assert loaded[2].style == {}


@pytest.mark.unit
def test_from_dict_non_dict_returns_none() -> None:
    assert Stamp.from_dict(None) is None
    assert Stamp.from_dict("nope") is None
    assert Stamp.from_dict(7) is None


# ------------------------------------------------------------ save rejection


@pytest.mark.unit
def test_save_rejects_empty_text_before_writing(tmp_path: Path) -> None:
    path = tmp_path / STAMPS_FILENAME
    with pytest.raises(ValueError):
        save_stamps(path, [_stamp("ok", "fine"), _stamp("bad", "")])
    assert not path.exists(), "rejection must happen BEFORE any bytes land"
    assert not list(tmp_path.glob("*.tmp"))
    assert not list(tmp_path.glob(".mas-*.tmp"))


# ------------------------------------------------------------ atomic surface


@pytest.mark.unit
def test_second_save_wins_no_tmp_leftovers(tmp_path: Path) -> None:
    """Save twice over one path: second wins, zero temp-file leftovers."""
    path = tmp_path / STAMPS_FILENAME
    save_stamps(path, [_stamp("one", "first")])
    save_stamps(path, [_stamp("two", "second")])

    loaded = load_stamps(path)
    assert [s.name for s in loaded] == ["two"]
    assert list(tmp_path.iterdir()) == [path], "no *.tmp / .mas-*.tmp leftovers"


@pytest.mark.unit
def test_save_creates_missing_parent_dirs(tmp_path: Path) -> None:
    """_atomic_write_bytes' parent-mkdir covers an uncreated target dir."""
    target = tmp_path / "deep" / "nested" / STAMPS_FILENAME
    save_stamps(target, [_stamp()])
    assert target.exists()
    assert load_stamps(target)[0].text


# --------------------------------------------------------- style isolation


@pytest.mark.unit
def test_style_dict_isolation_across_loads(tmp_path: Path) -> None:
    """Mutating a loaded stamp's style dict never mutates the next load."""
    path = tmp_path / STAMPS_FILENAME
    save_stamps(path, [_stamp("iso", "text", bold=True)])

    first = load_stamps(path)[0]
    first.style["bold"] = False
    first.style["injected"] = True

    second = load_stamps(path)[0]
    assert second.style["bold"] is True
    assert "injected" not in second.style


@pytest.mark.unit
def test_to_dict_returns_fresh_projection_each_call() -> None:
    s = _stamp(style_bold=True)
    assert s.style["bold"] is True
    d1 = s.to_dict()
    d1["text"] = "mutated"
    d1["style"]["bold"] = False
    assert s.text != "mutated"
    assert s.style["bold"] is True
    assert s.to_dict() is not d1


# -------------------------------------------------------- global path shape


@pytest.mark.unit
def test_global_stamps_path_uses_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Ends with .manga_ai_studio/stamps.json under (monkeypatched) home."""
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    p = global_stamps_path()
    assert p == tmp_path / ".manga_ai_studio" / "stamps.json"
    assert p.name == STAMPS_FILENAME
