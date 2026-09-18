"""StampsPanel — the SFX/text stamp gallery bodies (quick-260917-x3j Task 2).

Two :class:`StampsBody` icon-grid widgets ride the side panel's bottom
:class:`~manga_ai_studio.gui.side_panel.CollapsibleSection` pair (Global
Stamps / Project Stamps, wired by MainWindow). Each grid tile renders the
stamp WYSIWYG through the REAL shared text renderer — ``layout()`` +
``paint()`` (D-01, canvas ≡ bake ≡ thumbnail) — over a contrast-aware
background; the grid wraps horizontal-first at exactly four columns per
row (user-locked 2026-09-18) with big square tiles so even a lone "♥"
stays visible in the bar.

Hard contracts:

- **NO QPainterPath glyph shortcuts** (``QPainterPath.addText`` /
  ``strokePath`` access-violate on this exact Python 3.14.2 / PySide6
  6.10.1 stack — text_renderer.py:24-32). Thumbnails go through the same
  ``layout()`` + ``paint()`` everything else uses.
- ``paint()`` NEVER clips (UI-SPEC A6), so the thumbnail installs its own
  ``setClipRect`` at the image boundary — auto-fit stamps shrink into the
  thumb, manual-size stamps overflow and clip. No special scaling.
- The drag payload rides ``STAMP_MIME``; :class:`StampsBody` is a pure
  DRAG SOURCE (MainWindow owns persistence and name edits — single
  persistence owner). This module imports NOTHING from canvas /
  main_window, so both may import it without a cycle.
"""

from __future__ import annotations

import hashlib
import json
from collections import OrderedDict

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QDrag,
    QImage,
    QPainter,
    QPixmap,
)
from PySide6.QtWidgets import QListWidget, QListWidgetItem, QMenu

from manga_ai_studio.core.text_style import TextStyle
from manga_ai_studio.gui.text_renderer import layout, paint

#: The drag/drop MIME type for a stamp payload (a JSON-encoded stamp dict:
#: ``{"name", "text", "style"}``). The canvas drop target (Task 3) imports
#: this constant — the only coupling between the two modules.
STAMP_MIME = "application/x-mas-stamp"

#: The thumbnail default background: the panel's section gray (side_panel.py
#: QSS divider/border token). Flips to white/black when the stamp's text
#: color would be near-invisible against it.
_THUMB_DEFAULT_BG = (0x3A, 0x3A, 0x42)

#: WCAG contrast threshold below which the background flips to white/black.
_CONTRAST_FLIP_THRESHOLD = 2.0

#: Thumbnail LRU cap (the text_renderer _tile_cache bounded-cache pattern).
_THUMB_CACHE_MAX = 32

#: Gallery grid geometry (user-locked 2026-09-18): the icons display at this
#: square cell size — big enough to eyeball a lone "♥" or "Haa" in the bar —
#: wrapping horizontal-first with EXACTLY four columns per row.
THUMB_GRID_SIZE = 96
#: Every thumbnail is RENDERED at this canonical square size (WYSIWYG, the
#: shared renderer); the grid displays it scaled to :data:`THUMB_GRID_SIZE`,
#: and the oversize render keeps the icon crisp on HiDPI / larger cells.
THUMB_RENDER_SIZE = 128
#: Columns per row in the gallery grid (horizontal-first wrapping).
GRID_COLUMNS = 4
#: Pixels reserved for the AsNeeded vertical scrollbar in the cell math, so
#: four columns still fit exactly once the bar appears.
_SCROLLBAR_ALLOWANCE = 20


# ---------------------------------------------------------------------------
# WCAG contrast helpers
# ---------------------------------------------------------------------------


def _srgb_channel_to_linear(c: float) -> float:
    """One normalized sRGB channel -> linear light (the WCAG formula)."""
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _relative_luminance(color: QColor) -> float:
    """WCAG relative luminance of ``color`` (alpha IGNORED).

    Alpha is deliberately not part of the computation: the renderer
    modulates pattern tiles BY Color A, and a near-invisible stamp
    thumbnail is acceptable (no special case) — the background choice must
    simply not fight the dominant glyph color.
    """
    return (
        0.2126 * _srgb_channel_to_linear(color.redF())
        + 0.7152 * _srgb_channel_to_linear(color.greenF())
        + 0.0722 * _srgb_channel_to_linear(color.blueF())
    )


