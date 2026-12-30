"""Headless GUI & integration tests for the Color Brush tool (quick-261229-veh).

Covers:
- BrushBody color swatch, QColorDialog (DontUseNativeDialog), signal-silent setter,
  and WR-01 no-op guard.
- EditorCanvas direct-pixel solid RGB painting (dot + dragged stroke), mask
  isolation, fresh-page baseline capture, D-14 preservation on already-inpainted
  pages, Show Original (P) suppression, Restore (O) interop, Alt-gated box
  passthrough, detached pre_patch payload, and luminance-adaptive cursor visuals.
- MainWindow action/strip gating, K shortcut, write-back to current_image,
  dirty flag, Show Original enablement, Ctrl+Z/Ctrl+Shift+Z undo/redo,
  QSettings ("colorBrushColor") persistence, .mas project round-trip, and
  bake_typeset_page export parity.
"""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image as PILImage

pytest.importorskip("PySide6")

from PySide6.QtCore import QEvent, QPointF, QSettings, Qt  # noqa: E402
from PySide6.QtGui import (  # noqa: E402
    QColor,
    QImage,
    QKeySequence,
    QMouseEvent,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import QApplication, QColorDialog  # noqa: E402

from manga_ai_studio.config.profile_manager import ProfileManager  # noqa: E402
from manga_ai_studio.core import project_io  # noqa: E402
from manga_ai_studio.core.box_model import USER, PageBox  # noqa: E402
from manga_ai_studio.core.mask_editor import (  # noqa: E402
    DEFAULT_BRUSH_COLOR,
    ToolMode,
)
from manga_ai_studio.gui.canvas import EditorCanvas  # noqa: E402
from manga_ai_studio.gui.main_window import MainWindow  # noqa: E402
from manga_ai_studio.gui.text_renderer import bake_typeset_page  # noqa: E402
from manga_ai_studio.gui.tools_panel import BrushBody  # noqa: E402
from panelcleaner.structures import Box  # noqa: E402


# ---------------------------------------------------------------- helpers


def _solid_pixmap(size: int, color: QColor) -> QPixmap:
    img = QImage(size, size, QImage.Format.Format_RGB32)
    img.fill(color)
    return QPixmap.fromImage(img)


def _press(canvas: EditorCanvas, sx: float, sy: float) -> QMouseEvent:
    vp = canvas.mapFromScene(QPointF(sx, sy))
    return QMouseEvent(
        QEvent.Type.MouseButtonPress,
        QPointF(vp),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )


def _move(canvas: EditorCanvas, sx: float, sy: float) -> QMouseEvent:
    vp = canvas.mapFromScene(QPointF(sx, sy))
    return QMouseEvent(
        QEvent.Type.MouseMove,
        QPointF(vp),
        Qt.MouseButton.NoButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )


def _release(canvas: EditorCanvas, sx: float, sy: float) -> QMouseEvent:
    vp = canvas.mapFromScene(QPointF(sx, sy))
    return QMouseEvent(
        QEvent.Type.MouseButtonRelease,
        QPointF(vp),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )


def _canvas_with_solid(
    qtbot, size: int = 100, color: tuple[int, int, int] = (40, 80, 120)
) -> EditorCanvas:
    canvas = EditorCanvas()
    qtbot.addWidget(canvas)
    canvas.resize(300, 300)
    canvas.show()
    canvas.set_image(_solid_pixmap(size, QColor(*color)))
    canvas.zoom_reset()
    QApplication.processEvents()
    return canvas


def _stroke(
    canvas: EditorCanvas, x0: float, y0: float, x1: float, y1: float
) -> None:
    canvas.mousePressEvent(_press(canvas, x0, y0))
    canvas.mouseMoveEvent(_move(canvas, x1, y1))
    canvas.mouseReleaseEvent(_release(canvas, x1, y1))
    QApplication.processEvents()


def _isolated_window(qtbot, monkeypatch, tmp_path) -> MainWindow:
    ini_path = tmp_path / "settings.ini"
    monkeypatch.setattr(
        MainWindow,
        "_settings",
        lambda self: QSettings(str(ini_path), QSettings.Format.IniFormat),
    )
    pm = ProfileManager(tmp_path / "config")
    window = MainWindow(pm)
    qtbot.addWidget(window)
    return window


def _load_single_page(
    window: MainWindow,
    tmp_path,
    size: tuple[int, int] = (100, 100),
    color: tuple[int, int, int] = (40, 80, 120),
) -> None:
    folder = tmp_path / "chapter"
    folder.mkdir(parents=True, exist_ok=True)
    PILImage.new("RGB", size, color=color).save(folder / "page_01.png")
    window._load_folder(folder)
    window.canvas.zoom_reset()
    QApplication.processEvents()


# ---------------------------------------------------------------- BrushBody


@pytest.mark.gui
def test_brush_body_default_color_and_silent_setter(qtbot) -> None:
    """BrushBody defaults to #ffffff; set_brush_color updates UI silently."""
    body = BrushBody()
    qtbot.addWidget(body)

    assert body.brush_color() == DEFAULT_BRUSH_COLOR == "#ffffff"
    assert body.color_swatch.color == "#ffffff"
    assert body.color_hex_label.text() == "#ffffff"

    emitted: list[str] = []
    body.brush_color_changed.connect(emitted.append)

    body.set_brush_color("#12AB34")
    assert body.brush_color() == "#12ab34"
    assert body.color_swatch.color == "#12ab34"
    assert body.color_hex_label.text() == "#12ab34"
    assert emitted == []


@pytest.mark.gui
def test_brush_body_color_dialog_emits_and_guards_noop(
    qtbot, monkeypatch
) -> None:
    """Picking a new color emits once; cancel or same color emits nothing."""
    body = BrushBody()
    qtbot.addWidget(body)

    emitted: list[str] = []
    body.brush_color_changed.connect(emitted.append)

    # Valid new color -> updates swatch/label and emits once.
    monkeypatch.setattr(
        QColorDialog, "getColor", lambda *a, **kw: QColor("#ff3366")
    )
    body.color_swatch.click()
    assert body.brush_color() == "#ff3366"
    assert body.color_swatch.color == "#ff3366"
    assert body.color_hex_label.text() == "#ff3366"
    assert emitted == ["#ff3366"]

    # Same color -> WR-01 no-op guard emits nothing.
    body.color_swatch.click()
    assert emitted == ["#ff3366"]

    # Cancel (invalid QColor) -> emits nothing and keeps previous color.
    monkeypatch.setattr(QColorDialog, "getColor", lambda *a, **kw: QColor())
    body.color_swatch.click()
    assert body.brush_color() == "#ff3366"
    assert emitted == ["#ff3366"]


# ---------------------------------------------------------------- EditorCanvas


@pytest.mark.gui
def test_color_brush_dot_and_stroke_paint_rgb_without_touching_masks(
    qtbot,
) -> None:
    """Color Brush paints solid RGB onto working image, never touches masks."""
    canvas = _canvas_with_solid(qtbot, 100, (40, 80, 120))
    canvas.set_tool(ToolMode.COLOR_BRUSH)
    canvas.set_brush_size(10)
    canvas.set_brush_color("#ff2244")

    mask_signals: list = []
    canvas.mask_modified.connect(mask_signals.append)
    commits: list = []
    canvas.color_brush_committed.connect(commits.append)

    # Single-click dot at (20, 20).
    canvas.mousePressEvent(_press(canvas, 20, 20))
    canvas.mouseReleaseEvent(_release(canvas, 20, 20))
    QApplication.processEvents()

    arr = canvas.get_image_numpy()
    assert tuple(arr[20, 20]) == (255, 34, 68)
    assert tuple(arr[5, 5]) == (40, 80, 120)
    assert len(commits) == 1

    # Dragged horizontal stroke from (30, 50) to (70, 50).
    _stroke(canvas, 30, 50, 70, 50)
    arr = canvas.get_image_numpy()
    assert np.all(arr[50, 30:71] == np.array([255, 34, 68], dtype=np.uint8))
    assert tuple(arr[80, 50]) == (40, 80, 120)
    assert len(commits) == 2

    # Mask planes untouched and zero mask_modified emissions.
    assert mask_signals == []
    assert canvas.has_mask_content() is False


@pytest.mark.gui
def test_color_brush_fresh_page_captures_original_for_show_original_and_restore(
    qtbot,
) -> None:
    """Painting on a fresh page captures true pre-stroke pixels as original."""
    canvas = _canvas_with_solid(qtbot, 100, (30, 60, 90))
    assert canvas._original_image_numpy is None

    canvas.set_tool(ToolMode.COLOR_BRUSH)
    canvas.set_brush_size(12)
    canvas.set_brush_color("#ffffff")
    _stroke(canvas, 30, 50, 60, 50)

    # True pre-stroke pixels were captured (NOT the painted white pixels).
    assert canvas._original_image_numpy is not None
    assert np.all(
        canvas._original_image_numpy == np.array([30, 60, 90], dtype=np.uint8)
    )

    # Simulate MainWindow write-back so _inpainted_qimage is populated.
    composite = canvas.get_image_numpy()
    canvas.set_image_from_numpy(composite)

    # Show Original (P) toggles between pre-paint and painted views.
    canvas.show_original(True)
    assert tuple(canvas.get_image_numpy()[50, 45]) == (30, 60, 90)
    canvas.show_original(False)
    assert tuple(canvas.get_image_numpy()[50, 45]) == (255, 255, 255)

    # Restore (O) paints the original pixels back over the Color Brush stroke.
    canvas.set_tool(ToolMode.RESTORE)
    canvas.set_brush_size(12)
    _stroke(canvas, 40, 50, 50, 50)
    assert tuple(canvas.get_image_numpy()[50, 45]) == (30, 60, 90)


@pytest.mark.gui
def test_color_brush_preserves_existing_original_on_inpainted_page(
    qtbot,
) -> None:
    """D-14: painting on an already-inpainted page leaves _original_image_numpy untouched."""
    canvas = _canvas_with_solid(qtbot, 100, (10, 20, 30))
    # Simulate an earlier inpaint: original=(10,20,30), working=(100,100,100).
    inpainted = np.full((100, 100, 3), 100, dtype=np.uint8)
    canvas.set_image_from_numpy(inpainted)
    assert canvas._original_image_numpy is not None
    assert np.all(
        canvas._original_image_numpy == np.array([10, 20, 30], dtype=np.uint8)
    )

    canvas.set_tool(ToolMode.COLOR_BRUSH)
    canvas.set_brush_size(10)
    canvas.set_brush_color("#00ff00")
    _stroke(canvas, 40, 40, 60, 40)

    assert tuple(canvas.get_image_numpy()[40, 50]) == (0, 255, 0)
    assert np.all(
        canvas._original_image_numpy == np.array([10, 20, 30], dtype=np.uint8)
    )


@pytest.mark.gui
def test_color_brush_suppressed_during_show_original(qtbot) -> None:
    """Pressing with Color Brush while Show Original preview is active is a no-op."""
    canvas = _canvas_with_solid(qtbot, 100, (50, 50, 50))
    canvas.set_image_from_numpy(np.full((100, 100, 3), 120, dtype=np.uint8))
    canvas.show_original(True)
    assert canvas._showing_original is True

    commits: list = []
    canvas.color_brush_committed.connect(commits.append)

    canvas.set_tool(ToolMode.COLOR_BRUSH)
    canvas.set_brush_size(16)
    canvas.set_brush_color("#ff0000")
    _stroke(canvas, 30, 30, 70, 30)

    assert commits == []
    # Still showing original (50, 50, 50), and working side still (120, 120, 120).
    assert tuple(canvas.get_image_numpy()[30, 50]) == (50, 50, 50)
    canvas.show_original(False)
    assert tuple(canvas.get_image_numpy()[30, 50]) == (120, 120, 120)


@pytest.mark.gui
def test_color_brush_paints_under_text_box_without_alt(qtbot) -> None:
    """Color Brush is in PAINT_TOOLS: pressing on a text box without Alt paints."""
    canvas = _canvas_with_solid(qtbot, 100, (40, 40, 40))
    pb = PageBox(box=Box(20, 20, 80, 80), origin=USER)
    canvas.set_boxes([pb], [])

    canvas.set_tool(ToolMode.COLOR_BRUSH)
    canvas.set_brush_size(10)
    canvas.set_brush_color("#00ccff")
    _stroke(canvas, 40, 50, 60, 50)

    assert tuple(canvas.get_image_numpy()[50, 50]) == (0, 204, 255)


@pytest.mark.gui
def test_color_brush_payload_clamped_and_detached(qtbot) -> None:
    """color_brush_committed payload has clamped ints and a detached pre_patch."""
    canvas = _canvas_with_solid(qtbot, 60, (11, 22, 33))
    commits: list[dict] = []
    canvas.color_brush_committed.connect(commits.append)

    canvas.set_tool(ToolMode.COLOR_BRUSH)
    canvas.set_brush_size(20)
    canvas.set_brush_color("#eeaa00")
    # Stroke near top-left edge so bbox clamping is exercised.
    _stroke(canvas, 2, 2, 10, 10)

    assert len(commits) == 1
    payload = commits[0]
    x, y, w, h = payload["x"], payload["y"], payload["w"], payload["h"]
    patch = payload["pre_patch"]
    assert 0 <= x < 60 and 0 <= y < 60
    assert w >= 1 and h >= 1 and x + w <= 60 and y + h <= 60
    assert patch.shape == (h, w, 3)
    assert patch.flags["OWNDATA"] is True
    assert np.all(patch == np.array([11, 22, 33], dtype=np.uint8))

    # Mutating pre_patch must not alias the live canvas buffer.
    patch[:] = 0
    assert tuple(canvas.get_image_numpy()[5, 5]) == (238, 170, 0)


@pytest.mark.gui
def test_color_brush_cursor_visuals_adapt_to_luminance(qtbot) -> None:
    """Cursor is visible under COLOR_BRUSH with dark pen for white, color pen for dark."""
    canvas = _canvas_with_solid(qtbot, 80, (255, 255, 255))
    canvas.set_tool(ToolMode.COLOR_BRUSH)
    assert canvas.cursor_item.isVisible() is True

    # White (#ffffff) -> dark neutral outline for visibility over white bubbles.
    canvas.set_brush_color("#ffffff")
    pen_white = canvas.cursor_item.pen().color()
    assert (pen_white.red(), pen_white.green(), pen_white.blue()) == (45, 45, 51)
    brush_white = canvas.cursor_item.brush().color()
    assert (brush_white.red(), brush_white.green(), brush_white.blue()) == (
        255,
        255,
        255,
    )

    # Dark color (#112233) -> colored outline matching the brush color.
    canvas.set_brush_color("#112233")
    pen_dark = canvas.cursor_item.pen().color()
    assert (pen_dark.red(), pen_dark.green(), pen_dark.blue()) == (17, 34, 51)
    brush_dark = canvas.cursor_item.brush().color()
    assert (brush_dark.red(), brush_dark.green(), brush_dark.blue()) == (
        17,
        34,
        51,
    )


# ---------------------------------------------------------------- MainWindow


@pytest.mark.gui
def test_main_window_color_brush_gating_and_shortcut_sync(
    qtbot, monkeypatch, tmp_path
) -> None:
    """Color Brush action + strip are page-open gated; K shortcut syncs all UI."""
    window = _isolated_window(qtbot, monkeypatch, tmp_path)

    # Disabled with no page open.
    assert window.action_tool_color_brush.isEnabled() is False
    assert window.tools_strip.action_color_brush.isEnabled() is False

    # Enabled once a page is loaded.
    _load_single_page(window, tmp_path)
    assert window.action_tool_color_brush.isEnabled() is True
    assert window.tools_strip.action_color_brush.isEnabled() is True

    # K shortcut exists on MainWindow and activates ToolMode.COLOR_BRUSH.
    k_shortcuts = [
        sc
        for sc in window.findChildren(QShortcut)
        if sc.key() == QKeySequence("K")
    ]
    assert len(k_shortcuts) == 1
    k_shortcuts[0].activated.emit()
    QApplication.processEvents()

    assert window.canvas.current_tool == ToolMode.COLOR_BRUSH
    assert window.tools_strip.active_tool() == ToolMode.COLOR_BRUSH
    assert window.action_tool_color_brush.isChecked() is True


@pytest.mark.gui
def test_main_window_color_brush_commit_undo_redo_and_show_original(
    qtbot, monkeypatch, tmp_path
) -> None:
    """Committed stroke syncs current_image, marks dirty, enables Show Original, and supports undo/redo."""
    window = _isolated_window(qtbot, monkeypatch, tmp_path)
    window.show()
    _load_single_page(window, tmp_path, size=(100, 100), color=(40, 80, 120))

    assert window.action_show_original.isEnabled() is False
    assert window._session_dirty() is False

    window.set_active_tool(ToolMode.COLOR_BRUSH)
    window.canvas.set_brush_size(14)
    window.brush_body._apply_brush_color("#ff00aa")
    _stroke(window.canvas, 30, 50, 70, 50)

    # Working image + ImageFile.current_image updated.
    assert tuple(window.canvas.get_image_numpy()[50, 50]) == (255, 0, 170)
    cur = window.image_files[0].current_image
    assert cur is not None
    assert tuple(cur[50, 50]) == (255, 0, 170)
    assert window._session_dirty() is True
    assert window.action_show_original.isEnabled() is True

    # Ctrl+Z (on_undo) reverts the stroke.
    window.on_undo()
    QApplication.processEvents()
    assert tuple(window.canvas.get_image_numpy()[50, 50]) == (40, 80, 120)

    # Ctrl+Shift+Z (on_redo) reapplies the stroke.
    window.on_redo()
    QApplication.processEvents()
    assert tuple(window.canvas.get_image_numpy()[50, 50]) == (255, 0, 170)


@pytest.mark.gui
def test_main_window_color_brush_qsettings_persistence(
    qtbot, monkeypatch, tmp_path
) -> None:
    """Selected brush color persists in QSettings and seeds new MainWindow instances."""
    win1 = _isolated_window(qtbot, monkeypatch, tmp_path)
    win1.brush_body._apply_brush_color("#336699")
    QApplication.processEvents()
    assert win1._settings().value("colorBrushColor") == "#336699"

    # A fresh MainWindow reading the same INI settings store starts with #336699.
    win2 = _isolated_window(qtbot, monkeypatch, tmp_path)
    assert win2.brush_body.brush_color() == "#336699"
    assert win2.canvas.brush_color.name().lower() == "#336699"


@pytest.mark.gui
def test_color_brush_persists_in_mas_project_and_exports_in_typeset(
    qtbot, monkeypatch, tmp_path
) -> None:
    """Color Brush strokes survive .mas project save/load and appear in bake_typeset_page."""
    window = _isolated_window(qtbot, monkeypatch, tmp_path)
    window.show()
    _load_single_page(window, tmp_path, size=(100, 100), color=(20, 40, 60))

    window.set_active_tool(ToolMode.COLOR_BRUSH)
    window.canvas.set_brush_size(24)
    window.brush_body._apply_brush_color("#00ee44")
    _stroke(window.canvas, 30, 50, 70, 50)

    # Save project to .mas and reload page pixels via project_io.
    proj_dir = tmp_path / "proj"
    img_file = window.image_files[0]
    entries = project_io.build_page_entries(
        {
            "boxes": list(img_file.boxes or []),
            "image_rgb": img_file.current_image,
            "mask_bin": None,
            "geometry_altered": False,
            "original_path": img_file.path,
            "original_sha256": None,
        },
        base_dir=proj_dir,
    )
    manifest_path = project_io.save_project(
        proj_dir, "color-brush-test", [(img_file.path.stem, entries)]
    )
    loaded = project_io.load_project(manifest_path)
    raw_entries = project_io.load_page_file(
        proj_dir / loaded["pages"][0]["file"]
    )
    from io import BytesIO

    page_data = project_io.parse_page_entries(raw_entries)
    reloaded_img = np.asarray(
        PILImage.open(BytesIO(page_data["image_png"])).convert("RGB")
    )
    assert reloaded_img is not None
    assert tuple(reloaded_img[50, 50]) == (0, 238, 68)
    assert tuple(reloaded_img[5, 5]) == (20, 40, 60)

    from types import SimpleNamespace

    # Export Typeset (bake_typeset_page) includes the Color Brush pixels underneath text.
    box = PageBox(
        box=Box(5, 5, 35, 35),
        origin=USER,
        payload=SimpleNamespace(text="Hi", translation="Hi"),
    )
    baked = bake_typeset_page(reloaded_img, [box])
    assert tuple(baked[50, 50]) == (0, 238, 68)
