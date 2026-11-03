"""``CurveWidget`` + ``CurvesDialog`` — the Tools → Curves… dialog (plan 06-04).

UI-SPEC surface 30 (PROJ-04 curves, D-01…D-08): the full draggable curve
editor that replaces the Levels dialog. The custom ``CurveWidget`` draws the
256-unit grid (64-unit major / 16-unit minor gridlines), the muted diagonal
reference, the faint D-08 luminance histogram, the accent 2px curve polyline,
and the control-point handles (8x8 interior / 10x10 endpoints); it owns the
D-04 interaction (click-add, drag, double-click-delete, endpoints y-only) and
the D-07 keyboard story (arrows nudge ±1 / Shift=±10, Tab / Shift+Tab point
selection).

``CurvesDialog`` is a **collector + preview driver** (RESEARCH Pitfall 3/9 —
the Levels dialog template (05-06)): it never mutates models and no undo pushes
originate here. Every control change funnels into the single ``_refresh`` →
``_preview`` → ``preview_callback`` path (the capture-suppressed canvas
preview); ``[Cancel]`` ``reject()``s and ``[Apply]`` stores
``result_values = (master_points, channel_points)`` and ``accept()``s. The
curve is the single source of truth (D-02/D-03): the black/white quick-access
rows sync to the endpoints, the gamma row syncs to the curve's sampled output
at input 128 (A3), the In/Out spins drive the selected point, and everything
is cross-clamped (black max = white−1, white min = black+1; T-05-07
discipline) in ONE ``_updating``-guarded pass.

The level-pick surface (quick-261102-ifg) rides the same single driver: a
Pick White / Pick Black click on the whole-page thumbnail (or the Auto
button's percentile points from the precomputed histogram) injects interior
master points through ``CurveWidget._add_point`` and fires ``_refresh``
exactly ONCE — the picked patch statistic is the full-res MEDIAN luminance
(``image_ops.patch_level``, a deliberate deviation from the canonical
GIMP/darktable mean, taken for JPEG-halo robustness).
"""
from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from manga_ai_studio.core import image_ops

# ---------------------------------------------------------------------------
# CurveWidget geometry constants (UI-SPEC surface 30 §Spacing)
# ---------------------------------------------------------------------------

_GRID_MAJOR = 64  # major gridline interval (units)
_GRID_MINOR = 16  # minor gridline interval (units)
_HIT_RADIUS = 10  # px point hit-test radius (click selects/drags within it)
_HANDLE_SIZE = 8  # interior point handle (px)
_ENDPOINT_SIZE = 10  # endpoint handle (px) — visually distinct
_PLOT_MARGIN = 8  # plot square inset from the widget edges (px)

# Pick-surface thumbnail bounds (quick-261102-ifg): the static whole-page
# thumbnail fits within this box, never upscaled (the _Minimap discipline).
_PICK_THUMB_MAX_W = 180
_PICK_THUMB_MAX_H = 240

# Dark QSS for the dialog (UI-SPEC §Color tokens — the Levels dialog QSS
# block extended with QToolButton (channel switcher accent checked state) +
# the Small muted helper labels ("Preset:" / "Channel:", 12px #9a9aa2)).
_DIALOG_QSS = """
QDialog { background: #232328; }
QLabel { color: #e8e8ea; }
QLabel#helper_label { font-size: 12px; color: #9a9aa2; }
QSpinBox, QDoubleSpinBox {
    background: #2d2d33;
    border: 1px solid #3a3a42;
    border-radius: 2px;
    color: #e8e8ea;
    padding: 1px 4px;
}
QSlider::groove:horizontal {
    background: #3a3a42;
    height: 4px;
    border-radius: 2px;
}
QSlider::handle:horizontal {
    background: #00d4ff;
    width: 12px;
    margin: -5px 0;
    border-radius: 6px;
}
QSlider::sub-page:horizontal { background: #00d4ff; border-radius: 2px; }
QPushButton {
    background: #2d2d33;
    border: 1px solid #3a3a42;
    border-radius: 2px;
    padding: 4px 12px;
    color: #e8e8ea;
}
QPushButton:hover { background: #34343c; }
QPushButton:default { border: 1px solid #00d4ff; }
QToolButton {
    background: #2d2d33;
    border: 1px solid #3a3a42;
    border-radius: 2px;
    padding: 3px 10px;
    color: #9a9aa2;
}
QToolButton:hover { background: #34343c; }
QToolButton:checked { border: 1px solid #00d4ff; color: #00d4ff; }
"""