def _contrast_ratio(l1: float, l2: float) -> float:
    """The WCAG contrast ratio for two luminances — (L lighter + 0.05) / (L darker + 0.05)."""
    lighter = max(l1, l2)
    darker = min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


def thumb_background(style_dict: dict) -> tuple[int, int, int]:
    """The thumbnail background RGB for a stamp's style dict.

    Effective text color = Color A (``style_dict["color"]`` — a Qt HexArgb
    ``#AARRGGBB`` or legacy ``#RRGGBB`` string; alpha ignored per
    :func:`_relative_luminance`). Default ``#3a3a42`` (the panel gray).
    When the WCAG contrast ratio of text-vs-bg is below 2.0 the background
    flips to whichever of ``#ffffff`` / ``#000000`` contrasts MORE against
    the text (garbage color strings degrade to the default background —
    never an exception).
    """
    color_raw = style_dict.get("color") if isinstance(style_dict, dict) else None
    text_color = QColor(color_raw) if isinstance(color_raw, str) else QColor()
    if not text_color.isValid():
        return _THUMB_DEFAULT_BG

    text_l = _relative_luminance(text_color)
    bg_default = QColor(*_THUMB_DEFAULT_BG)
    if _contrast_ratio(text_l, _relative_luminance(bg_default)) >= _CONTRAST_FLIP_THRESHOLD:
        return _THUMB_DEFAULT_BG

    white = QColor(0xFF, 0xFF, 0xFF)
    black = QColor(0x00, 0x00, 0x00)
    white_r = _contrast_ratio(text_l, _relative_luminance(white))
    black_r = _contrast_ratio(text_l, _relative_luminance(black))
    return (0xFF, 0xFF, 0xFF) if white_r >= black_r else (0x00, 0x00, 0x00)


# ---------------------------------------------------------------------------
# LRU thumbnail cache
# ---------------------------------------------------------------------------


class StampThumbnails:
    """A bounded OrderedDict LRU of rendered stamp thumbnails (cap 32).

    Key = ``(text, md5(json.dumps(style_dict, sort_keys=True)))`` — the
    text plus a stable hash of the style projection. ``get`` touches the
    entry (move_to_end); ``put`` inserts/overwrites and evicts the OLDEST
    (``popitem(last=False)``) beyond the cap — the ``_tile_cache`` pattern
    from text_renderer.py:412.
    """

    def __init__(self, cap: int = _THUMB_CACHE_MAX) -> None:
        self._cap = cap
        self._cache: OrderedDict = OrderedDict()

    @staticmethod
    def key_for(text: str, style_dict: dict) -> tuple:
        """The stable cache key for one (text, style) pair."""
        digest = hashlib.md5(
            json.dumps(style_dict, sort_keys=True).encode("utf-8")
        ).hexdigest()
        return (text, digest)

    def get(self, text: str, style_dict: dict) -> QImage | None:
        """Return the cached thumbnail (LRU touch) or ``None``."""
        key = self.key_for(text, style_dict)
        img = self._cache.get(key)
        if img is not None:
            self._cache.move_to_end(key)
        return img

    def put(self, key: tuple, image: QImage) -> None:
        """Insert/overwrite ``key`` and evict the oldest beyond the cap."""
        self._cache[key] = image
        self._cache.move_to_end(key)
        while len(self._cache) > self._cap:
            self._cache.popitem(last=False)


#: The process-wide shared thumbnail cache (both gallery bodies + tests).
STAMP_THUMBNAILS = StampThumbnails()


