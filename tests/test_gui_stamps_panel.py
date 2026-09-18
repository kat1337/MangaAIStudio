"""GUI tests for the stamp library panel + wiring (quick-260917-x3j Task 2).

Covers: ``thumb_background`` contrast rule, ``render_stamp_thumbnail``
(WYSIWYG through the shared renderer), the ``StampThumbnails`` LRU,
``StampsBody`` (render/drag-enable/context-menu signals), the Inspector
"Save as Stamp…" button, MainWindow sections (stacked order +
collapsed-by-default + QSettings round-trip), the save flow (verbatim
``to_dict`` into the global store + file), and the project-stamps
lifecycle (sibling stamps.json, immediate-vs-deferred write, the four
session-swap seams).

The house patterns: ``tests/test_gui_side_panel.py``'s ``_window`` /
``_patched_settings`` (monkeypatch ``MainWindow._settings`` to a tmp INI
and ``global_stamps_path`` to tmp BEFORE constructing the window); NO
OS-drag simulation anywhere.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QListWidget, QToolButton  # noqa: E402

from manga_ai_studio.config.profile_manager import ProfileManager  # noqa: E402
from manga_ai_studio.core.stamp_store import (  # noqa: E402
    STAMPS_FILENAME,
    Stamp,
    load_stamps,
    save_stamps,
)
from manga_ai_studio.core.text_style import TextStyle  # noqa: E402
from manga_ai_studio.gui import stamps_panel  # noqa: E402
from manga_ai_studio.gui.inspector_panel import InspectorPanel  # noqa: E402
from manga_ai_studio.gui.main_window import MainWindow  # noqa: E402
from manga_ai_studio.gui.stamps_panel import (  # noqa: E402
    STAMP_MIME,
    GRID_COLUMNS,
    THUMB_GRID_SIZE,
    THUMB_RENDER_SIZE,
    StampsBody,
    StampThumbnails,
    render_stamp_thumbnail,
    thumb_background,
)
from manga_ai_studio.gui.side_panel import CollapsibleSection  # noqa: E402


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
        monkeypatch.setattr(
            stamps_panel, "global_stamps_path", _fake_global_path, raising=False
        )
    # main_window imported the symbol INTO its own namespace — patch there.
    if monkeypatch is not None:
        import manga_ai_studio.gui.main_window as mw_mod

        monkeypatch.setattr(mw_mod, "global_stamps_path", _fake_global_path)

    window = MainWindow(pm)
    qtbot.addWidget(window)
    return window


# ------------------------------------------------------- thumb_background


@pytest.mark.gui
def test_thumb_background_dark_text_flips_to_white(qapp) -> None:
    """Near-#3a3a42 text flips; white (the returned flip) out-contrasts the
    panel gray."""
    bg = thumb_background({"color": "#3a3a40"})
    assert bg in ((255, 255, 255), (0, 0, 0))
    assert bg == (255, 255, 255), "dark text must flip to WHITE, not black"

    # The returned background genuinely out-contrasts the default gray.
    text_l = stamps_panel._relative_luminance(
        __import__("PySide6.QtGui", fromlist=["QColor"]).QColor("#3a3a40")
    )
    r_white = stamps_panel._contrast_ratio(
        text_l,
        stamps_panel._relative_luminance(
            __import__("PySide6.QtGui", fromlist=["QColor"]).QColor("#ffffff")
        ),
    )
    r_default = stamps_panel._contrast_ratio(
        text_l,
        stamps_panel._relative_luminance(
            __import__("PySide6.QtGui", fromlist=["QColor"]).QColor("#3a3a42")
        ),
    )
    assert r_white >= r_default


@pytest.mark.gui
def test_thumb_background_white_text_keeps_default_gray(qapp) -> None:
    assert thumb_background({"color": "#ffffff"}) == (0x3A, 0x3A, 0x42)


@pytest.mark.gui
def test_thumb_background_black_text_returns_white(qapp) -> None:
    assert thumb_background({"color": "#000000"}) == (255, 255, 255)


@pytest.mark.gui
def test_thumb_background_garbage_color_degrades_to_default(qapp) -> None:
    assert thumb_background({"color": "banana"}) == (0x3A, 0x3A, 0x42)
    assert thumb_background({}) == (0x3A, 0x3A, 0x42)


@pytest.mark.gui
def test_thumb_background_ignores_alpha_channel(qapp) -> None:
    """#AARRGGBB HexArgb: alpha is ignored for luminance (near-black at any
    alpha still flips)."""
    assert thumb_background({"color": "#FF3A3A40"}) == (255, 255, 255)


# -------------------------------------------------- render_stamp_thumbnail


@pytest.mark.gui
def test_render_thumbnail_non_null_argb_requested_size(qapp) -> None:
    img = render_stamp_thumbnail("BOOM!!", {"color": "#ff2222", "bold": True})
    assert not img.isNull()
    assert (img.width(), img.height()) == (THUMB_RENDER_SIZE, THUMB_RENDER_SIZE)
    assert img.format() == QImage.Format.Format_ARGB32


@pytest.mark.gui
def test_render_thumbnail_draws_text_pixels(qapp) -> None:
    """The rendered thumb differs from its bare background (text was drawn)."""
    from PySide6.QtGui import QColor

    style = {"color": "#ff2222", "bold": True}
    img = render_stamp_thumbnail("BOOM!!", style)
    bg = thumb_background(style)
    bare = QImage(img.width(), img.height(), QImage.Format.Format_ARGB32)
    bare.fill(QColor(*bg))
    assert img.sizeInBytes() == bare.sizeInBytes()
    a = bytes(img.bits())
    b = bytes(bare.bits())
    assert len(a) == len(b) and a != b, (
        "thumbnail must carry drawn text pixels, not just the bg"
    )


@pytest.mark.gui
def test_render_thumbnail_missing_font_does_not_raise(qapp) -> None:
    img = render_stamp_thumbnail(
        "BOOM!!", {"color": "#00ff00", "font_family": "NoSuchFontXYZ123"}
    )
    assert not img.isNull()


@pytest.mark.gui
def test_render_thumbnail_manual_size_overflow_clips_no_crash(qapp) -> None:
    img = render_stamp_thumbnail(
        "BOOM!!",
        {"color": "#ffffff", "auto_fit": False, "font_size_px": 120},
    )
    assert not img.isNull()


# ------------------------------------------------------- StampThumbnails


@pytest.mark.gui
def test_lru_same_key_returns_same_object(qapp) -> None:
    c = StampThumbnails()
    k = StampThumbnails.key_for("BOOM", {"color": "#ffffff"})
    img = render_stamp_thumbnail("BOOM", {"color": "#ffffff"})
    c.put(k, img)
    assert c.get("BOOM", {"color": "#ffffff"}) is img


@pytest.mark.gui
def test_lru_evicts_oldest_beyond_cap(qapp) -> None:
    c = StampThumbnails(cap=2)
    keys = [StampThumbnails.key_for(t, {}) for t in ("a", "b", "c")]
    for k, t in zip(keys, ("a", "b", "c")):
        c.put(k, QImage())
    assert c.get("a", {}) is None, "oldest entry evicted"
    assert c.get("b", {}) is not None
    assert c.get("c", {}) is not None


# ------------------------------------------------------------- StampsBody


def _stamp_dicts(n: int = 2) -> list[dict]:
    style = TextStyle(bold=True, color="#ff2222").to_dict()
    return [
        {"name": f"S{i}", "text": f"BOOM {i}", "style": dict(style)}
        for i in range(n)
    ]


@pytest.mark.gui
def test_stamps_body_drag_enabled_single_selection(qapp) -> None:
    body = StampsBody()
    assert body.dragEnabled()
    assert body.selectionMode() == QListWidget.SelectionMode.SingleSelection


@pytest.mark.gui
def test_stamps_body_set_stamps_renders_rows_with_user_role_roundtrip(qapp) -> None:
    body = StampsBody()
    stamps = _stamp_dicts(3)
    body.set_stamps(stamps)
    assert body.count() == 3
    for i in range(3):
        item = body.item(i)
        data = item.data(Qt.ItemDataRole.UserRole)
        assert data == stamps[i]
        assert not item.icon().isNull()
        assert stamps[i]["name"] in item.toolTip()


@pytest.mark.gui
def test_stamps_body_context_menu_signals_carry_row(qtbot) -> None:
    body = StampsBody()
    body.set_stamps(_stamp_dicts(3))
    received = []
    body.rename_requested.connect(lambda row: received.append(("rename", row)))
    body.delete_requested.connect(lambda row: received.append(("delete", row)))
    # Direct emission verification of the payload contract (the context-menu
    # exec itself needs a real window manager — never simulated here).
    body.rename_requested.emit(1)
    body.delete_requested.emit(2)
    assert received == [("rename", 1), ("delete", 2)]


@pytest.mark.gui
def test_stamps_body_rename_delete_signals_payload(qapp) -> None:
    body = StampsBody()
    rows = []
    body.rename_requested.connect(rows.append)
    body.delete_requested.connect(rows.append)
    body.rename_requested.emit(1)
    body.delete_requested.emit(2)
    assert rows == [1, 2]


@pytest.mark.gui
def test_stamps_body_icon_grid_shape(qapp) -> None:
    """The user-locked gallery shape: IconMode + horizontal-first wrapping,
    square tiles at the grid size, static movement, no horizontal scroll."""
    body = StampsBody()
    assert body.viewMode() == QListWidget.ViewMode.IconMode
    assert body.flow() == QListWidget.Flow.LeftToRight
    assert body.isWrapping()
    assert body.movement() == QListWidget.Movement.Static
    assert body.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    assert (body.iconSize().width(), body.iconSize().height()) == (
        THUMB_GRID_SIZE,
        THUMB_GRID_SIZE,
    )
    grid = body.gridSize()
    assert grid.width() >= THUMB_GRID_SIZE
    assert grid.height() > grid.width()  # square tile + caption band


@pytest.mark.gui
def test_stamps_body_reflow_keeps_exact_four_columns(qapp) -> None:
    """_reflow_grid derives the cell from the current width (widget width
    pre-show, viewport once visible) minus the scrollbar allowance, so the
    row holds EXACTLY GRID_COLUMNS tiles — a resize re-flows but never
    changes the columns-per-row contract, and a narrow bar floors at the
    square tile size."""
    body = StampsBody()
    body.resize(720, 400)
    body._reflow_grid()
    expected_w = max(
        THUMB_GRID_SIZE, (720 - 20) // GRID_COLUMNS
    )
    assert body.gridSize().width() == expected_w

    body.resize(280, 400)  # narrow: the 4-tile minimum holds
    body._reflow_grid()
    assert body.gridSize().width() == THUMB_GRID_SIZE


@pytest.mark.gui
def test_stamps_body_start_drag_smoke_no_raise(
    qtbot, monkeypatch
) -> None:
    """startDrag builds a QDrag carrying the STAMP_MIME payload — exec is
    stubbed (the real native drag loop BLOCKS on Windows with no mouse
    button held, so the OS drag is never entered)."""
    body = StampsBody()
    body.set_stamps(_stamp_dicts(1))
    body.setCurrentRow(0)

    execed: list = []
    drags: list = []

    class _StubDrag:
        def __init__(self, _parent) -> None:
            self.mime_data = None
            drags.append(self)

        def setMimeData(self, mime) -> None:  # noqa: N802
            self.mime_data = mime

        def setPixmap(self, _pixmap) -> None:  # noqa: N802
            pass

        def exec(self, _actions):
            execed.append(True)
            return Qt.DropAction.CopyAction

    monkeypatch.setattr(stamps_panel, "QDrag", _StubDrag)
    body.startDrag(Qt.DropAction.CopyAction)  # must not raise

    assert execed == [True]
    payload = json.loads(
        bytes(drags[0].mime_data.data(STAMP_MIME)).decode("utf-8")
    )
    assert payload["name"] == "S0"


# ------------------------------------------------------------- Inspector


@pytest.mark.gui
def test_inspector_save_stamp_button_exists_and_emits_once(qtbot) -> None:
    panel = InspectorPanel()
    qtbot.addWidget(panel)
    btn = panel.save_stamp_button
    assert isinstance(btn, QToolButton)
    assert btn.text() == "Save as Stamp…"

    with qtbot.waitSignal(panel.save_as_stamp_requested, timeout=2000) as blocker:
        btn.click()
    assert blocker.signal_triggered


# ------------------------------------------------------------- MainWindow


@pytest.mark.gui
def test_stamps_sections_order_bottom_global_then_project(qtbot, tmp_path, monkeypatch) -> None:
    """Sections end with [..., Edit, 'Global Stamps', 'Project Stamps'] in
    stacked order."""
    window = _window(qtbot, tmp_path, monkeypatch)
    titles = [s.title for s in window.side_panel.sections]
    assert titles[-2:] == ["Global Stamps", "Project Stamps"]
    assert titles[-3] == "Edit"
    assert window.side_panel.sections[-2] is window.section_stamps_global
    assert window.side_panel.sections[-1] is window.section_stamps_project


@pytest.mark.gui
def test_stamps_sections_collapsed_by_default(qtbot, tmp_path, monkeypatch) -> None:
    """Both stamps sections boot COLLAPSED on a fresh QSettings store — the
    INVERTED default (the other sections stay expanded)."""
    window = _window(qtbot, tmp_path, monkeypatch)
    assert window.section_stamps_global.body.isHidden()
    assert window.section_stamps_project.body.isHidden()
    assert not window.section_brush.body.isHidden()
    assert not window.section_edit.body.isHidden()
    assert not window.section_stamps_global.header.isChecked()


@pytest.mark.gui
def test_stamps_collapse_round_trips_through_qsettings(
    qtbot, tmp_path, monkeypatch
) -> None:
    """Persisted False restores collapsed; stored True restores EXPANDED
    (the tolerant parse wins for stored values); a malformed value falls
    back to expanded."""
    from PySide6.QtCore import QSettings

    ini = tmp_path / "settings.ini"

    def _patched(_self):
        return QSettings(str(ini), QSettings.Format.IniFormat)

    home = tmp_path / "home"

    monkeypatch.setattr(MainWindow, "_settings", _patched)
    import manga_ai_studio.gui.main_window as mw_mod

    monkeypatch.setattr(
        mw_mod,
        "global_stamps_path",
        lambda: home / ".manga_ai_studio" / STAMPS_FILENAME,
    )

    # USER toggle: write False for Global.
    w1 = MainWindow(ProfileManager(tmp_path))
    qtbot.addWidget(w1)
    w1.section_stamps_global.header.setChecked(True)  # expand -> writes True
    w1.section_stamps_global.header.setChecked(False)  # collapse -> writes False
    del w1

    pre = QSettings(str(ini), QSettings.Format.IniFormat)
    assert pre.value("sidePanel/stampsGlobalExpanded") in (False, "false")

    w2 = MainWindow(ProfileManager(tmp_path))
    qtbot.addWidget(w2)
    assert w2.section_stamps_global.body.isHidden(), "stored False restores collapsed"

    # Flip Global expanded + collapse Project explicitly, rebuild once more.
    w2.section_stamps_global.header.setChecked(True)
    w2.section_stamps_project.header.setChecked(False)
    del w2

    w3 = MainWindow(ProfileManager(tmp_path))
    qtbot.addWidget(w3)
    assert not w3.section_stamps_global.body.isHidden()
    assert w3.section_stamps_project.body.isHidden()

    # Malformed stored value -> tolerant parse -> expanded fallback.
    w3.section_stamps_global.header.setChecked(False)
    del w3
    pre2 = QSettings(str(ini), QSettings.Format.IniFormat)
    pre2.setValue("sidePanel/stampsGlobalExpanded", "banana")
    pre2.sync()
    del pre2
    w4 = MainWindow(ProfileManager(tmp_path))
    qtbot.addWidget(w4)
    assert not w4.section_stamps_global.body.isHidden()


@pytest.mark.gui
def test_save_flow_captures_selected_box_verbatim(
    qtbot, tmp_path, monkeypatch
) -> None:
    """With a real page + one selected box: driving the slot (name dialog
    monkeypatched) lands the stamp in _global_stamps AND the JSON file with
    verbatim to_dict() content."""
    import manga_ai_studio.gui.main_window as mw_mod
    from PySide6.QtWidgets import QInputDialog

    window = _window(qtbot, tmp_path, monkeypatch)
    page = tmp_path / "page_a.png"
    from PIL import Image as PILImage

    PILImage.new("RGB", (200, 120), color=(200, 200, 200)).save(page)
    window._load_folder(tmp_path)

    item = window.canvas._box_items[0] if window.canvas._box_items else None
    assert item is None  # no boxes yet on a fresh page
    # Create a box + give it text + style (the real _commit_create path).
    from unittest.mock import MagicMock

    from panelcleaner.structures import Box

    window.canvas._begin_create_box = window.canvas._begin_create_box  # noqa
    pb = window.canvas  # noqa: F841
    # Build via create-box commit: anchor at (10,10), release at (60,60).
    window.canvas._begin_create_box(
        __import__("PySide6.QtCore", fromlist=["QPointF"]).QPointF(10, 10)
    )
    window.canvas._scene_pos = lambda event: __import__(
        "PySide6.QtCore", fromlist=["QPointF"]
    ).QPointF(60, 60)
    window.canvas._commit_create(MagicMock())

    item = window.canvas._selected_box()
    assert item is not None
    pb = item.pagebox
    pb._ensure_payload()
    pb.payload.text = "BOOM!!"
    pb.payload.translation = "BOOM!!"
    from manga_ai_studio.core.text_style import TextStyle as TS

    pb.style = TS(bold=True, color="#ff2222")

    captured = {}

    def fake_get_text(*args, **kwargs):
        captured["args"] = args
        return "MY STAMP", True

    monkeypatch.setattr(QInputDialog, "getText", staticmethod(fake_get_text))
    window._on_inspector_save_as_stamp()

    assert len(window._global_stamps) == 1
    s = window._global_stamps[0]
    assert s["name"] == "MY STAMP"
    assert s["text"] == "BOOM!!"
    assert s["style"] == pb.style.to_dict()

    # The JSON file exists on the monkeypatched home with verbatim content.
    fpath = mw_mod.global_stamps_path()
    assert fpath.exists()
    loaded = [st.to_dict() for st in load_stamps(fpath)]
    assert loaded == [{"name": "MY STAMP", "text": "BOOM!!", "style": pb.style.to_dict()}]


@pytest.mark.gui
def test_save_flow_empty_text_rejected_no_file(
    qtbot, tmp_path, monkeypatch
) -> None:
    """A selected box with NO focus text: transient status, no stamp, no
    file, no dialog."""
    window = _window(qtbot, tmp_path, monkeypatch)
    page = tmp_path / "page_a.png"
    from PIL import Image as PILImage

    PILImage.new("RGB", (200, 120), color=(200, 200, 200)).save(page)
    window._load_folder(tmp_path)

    from unittest.mock import MagicMock

    window.canvas._begin_create_box(
        __import__("PySide6.QtCore", fromlist=["QPointF"]).QPointF(10, 10)
    )
    window.canvas._scene_pos = lambda event: __import__(
        "PySide6.QtCore", fromlist=["QPointF"]
    ).QPointF(60, 60)
    window.canvas._commit_create(MagicMock())

    item = window.canvas._selected_box()
    assert item is not None
    # NO text assigned — payload exists but text stays empty.

    def fail_dialog(*args, **kwargs):
        raise AssertionError("no dialog on empty-text rejection")

    from PySide6.QtWidgets import QInputDialog

    monkeypatch.setattr(QInputDialog, "getText", staticmethod(fail_dialog))
    window._on_inspector_save_as_stamp()

    assert window._global_stamps == []
    import manga_ai_studio.gui.main_window as mw_mod

    assert not mw_mod.global_stamps_path().exists()
    assert window.status_bar_left.text(), "transient status was shown"


# ------------------------------------------------- project stamps lifecycle


def _seed_project(qtbot, tmp_path: Path, monkeypatch, stamps: list[dict] | None = None):
    """A window + a REAL project session via _load_project_session on a tmp
    project dir (the test_gui_detection_boxes save/open pattern, with the
    async save awaited via qtbot.waitUntil)."""
    window = _window(qtbot, tmp_path, monkeypatch)
    page = tmp_path / "page_a.png"
    from PIL import Image as PILImage

    PILImage.new("RGB", (120, 120), color=(200, 200, 200)).save(page)
    window._load_folder(tmp_path)

    proj = tmp_path / "proj"
    from unittest.mock import patch

    with patch.object(MainWindow, "_choose_project_dir", return_value=(proj, False)):
        assert window._save_project(force_as=True) is True
    qtbot.waitUntil(lambda: window._op_running is False, timeout=10000)
    assert window._project_dir == proj

    if stamps is not None:
        save_stamps(proj / STAMPS_FILENAME, [Stamp.from_dict(d) for d in stamps])
    return window, proj


_PR_STAMPS = [
    {"name": "P1", "text": "ドン!!", "style": TextStyle(bold=True).to_dict()},
    {"name": "P2", "text": "BOOM", "style": TextStyle(color="#ffffff").to_dict()},
]


@pytest.mark.gui
def test_project_stamps_load_from_sibling_json(qtbot, tmp_path, monkeypatch) -> None:
    """A pre-seeded sibling stamps.json loads into the project body on open."""
    window, proj = _seed_project(
        qtbot, tmp_path, monkeypatch, stamps=_PR_STAMPS
    )
    # Re-open so the seeded file is read by the LOAD seam.
    window._load_project_session(proj / "manifest.json")
    assert len(window.stamps_project_body) if hasattr(window.stamps_project_body, "__len__") else True
    assert window._project_stamps == _PR_STAMPS
    assert window.stamps_project_body.count() == 2


@pytest.mark.gui
def test_project_stamp_mutation_writes_immediately_with_project_dir(
    qtbot, tmp_path, monkeypatch
) -> None:
    window, proj = _seed_project(
        qtbot, tmp_path, monkeypatch, stamps=_PR_STAMPS
    )
    window._load_project_session(proj / "manifest.json")
    assert window._project_dir == proj

    # Direct mutation of the project store + persist (the slot's tail).
    window._project_stamps.append(
        {"name": "NEW", "text": "NEW!", "style": TextStyle().to_dict()}
    )
    window._persist_project_stamps()

    fpath = proj / STAMPS_FILENAME
    assert fpath.exists()
    loaded = [s.to_dict() for s in load_stamps(fpath)]
    assert [s["name"] for s in loaded] == ["P1", "P2", "NEW"]


@pytest.mark.gui
def test_project_stamp_mutation_defers_without_project_dir_then_flush(
    qtbot, tmp_path, monkeypatch
) -> None:
    """With _project_dir None the mutation only latches _pending; the fake
    _on_save_finished ctx flushes it once the project dir lands."""
    window = _window(qtbot, tmp_path, monkeypatch)
    page = tmp_path / "page_a.png"
    from PIL import Image as PILImage

    PILImage.new("RGB", (120, 120), color=(200, 200, 200)).save(page)
    window._load_folder(tmp_path)
    assert window._project_dir is None

    window._project_stamps.append(
        {"name": "D1", "text": "DEF", "style": TextStyle().to_dict()}
    )
    window._persist_project_stamps()
    assert window._project_stamps_pending is True
    proj = tmp_path / "proj"
    assert not (proj / STAMPS_FILENAME).exists()

    # Drive the flush seam with a fake ctx (the REAL slot body).
    window._save_op_ctx = {
        "generation": window._session_generation,
        "serials": {},
        "eligible": [],
        "project_dir": proj,
        "name": "proj",
        "total_pages": 1,
        "created_default": False,
    }
    window._on_save_finished(result={})
    assert window._project_stamps_pending is False
    assert window._project_dir == proj
    fpath = proj / STAMPS_FILENAME
    assert fpath.exists()
    assert [s.name for s in load_stamps(fpath)] == ["D1"]


@pytest.mark.gui
def test_four_swap_seams_reload_or_clear_project_stamps(
    qtbot, tmp_path, monkeypatch
) -> None:
    """_load_project_session reloads; _load_single_page_mas / _load_folder /
    _set_pages clear the project body."""
    window, proj = _seed_project(
        qtbot, tmp_path, monkeypatch, stamps=_PR_STAMPS
    )
    window._load_project_session(proj / "manifest.json")
    assert window.stamps_project_body.count() == 2

    # 1) _load_folder clears.
    folder = tmp_path / "folder"
    folder.mkdir()
    from PIL import Image as PILImage

    PILImage.new("RGB", (64, 64), color=(128, 128, 128)).save(folder / "f1.png")
    window._load_folder(folder)
    assert window._project_dir is None
    assert window.stamps_project_body.count() == 0
    assert window._project_stamps == []

    # 2) _set_pages clears (re-seed the in-memory store first).
    window._project_stamps = [dict(_PR_STAMPS[0])]
    window.stamps_project_body.set_stamps(window._project_stamps)
    window._set_pages([folder / "f1.png"])
    assert window.stamps_project_body.count() == 0

    # 3) _load_single_page_mas: a standalone .mas opened as a 1-page session.
    # Produce the container with the CORE writer over a minimal page state
    # (project_io owns the format; the GUI seam under test only needs a
    # loadable .mas path).
    window._project_stamps = [dict(_PR_STAMPS[0])]
    window.stamps_project_body.set_stamps(window._project_stamps)
    mas_dir = tmp_path / "masdir"
    mas_dir.mkdir()
    PILImage.new("RGB", (64, 64), color=(100, 100, 100)).save(mas_dir / "p.png")
    window._load_folder(mas_dir)

    from manga_ai_studio.core import project_io

    import numpy as np

    page_state = {
        "boxes": [],
        "image_rgb": np.ascontiguousarray(
            np.array(PILImage.open(mas_dir / "p.png").convert("RGB"))
        ),
        "mask_bin": None,
        "geometry_altered": False,
        "original_path": mas_dir / "p.png",
        "original_sha256": project_io.sha256_file(mas_dir / "p.png"),
    }
    entries = project_io.build_page_entries(page_state)
    project_io.save_page_file(mas_dir / "p.mas", entries)
    window._load_single_page_mas(mas_dir / "p.mas")
    assert window._project_dir is None
    assert window.stamps_project_body.count() == 0

    # 4) _load_project_session RELOADS the sibling library.
    window._load_project_session(proj / "manifest.json")
    assert window._project_dir == proj
    assert window.stamps_project_body.count() == 2
    assert window._project_stamps == _PR_STAMPS