class CurveWidget(QWidget):
    """The custom QPainter curve control (D-04 click/drag/D-07 keyboard).

    Owns one point list (the dialog hands it the current channel's list by
    reference, so the dialog stays the single source of truth). Emits
    ``points_changed`` after every mutation and ``point_selected(int)`` when
    the selected point changes. All mutations clamp to [0,255]² with x-order
    preserved; endpoints are y-draggable only (T-06-05).
    """

    points_changed = Signal()
    point_selected = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        # D-07: the widget must accept keyboard focus for the full story.
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._points: list[tuple[int, int]] = [(0, 0), (255, 255)]
        self._selected = 0
        self._histogram: np.ndarray | None = None
        self._dragging = False
        self.setMinimumSize(280, 240)

    # -------------------------------------------------------- geometry map
    def plot_rect(self) -> QRectF:
        """The square plot area — largest square in the widget minus 8px."""
        side = max(min(self.width(), self.height()) - 2 * _PLOT_MARGIN, 1)
        x = (self.width() - side) / 2.0
        y = (self.height() - side) / 2.0
        return QRectF(x, y, side, side)

    def unit_to_widget(self, x: int, y: int) -> QPointF:
        """Map unit-space [0,255]² to widget coords (y axis inverted)."""
        r = self.plot_rect()
        return QPointF(
            r.left() + x / 255.0 * r.width(),
            r.bottom() - y / 255.0 * r.height(),
        )

    def widget_to_unit(self, pos) -> tuple[int, int]:
        """Map a widget-space point to rounded unit coordinates."""
        r = self.plot_rect()
        ux = (pos.x() - r.left()) / r.width() * 255.0
        uy = (r.bottom() - pos.y()) / r.height() * 255.0
        return int(round(ux)), int(round(uy))

    # -------------------------------------------------------------- paint
    def paintEvent(self, event) -> None:  # noqa: N802 (Qt name)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = self.plot_rect()

        # Plot background + 1px border.
        p.fillRect(r, QColor("#0b0b0e"))
        p.setPen(QColor("#3a3a42"))
        p.drawRect(r)

        # Faint D-08 histogram bars behind the gridlines (0.14 alpha).
        if self._histogram is not None and self._histogram.size == 256:
            peak = float(self._histogram.max())
            if peak > 0:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(232, 232, 234, 36))  # rgba(232,232,234,0.14)
                step = r.width() / 256.0
                for i, count in enumerate(self._histogram):
                    if count <= 0:
                        continue
                    h = max(1.0, count / peak * r.height())
                    p.drawRect(
                        QRectF(r.left() + i * step, r.bottom() - h, step, h)
                    )

        # Gridlines: minor 16-unit (reduced alpha), major 64-unit.
        minor = QColor("#3a3a42")
        minor.setAlpha(90)
        for u in range(1, 256):
            if u % _GRID_MAJOR == 0:
                p.setPen(QColor("#3a3a42"))
            elif u % _GRID_MINOR == 0:
                p.setPen(minor)
            else:
                continue
            frac = u / 255.0
            x = r.left() + frac * r.width()
            p.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
            y = r.bottom() - frac * r.height()
            p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))

        # Muted diagonal reference line (#9a9aa2).
        p.setPen(QColor("#9a9aa2"))
        p.drawLine(self.unit_to_widget(0, 0), self.unit_to_widget(255, 255))

        # Accent 2px curve polyline through the mapped points.
        if len(self._points) >= 2:
            path = QPainterPath()
            for i, (x, y) in enumerate(self._points):
                pt = self.unit_to_widget(x, y)
                if i == 0:
                    path.moveTo(pt)
                else:
                    path.lineTo(pt)
            p.setPen(QPen(QColor("#00d4ff"), 2.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)

        # Handles: 8x8 interior, 10x10 endpoints; selected = accent outline.
        n = len(self._points)
        for i, (x, y) in enumerate(self._points):
            pt = self.unit_to_widget(x, y)
            size = _ENDPOINT_SIZE if i in (0, n - 1) else _HANDLE_SIZE
            half = size / 2.0
            rect = QRectF(pt.x() - half, pt.y() - half, size, size)
            if i == self._selected:
                p.setPen(QPen(QColor("#00d4ff"), 2.0))
            else:
                p.setPen(QColor("#3a3a42"))
            p.setBrush(QColor("#e8e8ea"))
            p.drawRect(rect)

    # -------------------------------------------------------- interaction
    def _hit_test(self, pos) -> int | None:
        """Index of the point within ``_HIT_RADIUS`` px of ``pos``, else None."""
        best: int | None = None
        best_d = _HIT_RADIUS
        for i, (x, y) in enumerate(self._points):
            pt = self.unit_to_widget(x, y)
            d = math.hypot(pos.x() - pt.x(), pos.y() - pt.y())
            if d <= best_d:
                best_d = d
                best = i
        return best

    def _clamp_move(self, index: int, x: int, y: int) -> tuple[int, int]:
        """Clamp a candidate (x, y) for point ``index`` (D-04, T-06-05).

        Endpoints move y-only (x fixed at 0/255); interior points keep x
        strictly between their neighbors and y in [0,255].
        """
        y = max(0, min(255, y))
        n = len(self._points)
        if index in (0, n - 1):
            return self._points[index][0], y
        lo = self._points[index - 1][0] + 1
        hi = self._points[index + 1][0] - 1
        return max(lo, min(hi, x)), y

    def _move_selected(self, x: int, y: int) -> None:
        """Move the selected point with clamps and repaint (no signal)."""
        nx, ny = self._clamp_move(self._selected, x, y)
        if nx != self._points[self._selected][0] or ny != self._points[
            self._selected
        ][1]:
            self._points[self._selected] = (nx, ny)
            self.update()

    def _add_point(self, x: int, y: int) -> int:
        """Add a point at (x, y) preserving x-order; returns its index.

        A click at an x that already holds a point updates that point's y
        instead (last-wins at add-time — matches the LUT backstop, UI-SPEC
        surface 30); the endpoints own x = 0/255, so a fresh point is always
        inserted strictly between neighbors. y clamps to [0,255].
        """
        y = max(0, min(255, y))
        x = max(0, min(255, x))
        pts = self._points
        for i, (px, _py) in enumerate(pts):
            if px == x:
                if pts[i][1] != y:
                    pts[i] = (px, y)
                    self.update()
                return i
        i = 0
        while i < len(pts) and pts[i][0] < x:
            i += 1
        pts.insert(i, (x, y))
        self.update()
        return i

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt name)
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        pos = event.position().toPoint()
        idx = self._hit_test(pos)
        if idx is not None:
            self._selected = idx
            self._dragging = True
            self.point_selected.emit(idx)
            self.update()
        else:
            x, y = self.widget_to_unit(pos)
            self._selected = self._add_point(x, y)
            self._dragging = True
            self.points_changed.emit()
            self.point_selected.emit(self._selected)
            self.update()
        event.accept()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 (Qt name)
        if not self._dragging:
            super().mouseMoveEvent(event)
            return
        x, y = self.widget_to_unit(event.position().toPoint())
        self._move_selected(x, y)
        event.accept()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 (Qt name)
        if self._dragging and event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            self.points_changed.emit()
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802 (Qt name)
        if event.button() != Qt.MouseButton.LeftButton:
            super().mouseDoubleClickEvent(event)
            return
        idx = self._hit_test(event.position().toPoint())
        n = len(self._points)
        if idx is not None and idx not in (0, n - 1):
            del self._points[idx]
            self._selected = max(0, min(self._selected, len(self._points) - 1))
            self.points_changed.emit()
            self.update()
        event.accept()

    def keyPressEvent(self, event) -> None:  # noqa: N802 (Qt name)
        key = event.key()
        if key in (
            Qt.Key.Key_Left,
            Qt.Key.Key_Right,
            Qt.Key.Key_Up,
            Qt.Key.Key_Down,
        ):
            step = (
                10
                if event.modifiers() & Qt.KeyboardModifier.ShiftModifier
                else 1
            )
            x, y = self._points[self._selected]
            if key == Qt.Key.Key_Left:
                x -= step
            elif key == Qt.Key.Key_Right:
                x += step
            elif key == Qt.Key.Key_Up:
                y += step
            else:
                y -= step
            before = self._points[self._selected]
            self._move_selected(x, y)
            if self._points[self._selected] != before:
                self.points_changed.emit()
            event.accept()
            return
        if key == Qt.Key.Key_Tab:
            n = len(self._points)
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                self._selected = (self._selected - 1) % n
            else:
                self._selected = (self._selected + 1) % n
            self.point_selected.emit(self._selected)
            self.update()
            event.accept()
            return
        super().keyPressEvent(event)


