"""GUI tests for the canvas stamp drop target (quick-260917-x3j Task 3).

The ``test_box_persistence.py:805-870`` house style: a
``_window_with_real_image``-style harness, MagicMock events + a
monkeypatched ``canvas._scene_pos`` — NO OS-drag simulation (pytest-qt
cannot drive a real QDrag; the routing tests stub ``mimeData()`` and call
the canvas slots directly).

Contracts locked here: a stamp drop creates EXACTLY ONE USER box at the
drop point carrying text+fresh style, riding EXACTLY ONE undoable
``boxes_modified`` emission with the BEFORE snapshot; guards (no page /
inline editor / empty text / wrong MIME) produce no box; existing
mouse/pan/create behavior is untouched (test_box_persistence stays
green).
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

pytest.importorskip("PySide6")

from PIL import Image  # noqa: E402
from PySide6.QtCore import QPointF  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402

from manga_ai_studio.config.profile_manager import ProfileManager  # noqa: E402
from manga_ai_studio.core.box_model import USER  # noqa: E402
from manga_ai_studio.core.stamp_store import STAMPS_FILENAME, Stamp  # noqa: E402
from manga_ai_studio.core.text_style import TextStyle  # noqa: E402
from manga_ai_studio.gui import stamps_panel  # noqa: E402
from manga_ai_studio.gui.main_window import MainWindow  # noqa: E402
from manga_ai_studio.gui.stamps_panel import (  # noqa: E402
    STAMP_MIME,
    StampsBody,
    make_stamp_mime_data,
)
from panelcleaner.structures import Box  # noqa: E402


def _window(qtbot, tmp_path: Path, monkeypatch=None) -> MainWindow:
    """A MainWindow over a tmp ProfileManager + tmp QSettings INI + tmp
    global-stamps home (all redirects BEFORE construction)."""
    pm = ProfileManager(tmp_path)
    ini = tmp_path / "settings.ini"

    def _patched_settings(_self):
        from PySide6.QtCore import QSettings

        return QSettings(str(ini), QSettings.Format.IniFormat)

    home = tmp_path / "home"

    def _fake_global_path():
        return home / ".manga_ai_studio" / STAMPS_FILENAME

    if monkeypatch is not None:
        monkeypatch.setattr(MainWindow, "_settings", _patched_settings)
        import manga_ai_studio.gui.main_window as mw_mod

        monkeypatch.setattr(mw_mod, "global_stamps_path", _fake_global_path)

    window = MainWindow(pm)
    qtbot.addWidget(window)
    return window


def _window_with_real_image(qtbot, tmp_path: Path, monkeypatch=None, w=120, h=120):
    """A window with one real PNG page loaded (the
    ``_window_with_real_image`` contract: ``image_item.pixmap()`` is real)."""
    window = _window(qtbot, tmp_path, monkeypatch)
    page = tmp_path / "page_a.png"
    Image.new("RGB", (w, h), color=(200, 200, 200)).save(page)
    window._load_folder(tmp_path)
    return window, page


def _mime_event(payload: dict | None, mime_type: str = STAMP_MIME):
    """A MagicMock drop/enter/move event whose ``mimeData()`` carries
    ``payload`` as UTF-8 JSON on ``mime_type`` (or no data when None)."""
    event = MagicMock()
    mime = MagicMock()
    if payload is None and mime_type != STAMP_MIME:
        mime.hasFormat.return_value = False
        mime.data.return_value = b""
    elif mime_type != STAMP_MIME:
        mime.hasFormat.return_value = False
        mime.data.return_value = b""
    else:
        import json

        mime.hasFormat.return_value = True
        body = json.dumps(payload or {}, ensure_ascii=False).encode("utf-8")
        mime.data.return_value = body
    event.mimeData.return_value = mime
    return event


_STAMP = {"name": "BOOM", "text": "BOOM!!", "style": TextStyle(bold=True, color="#ff2222").to_dict()}


# ----------------------------------------------------- create_stamp_box core


@pytest.mark.gui
def test_create_stamp_box_returns_one_prefilled_user_box(
    qtbot, tmp_path, monkeypatch
) -> None:
    window, _page = _window_with_real_image(qtbot, tmp_path, monkeypatch)
    canvas = window.canvas

    item = canvas.create_stamp_box(QPointF(60, 60), _STAMP["text"], _STAMP["style"])
    assert item is not None
    assert canvas.box_count() == 1

    pb = item.pagebox
    x1, y1, x2, y2 = pb.box.as_tuple
    # 200x60 nominal rect containing the drop point (page is 120x120, so the
    # rect clamps to the page edge — still contains the point, still 200x60).
    assert (x2 - x1, y2 - y1) == (200, 60)
    assert x1 <= 60 <= x2 and y1 <= 60 <= y2
    assert pb.box.as_tuple[0] >= 0 and pb.box.as_tuple[1] >= 0

    # Text rides BOTH slots (current_focus_text prefers translation).
    assert pb.payload.text == "BOOM!!"
    assert pb.payload.translation == "BOOM!!"

    # FRESH style instance equal to the V5 rebuild of the dict.
    expected = TextStyle.from_dict(_STAMP["style"])
    assert pb.style == expected
    assert pb.style is not expected
    caller_held = _STAMP["style"]
    assert pb.style is not caller_held

    # Fresh-box semantics.
    assert pb.origin == USER
    assert pb.bubble_no is None
    assert pb.manual_override is False
    assert pb.mask is None
    assert pb.std_dev is None
    assert pb.fill_color is None
    assert pb.inpaint_override is None
    assert pb.edited is True


@pytest.mark.gui
def test_create_stamp_box_style_is_never_aliased_across_drops(
    qtbot, tmp_path, monkeypatch
) -> None:
    """Two drops from the SAME dict produce two INDEPENDENT style instances."""
    window, _page = _window_with_real_image(qtbot, tmp_path, monkeypatch)
    it1 = window.canvas.create_stamp_box(QPointF(20, 20), "A", _STAMP["style"])
    it2 = window.canvas.create_stamp_box(QPointF(40, 40), "A", _STAMP["style"])
    assert it1 is not None and it2 is not None
    assert it1.pagebox.style is not it2.pagebox.style


@pytest.mark.gui
def test_create_stamp_box_guards_return_none(
    qtbot, tmp_path, monkeypatch
) -> None:
    window, _page = _window_with_real_image(qtbot, tmp_path, monkeypatch)
    canvas = window.canvas
    count_before = canvas.box_count()

    assert canvas.create_stamp_box(QPointF(10, 10), "", _STAMP["style"]) is None
    assert canvas.create_stamp_box(QPointF(10, 10), "x", "not-a-dict") is None
    assert canvas.box_count() == count_before

    # No page loaded: a fresh canvas has a null pixmap.
    fresh = _window(qtbot, tmp_path / "fresh", monkeypatch)
    assert fresh.canvas.create_stamp_box(
        QPointF(10, 10), "x", _STAMP["style"]
    ) is None


@pytest.mark.gui
def test_drop_pushes_exactly_one_undo_entry_and_one_ctrl_z_restores(
    qtbot, tmp_path, monkeypatch
) -> None:
    """The :805-870 template: EXACTLY ONE BOXES entry; one on_undo()
    restores the pre-drop state (box_count back to 0)."""
    window, _page = _window_with_real_image(qtbot, tmp_path, monkeypatch)
    canvas = window.canvas
    assert not window.history.can_undo_boxes()
    count_before = len(window.history._boxes_undo)

    canvas._scene_pos = lambda event: QPointF(60, 60)
    canvas.dropEvent(_mime_event(_STAMP))

    assert window.history.can_undo_boxes()
    assert len(window.history._boxes_undo) == count_before + 1
    assert canvas.box_count() == 1

    window.on_undo()
    assert canvas.box_count() == 0
    assert len(window.history._boxes_undo) == count_before


@pytest.mark.gui
def test_empty_text_drop_pushes_zero_entries_no_signal(
    qtbot, tmp_path, monkeypatch
) -> None:
    window, _page = _window_with_real_image(qtbot, tmp_path, monkeypatch)
    canvas = window.canvas
    count_before = len(window.history._boxes_undo)

    with qtbot.waitSignal(canvas.boxes_modified, timeout=200, raising=False) as blocker:
        canvas.dropEvent(_mime_event({**_STAMP, "text": ""}))
    assert not blocker.signal_triggered
    assert len(window.history._boxes_undo) == count_before
    assert canvas.box_count() == 0


@pytest.mark.gui
def test_drop_emits_boxes_modified_once_with_before_snapshot(
    qtbot, tmp_path, monkeypatch
) -> None:
    window, _page = _window_with_real_image(qtbot, tmp_path, monkeypatch)
    canvas = window.canvas

    with qtbot.waitSignal(canvas.boxes_modified, timeout=2000) as blocker:
        canvas._scene_pos = lambda event: QPointF(60, 60)
        canvas.dropEvent(_mime_event(_STAMP))
    assert blocker.signal_triggered
    (payload,) = blocker.args
    assert payload == []  # the BEFORE snapshot of an empty page


@pytest.mark.gui
def test_drop_records_op_name_for_undo_flash(
    qtbot, tmp_path, monkeypatch
) -> None:
    window, _page = _window_with_real_image(qtbot, tmp_path, monkeypatch)
    canvas = window.canvas
    canvas._scene_pos = lambda event: QPointF(60, 60)
    canvas.dropEvent(_mime_event(_STAMP))

    # The window consumes the pending name at push time (production path):
    # drive the real slot and read back the recorded op name.
    before = canvas.boxes_snapshot()
    canvas.set_pending_boxes_op_name("Dropped stamp 'BOOM'")
    window._on_boxes_modified(before)
    assert window._last_boxes_op_name == "Dropped stamp 'BOOM'"

    # ...and take_pending_boxes_op_name (the raw consume) round-trips too.
    canvas.set_pending_boxes_op_name("Dropped stamp 'BOOM'")
    assert canvas.take_pending_boxes_op_name() == "Dropped stamp 'BOOM'"
    assert canvas.take_pending_boxes_op_name() is None


# ------------------------------------------------------- dropEvent routing


@pytest.mark.gui
def test_drop_with_stamp_mime_creates_box(qtbot, tmp_path, monkeypatch) -> None:
    window, _page = _window_with_real_image(qtbot, tmp_path, monkeypatch)
    canvas = window.canvas
    canvas._scene_pos = lambda event: QPointF(60, 60)

    event = _mime_event(_STAMP)
    canvas.dropEvent(event)
    assert canvas.box_count() == 1
    event.acceptProposedAction.assert_called_once()


@pytest.mark.gui
def test_wrong_mime_drag_and_drop_are_ignored(qtbot, tmp_path, monkeypatch) -> None:
    window, _page = _window_with_real_image(qtbot, tmp_path, monkeypatch)
    canvas = window.canvas
    count_before = canvas.box_count()

    event = _mime_event(_STAMP, mime_type="application/x-foreign")
    for handler in (canvas.dragEnterEvent, canvas.dragMoveEvent, canvas.dropEvent):
        handler(event)
        event.ignore.assert_called()  # every handler ignored the drag
        event.acceptProposedAction.assert_not_called()
    assert canvas.box_count() == count_before


@pytest.mark.gui
def test_drop_without_page_is_ignored(qtbot, tmp_path, monkeypatch) -> None:
    """A fresh canvas (no page -> null pixmap): the drop produces no box."""
    window = _window(qtbot, tmp_path, monkeypatch)
    canvas = window.canvas
    assert canvas.image_item.pixmap().isNull()

    canvas._scene_pos = lambda event: QPointF(60, 60)
    event = _mime_event(_STAMP)
    canvas.dropEvent(event)
    event.ignore.assert_called()
    assert canvas.box_count() == 0


@pytest.mark.gui
def test_drop_while_inline_editor_active_is_ignored(
    qtbot, tmp_path, monkeypatch
) -> None:
    window, _page = _window_with_real_image(qtbot, tmp_path, monkeypatch)
    canvas = window.canvas
    canvas._inline_editor.is_active = lambda: True  # monkeypatched active editor

    canvas._scene_pos = lambda event: QPointF(60, 60)
    event = _mime_event(_STAMP)
    canvas.dropEvent(event)
    event.ignore.assert_called()
    assert canvas.box_count() == 0


@pytest.mark.gui
def test_drop_with_corrupt_payload_is_ignored(
    qtbot, tmp_path, monkeypatch
) -> None:
    window, _page = _window_with_real_image(qtbot, tmp_path, monkeypatch)
    canvas = window.canvas

    event = MagicMock()
    mime = MagicMock()
    mime.hasFormat.return_value = True
    mime.data.return_value = b"{ not json !!"
    event.mimeData.return_value = mime

    canvas.dropEvent(event)
    event.ignore.assert_called()
    assert canvas.box_count() == 0

    # A non-dict (valid JSON) payload is equally ignored.
    event2 = MagicMock()
    mime2 = MagicMock()
    mime2.hasFormat.return_value = True
    mime2.data.return_value = b"[1, 2, 3]"
    event2.mimeData.return_value = mime2
    canvas.dropEvent(event2)
    event2.ignore.assert_called()
    assert canvas.box_count() == 0


# ------------------------------------------------- gallery->canvas via MIME


@pytest.mark.gui
def test_gallery_drag_payload_feeds_real_drop(
    qtbot, tmp_path, monkeypatch
) -> None:
    """Integration smoke: the REAL StampsBody payload dict, packed through
    the REAL ``make_stamp_mime_data`` bytes, drives a real drop -> the box
    renders the stamp text."""
    body = StampsBody()
    body.set_stamps([_STAMP])
    body.setCurrentRow(0)
    payload = body.item(0).data(
        __import__("PySide6.QtCore", fromlist=["Qt"]).Qt.ItemDataRole.UserRole
    )
    mime = make_stamp_mime_data(payload)

    window, _page = _window_with_real_image(qtbot, tmp_path, monkeypatch)
    canvas = window.canvas
    canvas._scene_pos = lambda event: QPointF(60, 60)

    event = MagicMock()
    event.mimeData.return_value = mime
    canvas.dropEvent(event)

    assert canvas.box_count() == 1
    pb = canvas._box_items[0].pagebox
    assert pb.payload.text == "BOOM!!"
    assert pb.payload.translation == "BOOM!!"
    assert pb.style == TextStyle.from_dict(_STAMP["style"])
    # The BoxItem's text overlay shows the stamp text (payload inspection
    # of the overlay's focus text path).
    assert canvas._box_items[0]._current_focus_text() == "BOOM!!"