def render_stamp_thumbnail(
    text: str, style_dict: dict, w: int = THUMB_RENDER_SIZE, h: int = THUMB_RENDER_SIZE
) -> QImage:
    """Render one stamp thumbnail WYSIWYG through the SHARED renderer.

    ``QImage(w, h, Format_ARGB32)`` filled with :func:`thumb_background`,
    ``setClipRect`` at the image boundary (``paint`` never clips — the
    thumbnail boundary IS the clip), then ``layout(text, style, rect,
    vertical=style.vertical)`` + ``paint(...)`` with a FRESH
    ``TextStyle.from_dict`` instance. The layout rect is INSET a few px so
    glyphs never touch the tile edge. The style renders AS-IS: auto-fit
    stamps shrink into the thumb; manual-size stamps overflow and clip
    (honest WYSIWYG — no special scaling). A missing font family falls
    back to Qt's default (never crashes). NEVER a QPainterPath glyph
    shortcut (stack crash on this Qt build).
    """
    img = QImage(w, h, QImage.Format.Format_ARGB32)
    bg = thumb_background(style_dict)
    img.fill(QColor(*bg))

    painter = QPainter(img)
    try:
        # UI-SPEC A6: paint() installs no clip, so the thumbnail boundary is
        # OURS to install — overflow renders only inside the pixmap.
        painter.setClipRect(0, 0, w, h)
        style = TextStyle.from_dict(style_dict if isinstance(style_dict, dict) else {})
        inset = max(4, min(w, h) // 16)
        result = layout(
            text,
            style,
            _qt_rectf(inset, inset, w - 2 * inset, h - 2 * inset),
            vertical=bool(getattr(style, "vertical", False)),
        )
        paint(painter, result, style)
    finally:
        painter.end()
    return img


def _qt_rectf(x: float, y: float, w: float, h: float):
    """QRectF builder (imported lazily to keep the module import graph flat)."""
    from PySide6.QtCore import QRectF

    return QRectF(x, y, w, h)


# ---------------------------------------------------------------------------
# StampsBody — the drag-source gallery list
# ---------------------------------------------------------------------------


class StampsBody(QListWidget):
    """The body widget of one stamp gallery section (Global or Project).

    A pure drag SOURCE + context-menu emitter: ``set_stamps`` renders the
    rows (WYSIWYG icon + tooltip), ``startDrag`` packs the row's stamp dict
    onto ``STAMP_MIME``, and Rename/Delete emit ``rename_requested`` /
    ``delete_requested`` — MainWindow performs the mutation and persists
    (single persistence owner; the body never edits its own store).
    """

    #: Any rename/delete/add mutation performed BY the body itself (reserved
    #: for future in-body affordances; MainWindow's persistence slot listens).
    stamps_changed = Signal()
    #: Context-menu Rename on ``row`` — MainWindow opens the name dialog.
    rename_requested = Signal(int)
    #: Context-menu Delete on ``row`` — MainWindow performs a plain delete.
    delete_requested = Signal(int)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        # The user-locked gallery shape: a wrapping icon grid, filled
        # horizontal-first, EXACTLY GRID_COLUMNS per row (see _reflow_grid).
        # IconMode + LeftToRight + Wrapping gives the horizontal-first
        # tile layout; Static movement keeps stamps fixed in the grid.
        # (setDragEnabled must come AFTER the view-mode config — setViewMode
        # resets the drag-enabled property.)
        self.setViewMode(QListWidget.ViewMode.IconMode)
        self.setFlow(QListWidget.Flow.LeftToRight)
        self.setWrapping(True)
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setMovement(QListWidget.Movement.Static)
        self.setUniformItemSizes(True)
        self.setDragEnabled(True)
        self.setIconSize(QSize(THUMB_GRID_SIZE, THUMB_GRID_SIZE))
        # Vertical bar AsNeeded; the cell math reserves a scrollbar allowance
        # so the 4-columns contract survives the bar appearing. Horizontal is
        # always off — rows wrap, they never scroll sideways.
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # Match the panel chrome: transparent over the section background;
        # the grid cell (gridSize) owns all spacing — no per-item margins.
        self.setStyleSheet(
            "QListWidget { background: transparent; border: none; }"
            "QListWidget::item { margin: 0px; }"
        )
        self.customContextMenuRequested.connect(self._on_context_menu)
        self.verticalScrollBar().rangeChanged.connect(
            self._on_vscroll_range_changed
        )
        self._reflow_grid()

    # ------------------------------------------------------------ grid shape
    @staticmethod
    def _cell_size_for(width: int) -> QSize:
        """The grid cell for a usable row width — EXACTLY GRID_COLUMNS fit.

        ``width`` is the row's usable pixel width (the caller subtracts the
        scrollbar allowance). The cell is ``width // GRID_COLUMNS`` floored
        at the tile size (a very narrow bar still shows four square tiles,
        just clipped at the frame), plus a caption band under the tile.
        """
        cell_w = max(THUMB_GRID_SIZE, width // GRID_COLUMNS)
        return QSize(cell_w, int(cell_w * 1.25))

    def _reflow_grid(self) -> None:
        """Re-apply the grid cell for the CURRENT width.

        Before the widget is shown the viewport width is not yet laid out
        (tests and construction), so the widget's own width is used; once
        visible the viewport width is the truth (it already accounts for
        the vertical scrollbar). A fixed allowance keeps exactly four
        columns when the AsNeeded scrollbar appears.
        """
        raw_w = self.viewport().width() if self.isVisible() else self.width()
        usable = max(
            raw_w - _SCROLLBAR_ALLOWANCE,
            THUMB_GRID_SIZE * GRID_COLUMNS,
        )
        self.setGridSize(self._cell_size_for(usable))

    def _on_vscroll_range_changed(self, _min: int, _max: int) -> None:
        self._reflow_grid()

    def resizeEvent(self, event) -> None:  # noqa: N802
        self._reflow_grid()
        super().resizeEvent(event)

    def showEvent(self, event) -> None:  # noqa: N802
        self._reflow_grid()
        super().showEvent(event)

    # ------------------------------------------------------------- population
    def set_stamps(self, stamps: list[dict]) -> None:
        """Re-render ALL rows from ``stamps`` (projected ``Stamp.to_dict()``
        dicts): thumbnail icon, ``name — text`` tooltip, stamp dict on
        ``Qt.ItemDataRole.UserRole``."""
        self.clear()
        for stamp in stamps:
            text = str(stamp.get("text", ""))
            name = str(stamp.get("name", ""))
            style_dict = stamp.get("style")
            if not isinstance(style_dict, dict):
                style_dict = {}

            thumb = STAMP_THUMBNAILS.get(text, style_dict)
            if thumb is None:
                thumb = render_stamp_thumbnail(text, style_dict)
                STAMP_THUMBNAILS.put(
                    StampThumbnails.key_for(text, style_dict), thumb
                )

            item = QListWidgetItem()
            item.setIcon(QPixmap.fromImage(thumb))
            preview = text if len(text) <= 40 else text[:40] + "…"
            item.setToolTip(f"{name}\n{preview}")
            item.setData(Qt.ItemDataRole.UserRole, dict(stamp))
            self.addItem(item)

    # ------------------------------------------------------------------ drag
    def startDrag(self, actions) -> None:  # noqa: N802
        """Pack the current row's stamp dict onto ``STAMP_MIME`` and exec.

        The QDrag, its QMimeData, and the drag pixmap are all built and
        exec'd in ONE local scope (a GC'd QMimeData mid-drag is a dead
        drag). Only Copy/Move intents start a drag — plain selection
        clicks never reach here. ``exec`` (the 6.x spelling; ``start`` is
        removed) runs the NATIVE drag loop — on Windows it blocks until
        the gesture ends (tests stub QDrag for exactly this reason).
        """
        if actions not in (
            Qt.DropAction.CopyAction,
            Qt.DropAction.MoveAction,
            Qt.DropAction.CopyAction | Qt.DropAction.MoveAction,
        ):
            super().startDrag(actions)
            return
        item = self.currentItem()
        if item is None:
            return
        payload = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(payload, dict):
            return

        drag = QDrag(self)
        drag.setMimeData(make_stamp_mime_data(payload))
        # The dragged preview mirrors the grid tile (the icon, at icon size).
        drag.setPixmap(item.icon().pixmap(self.iconSize()))
        drag.exec(Qt.DropAction.CopyAction)

    # ---------------------------------------------------------- context menu
    def _on_context_menu(self, pos) -> None:
        """Rename / Delete on the row under ``pos`` (emit; MainWindow acts)."""
        item = self.itemAt(pos)
        if item is None:
            return
        row = self.row(item)
        menu = QMenu(self)
        act_rename = menu.addAction("Rename…")
        menu.addSeparator()
        act_delete = menu.addAction("Delete")
        chosen = menu.exec(self.mapToGlobal(pos))
        if chosen is act_rename:
            self.rename_requested.emit(row)
        elif chosen is act_delete:
            self.delete_requested.emit(row)


def make_stamp_mime_data(payload: dict):
    """Build a QMimeData carrying ``payload`` as UTF-8 JSON on ``STAMP_MIME``.

    ONE factory shared by the drag source (startDrag) and the integration
    tests — the wire format spelling lives in exactly one place. The
    returned QMimeData must be consumed (set on the QDrag) while THIS
    reference is still alive — the caller keeps it in scope through the
    ``drag.exec`` call.
    """
    from PySide6.QtCore import QMimeData

    mime = QMimeData()
    mime.setData(
        STAMP_MIME,
        json.dumps(payload, ensure_ascii=False).encode("utf-8"),
    )
    return mime