class _PickSurface(QLabel):
    """The whole-page level-pick surface (quick-261102-ifg) — the
    ``_Minimap`` discipline mirrored with pick markers instead of a region
    rect.

    Holds NO dialog state, NO timer, and never renders: ``set_page`` builds
    the STATIC whole-page thumbnail ONCE (a fit-scale downscale within
    ``_PICK_THUMB_MAX_W`` x ``_PICK_THUMB_MAX_H``, capped at 1.0 — never
    upscaled); the stored ``_scale`` is the single source for the pick
    markers AND the inverse click map. A left click reports
    ``on_pick(px, py)`` in FULL-RESOLUTION page coordinates on PRESS only
    (a pick is one click — no drag-picking). ``set_marks`` stores the
    page-coord marker tuples (test-visible) and repaints; ``paintEvent``
    draws the pixmap plus at most two accent ``#00d4ff`` markers mapped by
    the scale — the black pick a 6px FILLED square, the white pick a 6px
    OUTLINED square (the accent is the only color; zero new QSS rules).

    Fidelity rule: the thumbnail is a navigation aid ONLY — the patch
    statistic is always read from the caller's full-res page array
    (``image_ops.patch_level``), never from the downscaled pixmap's
    interpolated pixels. Page-less (no ``set_page``): paints nothing and a
    click is a no-op (the bare-ctor law).
    """

    def __init__(self, on_pick, parent=None) -> None:
        super().__init__(parent)
        self._on_pick = on_pick
        self._page_pixmap: QPixmap | None = None
        self._scale: float = 1.0
        self._marks: dict[str, tuple[int, int] | None] = {
            "black": None,
            "white": None,
        }
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_page(self, page: np.ndarray) -> None:
        """Build the static thumbnail ONCE from the page:
        ``scale = min(_PICK_THUMB_MAX_W/pw, _PICK_THUMB_MAX_H/ph, 1.0)``.
        The ``QImage(...).copy()`` is the Qt-boundary detach (the pixmap
        owns its pixels past the ndarray's lifetime)."""
        ph, pw = page.shape[:2]
        scale = min(_PICK_THUMB_MAX_W / pw, _PICK_THUMB_MAX_H / ph, 1.0)
        tw = max(1, int(round(pw * scale)))
        th = max(1, int(round(ph * scale)))
        img = QImage(page.data, pw, ph, pw * 3, QImage.Format.Format_RGB888)
        self._page_pixmap = QPixmap.fromImage(img.copy()).scaled(
            tw,
            th,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self._scale = tw / pw
        self.setFixedSize(tw, th)

    def _page_pos(self, event) -> tuple[int, int]:
        """Inverse map: widget pos / scale -> PAGE coordinates, clamped to
        the page's last pixel (the ``_Minimap`` map verbatim shape — the
        widget may be smaller than the page, and a fabricated event may
        land outside the widget)."""
        px = int(event.position().x() / self._scale)
        py = int(event.position().y() / self._scale)
        if self._page_pixmap is not None:
            pw = int(round(self._page_pixmap.width() / self._scale))
            ph = int(round(self._page_pixmap.height() / self._scale))
            px = min(max(px, 0), pw - 1)
            py = min(max(py, 0), ph - 1)
        return (px, py)

    def set_marks(self, black_xy, white_xy) -> None:
        """Store the page-coord marker tuples (test-visible) and repaint —
        the only trigger for a repaint besides the page itself."""
        self._marks = {"black": black_xy, "white": white_xy}
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt name)
        painter = QPainter(self)
        if self._page_pixmap is not None:
            painter.drawPixmap(0, 0, self._page_pixmap)
        if self._page_pixmap is not None and any(
            m is not None for m in self._marks.values()
        ):
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            pen = QPen(QColor("#00d4ff"))  # the accent — zero new palette colors
            pen.setWidth(2)
            painter.setPen(pen)
            for kind in ("black", "white"):
                m = self._marks.get(kind)
                if m is None:
                    continue
                mx, my = m[0] * self._scale, m[1] * self._scale
                rect = QRectF(mx - 3.0, my - 3.0, 6.0, 6.0)  # 6px square
                if kind == "black":
                    painter.setBrush(QColor("#00d4ff"))  # filled
                    painter.drawRect(rect)
                else:
                    painter.setBrush(Qt.BrushStyle.NoBrush)  # outlined
                    painter.drawRect(rect)
        painter.end()

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt name)
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self._page_pixmap is None:
            return  # page-less click: a no-op (the bare-ctor law)
        self._on_pick(*self._page_pos(event))


class CurvesDialog(QDialog):
    """Collector + preview driver for the Curves flow (D-01…D-08, PROJ-04).

    The Levels dialog shape (05-06) extended with the CurveWidget: preset row
    + channel switcher on top, black/white quick-access rows above the grid,
    gamma + In/Out below, [Cancel][Apply] at the bottom (UI-SPEC surface 30).

    Pure collector (RESEARCH Pitfall 3/9): the dialog never mutates models
    and no undo pushes originate here. The curve is the single source of
    truth (D-02/D-03) — every control change funnels into ONE
    ``_updating``-guarded ``_refresh`` that re-syncs every control from the
    current channel's points (with the white>black cross-clamp, T-05-07) and
    drives the composed preview through the single ``_preview`` driver.
    ``[Apply]`` stores ``result_values = (master_points, channel_points)``
    for the MainWindow (plan 06-05 ``_on_curves``).

    The level-pick row (quick-261102-ifg) — whole-page thumbnail + Pick
    White / Pick Black droppers + Auto — follows the same law: each pick
    or Auto click injects interior RGB-master points via
    ``CurveWidget._add_point`` (last-wins, re-picks move the point) and
    fires ``_refresh`` exactly ONCE; the black/white ROW spins are endpoint
    OUTPUTS and are never driven by picks. The picked value is the
    full-res patch MEDIAN (``image_ops.patch_level`` — deliberately not
    the canonical GIMP/darktable mean, for JPEG-halo robustness), and Auto
    reads the precomputed D-08 histogram via
    ``image_ops.auto_levels_points`` without ever recomputing it.
    """

    # Gamma log-slider mapping (UI-SPEC surface 30 range 0.10..4.00) — the
    # Levels dialog constants, reused verbatim per the plan contract.
    GAMMA_MIN = 0.10
    GAMMA_MAX = 4.00
    GAMMA_STEPS = 1000

    # D-05 preset starting points (RESEARCH A2, locked in 06-UI-SPEC:30).
    # Presets are fully editable afterwards — starting points, never locked.
    PRESETS = {
        "Linear": [(0, 0), (255, 255)],
        "S-curve": [(0, 0), (64, 40), (192, 215), (255, 255)],
        "Brighten": [(0, 0), (128, 150), (255, 255)],
        "Darken": [(0, 0), (128, 105), (255, 255)],
    }
    _PRESET_TOOLTIPS = {
        "Linear": "Reset the curve to a straight line.",
        "S-curve": "Add contrast — classic S-curve.",
        "Brighten": "Brighten midtones.",
        "Darken": "Darken midtones.",
    }
    CHANNELS = ("RGB", "R", "G", "B")
    # Level-pick dropper arming (quick-261102-ifg): button text -> mode.
    _PICK_MODE_BY_TEXT = {"Pick White": "white", "Pick Black": "black"}

    def __init__(
        self,
        parent=None,
        page_image=None,
        preview_callback=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Curves")
        self.setObjectName("curves_dialog")
        self.setModal(True)

        # The caller's detached pre-dialog image (restore/apply base). The
        # preview composes from this base only (Pitfall 2/9).
        self._page_image = page_image
        self.preview_callback = preview_callback
        self._updating = False
        # True while _refresh back-maps the gamma spin (display mirror) —
        # suppresses the forward gamma handler so a back-map never
        # re-injects the (128, y) point (A3: inject on user gamma edits).
        self._gamma_syncing = False
        self._selected = 0
        self._current_channel = "RGB"
        # Level-pick state (quick-261102-ifg): the armed dropper mode
        # ("white"/"black"/None) + the last picked input values and their
        # page-coord marker positions (None until first pick).
        self._pick_mode: str | None = None
        self._picked_black_x: int | None = None
        self._picked_white_x: int | None = None
        self._picked_black_pos: tuple[int, int] | None = None
        self._picked_white_pos: tuple[int, int] | None = None
        # D-08: per-channel histograms computed ONCE at open from a detached
        # copy of the page image (Pitfall 2/5) — never recomputed while
        # editing. Master = luminance, R/G/B = the plane (A7).
        self._histograms: dict[str, np.ndarray | None] = {
            ch: None for ch in self.CHANNELS
        }
        if page_image is not None:
            hist_src = page_image.copy()
            lum = (
                0.299 * hist_src[..., 0].astype(np.float64)
                + 0.587 * hist_src[..., 1].astype(np.float64)
                + 0.114 * hist_src[..., 2].astype(np.float64)
            )
            self._histograms["RGB"] = np.histogram(
                lum, bins=256, range=(0, 256)
            )[0].astype(np.float64)
            for ch, idx in (("R", 0), ("G", 1), ("B", 2)):
                plane = hist_src[..., idx].astype(np.float64)
                self._histograms[ch] = np.histogram(
                    plane, bins=256, range=(0, 256)
                )[0].astype(np.float64)
        # Per-channel point sets — the CurveWidget edits the current
        # channel's list by reference (D-06 channel independence).
        self._channel_points: dict[str, list[tuple[int, int]]] = {
            ch: [(0, 0), (255, 255)] for ch in self.CHANNELS
        }
        # Result carrier (read by the MainWindow after exec() == Accepted).
        self.result_values: tuple[
            list[tuple[int, int]], dict[str, list[tuple[int, int]]]
        ] = (
            list(self._channel_points["RGB"]),
            {ch: list(pts) for ch, pts in self._channel_points.items()},
        )

        # D-12: 14px Body base font from birth (A4 — assert pixelSize).
        base_font = QFont(self.font())
        base_font.setPixelSize(14)
        self.setFont(base_font)

        root = QVBoxLayout(self)
        root.setSpacing(8)

        # ---- preset row (D-05) + channel switcher (D-06), top -----------
        top = QHBoxLayout()
        preset_label = QLabel("Preset:", self)
        preset_label.setObjectName("helper_label")
        top.addWidget(preset_label)
        self.preset_buttons: dict[str, QPushButton] = {}
        for name in self.PRESETS:
            btn = QPushButton(name, self)
            btn.setToolTip(self._PRESET_TOOLTIPS[name])
            self.preset_buttons[name] = btn
            top.addWidget(btn)
        top.addSpacing(12)
        channel_label = QLabel("Channel:", self)
        channel_label.setObjectName("helper_label")
        top.addWidget(channel_label)
        self.channel_buttons: dict[str, QToolButton] = {}
        self.channel_group = QButtonGroup(self)
        self.channel_group.setExclusive(True)
        for name in self.CHANNELS:
            btn = QToolButton(self)
            btn.setText(name)
            btn.setCheckable(True)
            self.channel_buttons[name] = btn
            self.channel_group.addButton(btn)
            top.addWidget(btn)
        self.channel_buttons["RGB"].setChecked(True)
        top.addStretch(1)
        root.addLayout(top)

        # ---- black/white quick-access rows (D-01: ABOVE the grid) -------
        form = QFormLayout()
        self.black_slider = QSlider(Qt.Orientation.Horizontal, self)
        self.black_slider.setRange(0, 255)
        self.black_slider.setValue(0)
        self.black_spin = QSpinBox(self)
        self.black_spin.setRange(0, 255)
        self.black_spin.setValue(0)
        form.addRow("Black point:", self._row(self.black_slider, self.black_spin))

        self.white_slider = QSlider(Qt.Orientation.Horizontal, self)
        self.white_slider.setRange(0, 255)
        self.white_slider.setValue(255)
        self.white_spin = QSpinBox(self)
        self.white_spin.setRange(0, 255)
        self.white_spin.setValue(255)
        form.addRow("White point:", self._row(self.white_slider, self.white_spin))
        root.addLayout(form)

        # ---- level-pick row (quick-261102-ifg): thumbnail + controls ----
        # The static whole-page thumbnail (pick surface) left, the dropper
        # + Auto controls right. The two pick buttons are checkable in an
        # exclusive QButtonGroup (the channel-switcher pattern), NEITHER
        # checked at birth; Auto is disabled at birth when the dialog has
        # no precomputed RGB histogram. All three ride the existing QSS
        # blocks — zero new QSS rules.
        self.pick_surface = _PickSurface(self._on_pick, self)
        if page_image is not None:
            self.pick_surface.set_page(page_image)
        pick_row = QHBoxLayout()
        pick_row.addWidget(self.pick_surface)
        pick_controls = QVBoxLayout()
        self.pick_white_btn = QToolButton(self)
        self.pick_white_btn.setText("Pick White")
        self.pick_white_btn.setCheckable(True)
        self.pick_white_btn.setToolTip(
            "Arm the white dropper, then click the whitest page point."
        )
        self.pick_black_btn = QToolButton(self)
        self.pick_black_btn.setText("Pick Black")
        self.pick_black_btn.setCheckable(True)
        self.pick_black_btn.setToolTip(
            "Arm the black dropper, then click the blackest page point."
        )
        self.pick_group = QButtonGroup(self)
        self.pick_group.setExclusive(True)
        self.pick_group.addButton(self.pick_white_btn)
        self.pick_group.addButton(self.pick_black_btn)
        self.auto_btn = QPushButton("Auto", self)
        self.auto_btn.setToolTip(
            "Set both points automatically (0.5% percentile clip)."
        )
        self.auto_btn.setEnabled(self._histograms["RGB"] is not None)
        pick_controls.addWidget(self.pick_white_btn)
        pick_controls.addWidget(self.pick_black_btn)
        pick_controls.addWidget(self.auto_btn)
        pick_controls.addStretch(1)
        pick_row.addLayout(pick_controls)
        pick_row.addStretch(1)
        root.addLayout(pick_row)

        # ---- the curve grid (stretch) ------------------------------------
        self.curve_widget = CurveWidget(self)
        # Hand the widget the CURRENT channel's list by reference — widget
        # edits land directly in _channel_points (single source of truth).
        self.curve_widget._points = self._channel_points[self._current_channel]
        self.curve_widget._histogram = self._histograms[self._current_channel]
        root.addWidget(self.curve_widget, 1)

        # ---- gamma + In/Out rows (below the grid) ------------------------
        form2 = QFormLayout()
        self.gamma_slider = QSlider(Qt.Orientation.Horizontal, self)
        self.gamma_slider.setRange(0, self.GAMMA_STEPS)
        self.gamma_slider.setValue(self._gamma_to_slider(1.00))
        self.gamma_spin = QDoubleSpinBox(self)
        self.gamma_spin.setRange(self.GAMMA_MIN, self.GAMMA_MAX)
        self.gamma_spin.setDecimals(2)
        self.gamma_spin.setSingleStep(0.01)
        self.gamma_spin.setValue(1.00)
        form2.addRow("Gamma:", self._row(self.gamma_slider, self.gamma_spin))

        self.in_spin = QSpinBox(self)
        self.in_spin.setRange(0, 255)
        self.out_spin = QSpinBox(self)
        self.out_spin.setRange(0, 255)
        form2.addRow("In:", self.in_spin)
        form2.addRow("Out:", self.out_spin)
        root.addLayout(form2)

        # [Cancel] [Apply] (Apply default, accent border per the QSS).
        buttons = QHBoxLayout()
        self.cancel_btn = QPushButton("Cancel", self)
        self.cancel_btn.clicked.connect(self.reject)
        self.apply_btn = QPushButton("Apply", self)
        self.apply_btn.setDefault(True)
        self.apply_btn.clicked.connect(self._on_apply)
        buttons.addStretch(1)
        buttons.addWidget(self.cancel_btn)
        buttons.addWidget(self.apply_btn)
        root.addLayout(buttons)

        self.setStyleSheet(_DIALOG_QSS)

        # ---- widget wiring ------------------------------------------------
        # Black/white rows: slider <-> spin direct links (Qt does not re-emit
        # identical values) + the endpoint mutation through the spin's
        # valueChanged — every change funnels into ONE _refresh.
        self.black_spin.valueChanged.connect(self.black_slider.setValue)
        self.black_slider.valueChanged.connect(self.black_spin.setValue)
        self.black_spin.valueChanged.connect(self._on_black_changed)
        self.white_spin.valueChanged.connect(self.white_slider.setValue)
        self.white_slider.valueChanged.connect(self.white_spin.setValue)
        self.white_spin.valueChanged.connect(self._on_white_changed)
        # Gamma: log-scaled slider <-> spin (Levels verbatim) + midpoint
        # anchor injection through the spin's valueChanged.
        self.gamma_spin.valueChanged.connect(self._on_gamma_spin_changed)
        self.gamma_slider.valueChanged.connect(self._on_gamma_slider_changed)
        self.gamma_spin.valueChanged.connect(self._on_gamma_changed)
        # In/Out spins drive the selected point.
        self.in_spin.valueChanged.connect(self._on_in_changed)
        self.out_spin.valueChanged.connect(self._on_out_changed)
        # The widget's curve edits + selection changes -> the shared refresh.
        self.curve_widget.points_changed.connect(self._refresh)
        self.curve_widget.point_selected.connect(self._on_point_selected)

        # Presets (D-05): one click replaces the CURRENT channel's points
        # with the preset's starting points — fully editable afterwards.
        for name in self.PRESETS:
            self.preset_buttons[name].clicked.connect(
                lambda checked=False, n=name: self._apply_preset(n)
            )

        # Channel switcher (D-06): exclusive checkable QToolButtons; the
        # clicked channel's points + histogram load into the widget.
        self.channel_group.buttonClicked.connect(self._on_channel_clicked)

        # Level picks (quick-261102-ifg): arming a dropper sets the pick
        # mode (unchecking disarms it); Auto derives (b, w) from the
        # precomputed RGB histogram. Neither arm nor disarm refreshes —
        # only a pick or an Auto click fires _refresh, exactly once each.
        self.pick_group.buttonClicked.connect(self._on_pick_mode_clicked)
        self.auto_btn.clicked.connect(self._on_auto)

        # Apply the initial state once: clamps + preview with the defaults.
        self._refresh()

    # ------------------------------------------------------------ structure
    def _row(self, slider: QSlider, spin) -> QHBoxLayout:
        """A slider + spinbox row (spin right-aligned after a stretch)."""
        row = QHBoxLayout()
        row.addWidget(slider, 1)
        row.addWidget(spin)
        return row

    # -------------------------------------------------------------- gamma map
    def _gamma_to_slider(self, gamma: float) -> int:
        """Map a linear gamma value onto the log-scaled slider position."""
        span = math.log(self.GAMMA_MAX) - math.log(self.GAMMA_MIN)
        t = (math.log(gamma) - math.log(self.GAMMA_MIN)) / span
        return int(round(t * self.GAMMA_STEPS))

    def _slider_to_gamma(self, t: int) -> float:
        """Map a log-scaled slider position back to a linear gamma value."""
        span = math.log(self.GAMMA_MAX) - math.log(self.GAMMA_MIN)
        g = math.exp(math.log(self.GAMMA_MIN) + span * t / self.GAMMA_STEPS)
        return round(g, 2)

    def _on_gamma_slider_changed(self, t: int) -> None:
        """Sync the gamma spinbox from the log-scaled slider."""
        self.gamma_spin.setValue(self._slider_to_gamma(t))

    def _on_gamma_spin_changed(self, g: float) -> None:
        """Sync the log-scaled slider from the gamma spinbox."""
        self.gamma_slider.setValue(self._gamma_to_slider(g))

    # ------------------------------------------------------------- handlers
    def _on_black_changed(self, value: int) -> None:
        """The black row drives the left endpoint's y (input 0)."""
        self.curve_widget._points[0] = (0, value)
        self._refresh()

    def _on_white_changed(self, value: int) -> None:
        """The white row drives the right endpoint's y (input 255)."""
        self.curve_widget._points[-1] = (255, value)
        self._refresh()

    def _on_gamma_changed(self, g: float) -> None:
        """Position the (128, y) midpoint anchor (D-03/A3).

        Setting gamma injects or moves the point at input 128 with
        ``y = round(255 * 0.5^(1/g))`` — gamma 1.00 positions y = 128 (the
        diagonal). Suppressed while ``_refresh`` back-maps the spin (the
        back-map is a display mirror — the injection is forward-only).
        """
        if self._gamma_syncing:
            return
        y = int(round(255.0 * 0.5 ** (1.0 / g)))
        pts = self.curve_widget._points
        for i, (px, _py) in enumerate(pts):
            if px == 128:
                pts[i] = (128, y)
                break
        else:
            i = 0
            while i < len(pts) and pts[i][0] < 128:
                i += 1
            pts.insert(i, (128, y))
        self._refresh()

    def _on_in_changed(self, value: int) -> None:
        """The In spin drives the selected point's x (range-constrained)."""
        pts = self.curve_widget._points
        sel = min(self._selected, len(pts) - 1)
        if sel in (0, len(pts) - 1):
            return  # endpoints never move horizontally (D-04)
        pts[sel] = (value, pts[sel][1])
        self._refresh()

    def _on_out_changed(self, value: int) -> None:
        """The Out spin drives the selected point's y."""
        pts = self.curve_widget._points
        sel = min(self._selected, len(pts) - 1)
        pts[sel] = (pts[sel][0], value)
        self._refresh()

    def _on_point_selected(self, index: int) -> None:
        """The widget's selection change re-targets the In/Out spins."""
        self._selected = index
        self._refresh()

    def _apply_preset(self, name: str) -> None:
        """Replace the current channel's points with the preset (D-05).

        Presets are starting points, never locked: the applied points stay
        fully editable (draggable/deletable). The selection resets to the
        left endpoint; ``_refresh`` + preview fire afterwards.
        """
        self._channel_points[self._current_channel] = list(self.PRESETS[name])
        self.curve_widget._points = self._channel_points[self._current_channel]
        self._selected = 0
        self.curve_widget._selected = 0
        self._refresh()

    def _on_channel_clicked(self, button) -> None:
        """Load the clicked channel's points + histogram (D-06/D-08).

        Per-channel state is preserved in ``_channel_points`` (each channel
        edits an independent point set); the histogram switches to the
        matching precomputed array (never recomputed — D-08).
        """
        name = button.text()
        if name not in self._channel_points:
            return
        self._current_channel = name
        self.curve_widget._points = self._channel_points[name]
        self.curve_widget._histogram = self._histograms.get(name)
        self._selected = min(self._selected, len(self._channel_points[name]) - 1)
        self.curve_widget._selected = self._selected
        self.curve_widget.update()
        self._refresh()

    # ------------------------------------------- level picks (quick-261102-ifg)
    def _on_pick_mode_clicked(self, button) -> None:
        """Arm/disarm a dropper from its button (text -> mode map).

        Checking a dropper arms that mode; unchecking it (clicking the
        armed button again) disarms picking entirely. No refresh — nothing
        visible changes until a pick lands.
        """
        mode = self._PICK_MODE_BY_TEXT.get(button.text())
        self._pick_mode = mode if button.isChecked() else None

    def _force_rgb_master(self) -> None:
        """Switch to the RGB master channel — the ``_on_channel_clicked``
        body mirrored MINUS its trailing ``_refresh`` (the pick path fires
        exactly one). Picks always land on the master list regardless of
        the viewed channel (locked 'RGB master only').
        """
        if self._current_channel == "RGB":
            return
        self._current_channel = "RGB"
        self.curve_widget._points = self._channel_points["RGB"]
        self.curve_widget._histogram = self._histograms.get("RGB")
        self._selected = min(self._selected, len(self._channel_points["RGB"]) - 1)
        self.curve_widget._selected = self._selected
        self.channel_buttons["RGB"].setChecked(True)
        self.curve_widget.update()

    def _remove_pick_point(self, prev: int | None) -> None:
        """Drop the previous same-kind pick point so a re-pick MOVES the
        point (interior x only — the 0/255 endpoints are never removed;
        endpoint-x picks rewrite the endpoint values, which is benign).
        The pick owns its x: a user point at the same x was already
        last-wins overwritten by ``_add_point``.
        """
        if prev is None or prev in (0, 255):
            return
        pts = self.curve_widget._points
        for i, (px, _py) in enumerate(pts):
            if px == prev:
                del pts[i]
                break

    def _on_pick(self, px: int, py: int) -> None:
        """A thumbnail pick -> the interior master point (quick-261102-ifg).

        The picked value ``v = patch_level(self._page_image, px, py)`` is
        an INPUT level: black -> (v, 0), white -> (v, 255) — never a
        black/white row edit (those rows drive the endpoint OUTPUTS). The
        refuse-to-invert guard (the darktable precedent) is load-bearing:
        ``_refresh``'s endpoint cross-clamp never touches interior points,
        so a white pick at v <= the picked black (or a black pick at
        v >= the picked white) is REFUSED — no injection, no refresh.
        Endpoint-x collisions are benign and documented: v == 0 rewrites
        (0, 0) and v == 255 rewrites (255, 255) — the endpoint VALUES are
        unchanged. ONE ``_refresh()`` per accepted pick (the single
        preview driver; the rows resync themselves from the endpoints).
        """
        if self._page_image is None or self._pick_mode is None:
            return
        v = image_ops.patch_level(self._page_image, px, py)
        if self._pick_mode == "white":
            if self._picked_black_x is not None and v <= self._picked_black_x:
                return  # refuse to invert
            prev, y = self._picked_white_x, 255
        else:
            if self._picked_white_x is not None and v >= self._picked_white_x:
                return  # refuse to invert
            prev, y = self._picked_black_x, 0
        self._force_rgb_master()
        self._remove_pick_point(prev)
        self.curve_widget._add_point(v, y)
        if y == 0:
            self._picked_black_x = v
            self._picked_black_pos = (px, py)
        else:
            self._picked_white_x = v
            self._picked_white_pos = (px, py)
        self.pick_surface.set_marks(self._picked_black_pos, self._picked_white_pos)
        self._refresh()

    def _on_auto(self) -> None:
        """Auto levels: percentile (b, w) from the precomputed histogram.

        ``image_ops.auto_levels_points(self._histograms['RGB'], 0.005)``
        reads the ALREADY-COMPUTED D-08 array (never recomputed, never
        mutated) and enforces white >= black + 1 by construction — there
        is no refusal path. Both pick points are replaced and ONE
        ``_refresh()`` fires; the pick markers keep their positions (Auto
        derives from the histogram, not a page location).
        """
        hist = self._histograms.get("RGB")
        if hist is None:
            return
        b, w = image_ops.auto_levels_points(hist, clip=0.005)
        self._force_rgb_master()
        self._remove_pick_point(self._picked_black_x)
        self._remove_pick_point(self._picked_white_x)
        self.curve_widget._add_point(b, 0)
        self.curve_widget._add_point(w, 255)
        self._picked_black_x = b
        self._picked_white_x = w
        self.pick_surface.set_marks(self._picked_black_pos, self._picked_white_pos)
        self._refresh()

    # ---------------------------------------------------------------- driver
    def _refresh(self) -> None:
        """Sync every control from the curve — ONE guarded pass (D-02/D-03).

        Reads the current channel's points (the single source of truth),
        applies the white>black cross-clamp to the ENDPOINTS themselves
        (T-05-07: the mirror of the Levels clamp — black max = white−1,
        white min = black+1), syncs the black/white rows, back-maps gamma
        from the sampled output at input 128 (A3), re-targets the In/Out
        spins to the selected point (In range [prev_x+1, next_x−1], disabled
        for endpoints), then fires the composed preview through ``_preview``.
        ``_updating`` guards the clamp's own value adjustments from
        re-entering (the direct setValue links never recurse).
        """
        if self._updating:
            return
        self._updating = True
        try:
            # The widget is the single mutation surface; re-point the
            # channel dict at its list so the reference can never diverge.
            pts = self.curve_widget._points
            self._channel_points[self._current_channel] = pts
            # Cross-clamp on the curve state (the slider-side mirror):
            # black max = white−1 / white min = black+1 — endpoints can
            # never invert, so the preview can never receive an inverted map.
            black = max(0, min(254, pts[0][1]))
            white = max(1, min(255, pts[-1][1]))
            white = max(white, black + 1)
            black = min(black, white - 1)
            pts[0] = (0, black)
            pts[-1] = (255, white)

            # Black/white rows mirror the endpoints (spin min/max follow).
            self.white_slider.setMinimum(black + 1)
            self.white_spin.setMinimum(black + 1)
            self.black_slider.setMaximum(white - 1)
            self.black_spin.setMaximum(white - 1)
            self.black_spin.setValue(black)
            self.white_spin.setValue(white)

            # Gamma row: back-map from the sampled output at input 128
            # (display mirror only — the forward injection is suppressed).
            mid_out = self._sample_output(pts, 128)
            if 0 < mid_out < 255:
                raw = math.log(0.5) / math.log(mid_out / 255.0)
                if abs(raw - 1.0) < 0.01:
                    g = 1.00  # the diagonal back-maps to exactly 1.00 (A3)
                else:
                    g = round(raw, 2)
                if self.GAMMA_MIN <= g <= self.GAMMA_MAX:
                    self._gamma_syncing = True
                    try:
                        self.gamma_spin.setValue(g)
                    finally:
                        self._gamma_syncing = False

            # In/Out spins track the selected point (x-order preserved).
            sel = min(self._selected, len(pts) - 1)
            self.curve_widget._selected = sel
            x, y = pts[sel]
            if sel in (0, len(pts) - 1):
                self.in_spin.setEnabled(False)  # endpoints never move in x
                self.in_spin.setRange(x, x)
                self.in_spin.setValue(x)
            else:
                self.in_spin.setEnabled(True)
                self.in_spin.setRange(pts[sel - 1][0] + 1, pts[sel + 1][0] - 1)
                self.in_spin.setValue(x)
            self.out_spin.setValue(y)
            self.curve_widget.update()
        finally:
            self._updating = False
        self._preview()

    @staticmethod
    def _sample_output(points, x_in: int) -> float:
        """The curve's piecewise-linear output at ``x_in`` (A3 sampling).

        Always well-defined for any point set — the piecewise-linear
        interpolation makes gamma independent of whether an explicit (128,y)
        point exists.
        """
        xs = [p[0] for p in points]
        ys = [p[1] for p in points]
        return float(np.interp(x_in, xs, ys))

    def _preview(self) -> None:
        """The single preview driver: compose master→channel and fire.

        Only call site of ``preview_callback`` in this file — every control
        change funnels through ``_refresh`` into here (Task 3 gate). The
        composition is ``image_ops.curves_page`` (A1: per-channel LUTs
        applied after the master). No image, no callback -> no-op.
        """
        if self._page_image is None or self.preview_callback is None:
            return
        composed = image_ops.curves_page(
            self._page_image,
            self._channel_points["RGB"],
            {ch: self._channel_points[ch] for ch in ("R", "G", "B")},
        )
        self.preview_callback(composed)

    def _on_apply(self) -> None:
        """Store the collected curve state and accept (no mutation here)."""
        self.result_values = (
            list(self._channel_points["RGB"]),
            {ch: list(pts) for ch, pts in self._channel_points.items()},
        )
        self.accept()
