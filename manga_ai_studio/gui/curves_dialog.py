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

The level-pick row (quick-261102-ifg) rides the same single driver: a Pick
White / Pick Black click arms a fullscreen CROSSHAIR overlay straight away
(no intermediate dialog) while the canvas swaps to the ORIGINAL page —
picks always sample true pre-Curves values through the caller's
``original_level_callback`` (screen click -> full-res page pixel); the
injected interior point (and the Auto button's percentile points from the
precomputed histogram) fire ``_refresh`` exactly ONCE, snapping the canvas
back to the graded preview.

Grayscale prep (quick-261104-nar, locked D-4): the SAME
convert-to-grayscale toggle+mode (Luminance / R / G / B) the batch offers.
When on, the working image, the four histograms, the armed-pick frame and
every preview derive from the ONE-TIME gray-converted base (never
per-frame); the detached ORIGINAL base stays the undo/restore source, and
dropper calls pass the gray mode as a 3rd sampler argument so picks sample
the plane being graded. ``Apply`` also stores ``result_gray =
(enabled, mode)`` so what the user graded is exactly what the batch applies.
"""
from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import (
    QPoint,
    QPointF,
    QRectF,
    Qt,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QGuiApplication,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QRadioButton,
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
QComboBox {
    background: #2d2d33;
    border: 1px solid #3a3a42;
    border-radius: 2px;
    padding: 2px 8px;
    color: #e8e8ea;
}
QComboBox::drop-down { border: none; }
QCheckBox { color: #e8e8ea; }
QCheckBox::indicator {
    width: 14px;
    height: 14px;
    border: 1px solid #3a3a42;
    border-radius: 2px;
    background: #2d2d33;
}
QCheckBox::indicator:checked { background: #00d4ff; }
QRadioButton { color: #e8e8ea; }
QRadioButton::indicator {
    width: 14px;
    height: 14px;
    border: 1px solid #3a3a42;
    border-radius: 7px;
    background: #2d2d33;
}
QRadioButton::indicator:checked { background: #00d4ff; }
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


class _LevelPickOverlay(QWidget):
    """Fullscreen single-click level-pick overlay (quick-261102-ifg amd 2).

    The ``ScreenGrabOverlay`` discipline (ocr_grab.py) reduced to a point
    pick: a frameless, always-on-top translucent ``Qt.Tool`` window over
    one screen, CrossCursor, plain ``show()`` — NEVER a modal ``exec()``.
    Parenting to the (modal) dialog exempts it from the dialog's modality,
    so it can sit over the canvas. The 1/255-alpha hit-test fill makes
    every pixel clickable on Windows (per-pixel layered-window
    hit-testing); the screen stays fully readable — the canvas behind
    shows the ORIGINAL page (the dialog swaps the preview on arming). A
    left click emits :attr:`point_picked` with the GLOBAL position on
    RELEASE (press-aim, release-commit); Esc or right-click emits
    :attr:`cancelled`; both close. The overlay NEVER samples pixels —
    mapping and the original-value read live with the caller (T-QG-01).
    """

    point_picked = Signal(QPoint)
    cancelled = Signal()

    def __init__(self, screen, kind: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._kind = kind  # "white"/"black" — hint text only
        self._pressed_at: QPoint | None = None
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setGeometry(screen.geometry())

    # -------------------------------------------------------------- events
    def showEvent(self, event) -> None:  # noqa: N802 (Qt name)
        """Take focus the moment the overlay appears so Esc works."""
        self.activateWindow()
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        super().showEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt name)
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed_at = event.globalPosition().toPoint()
            event.accept()
            return
        if event.button() == Qt.MouseButton.RightButton:
            self._pressed_at = None
            self.cancelled.emit()
            self.close()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 (Qt name)
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self._pressed_at is not None
        ):
            self._pressed_at = None
            self.point_picked.emit(event.globalPosition().toPoint())
            self.close()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802 (Qt name)
        if event.key() == Qt.Key.Key_Escape:
            self._pressed_at = None
            self.cancelled.emit()
            self.close()
            event.accept()
            return
        super().keyPressEvent(event)

    # --------------------------------------------------------------- paint
    def paintEvent(self, event) -> None:  # noqa: N802 (Qt name)
        """The invisible hit-test anchor + a one-line hint chip on top.

        Palette tokens only (#0b0b0e chip / #e8e8ea text — the CurveWidget
        plot colors); the accent stays reserved for the curve + handles.
        """
        painter = QPainter(self)
        try:
            painter.fillRect(self.rect(), QColor(0, 0, 0, 1))
            word = "WHITE" if self._kind == "white" else "BLACK"
            text = f"Click the {word} point on the ORIGINAL page — Esc cancels"
            chip = QRectF(0, 24, self.width(), 30)
            painter.fillRect(chip, QColor(11, 11, 14, 220))
            painter.setPen(QColor("#e8e8ea"))
            painter.drawText(chip, Qt.AlignmentFlag.AlignCenter, text)
        finally:
            painter.end()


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

    The level-pick row (quick-261102-ifg) — Pick White / Pick Black droppers
    + Auto — follows the same law: each dropper arms the fullscreen
    crosshair overlay straight away (no intermediate dialog) and swaps the
    canvas preview to the ORIGINAL page, so picks are aimed and SAMPLED
    against true pre-Curves values (the caller's
    ``original_level_callback`` maps the screen click to a full-res page
    pixel); the sample and Auto's percentile points inject interior
    RGB-master points via ``CurveWidget._add_point`` (last-wins, re-picks
    move the point) and fire ``_refresh`` exactly ONCE — snapping the
    canvas back to the graded preview; the black/white ROW spins are
    endpoint OUTPUTS and are never driven by picks. Auto reads the
    precomputed D-08 histogram via ``image_ops.auto_levels_points``
    without ever recomputing it.

    Grayscale prep (quick-261104-nar, locked D-4): ``Convert to grayscale
    first`` + a Luminance/R/G/B mode combo. ``self._work_image`` is the
    single preview source (equals ``_page_image`` when off); toggling or
    changing the mode performs ONE ``image_ops.to_grayscale`` conversion +
    ONE histogram recompute + ONE ``_refresh`` (the single-driver law).
    Droppers pass the gray mode to the sampler as a 3rd argument when on;
    ``[Apply]`` additionally stores ``result_gray = (enabled, mode)``.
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

    def __init__(
        self,
        parent=None,
        page_image=None,
        preview_callback=None,
        original_level_callback=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Curves")
        self.setObjectName("curves_dialog")
        self.setModal(True)

        # The caller's detached pre-dialog image (restore/apply base). The
        # preview composes from this base only (Pitfall 2/9).
        self._page_image = page_image
        self.preview_callback = preview_callback
        # The dropper seam (261102-ifg amd 2): global screen click ->
        # ORIGINAL page level (int) or None off-page. Provided by the
        # MainWindow; picks sample true pre-Curves values, never the
        # graded preview.
        self._original_level_callback = original_level_callback
        self._updating = False
        # True while _refresh back-maps the gamma spin (display mirror) —
        # suppresses the forward gamma handler so a back-map never
        # re-injects the (128, y) point (A3: inject on user gamma edits).
        self._gamma_syncing = False
        self._selected = 0
        self._current_channel = "RGB"
        # Grayscale prep state (quick-261104-nar, locked D-4): the working
        # image is the single preview source — equals ``_page_image`` while
        # the toggle is off, the one-time gray conversion while on. The
        # detached base stays the undo/restore source, untouched.
        self._gray_enabled = False
        self._gray_mode = "luminance"
        self._work_image = page_image
        # Level-pick state (quick-261102-ifg): the last picked input values
        # (None until first pick) — the guard state + the readout source —
        # plus the armed dropper kind and its fullscreen overlay.
        self._picked_black_x: int | None = None
        self._picked_white_x: int | None = None
        self._pick_kind: str | None = None
        self._pick_overlay: _LevelPickOverlay | None = None
        # D-08: per-channel histograms computed ONCE at open from a detached
        # copy of the page image (Pitfall 2/5) — never recomputed while
        # editing (the gray toggle is the ONE recompute exception,
        # quick-261104-nar). Master = luminance, R/G/B = the plane (A7).
        self._histograms: dict[str, np.ndarray | None] = self._compute_histograms(
            page_image.copy() if page_image is not None else None
        )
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
        # quick-261104-nar: the gray-prep carrier + the batch-request flag
        # (consumed by _on_curves — setting both here keeps the dialog
        # self-contained; result_values' 2-tuple shape is untouched).
        self.result_gray: tuple[bool, str] = (False, "luminance")
        self.batch_requested = False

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

        # ---- level-pick row (quick-261102-ifg): droppers + Auto + readout
        # Each dropper arms the fullscreen crosshair overlay STRAIGHT AWAY
        # (no intermediate dialog — 261102-ifg amd 2) while the canvas
        # swaps to the ORIGINAL page; the sample rides
        # original_level_callback (screen click -> full-res ORIGINAL page
        # pixel). The small readout label shows the picked values; the
        # droppers need BOTH a page and the sampler callback, Auto the
        # precomputed RGB histogram. All ride the existing QSS blocks —
        # zero new QSS rules.
        pick_ready = page_image is not None and original_level_callback is not None
        self.pick_white_btn = QToolButton(self)
        self.pick_white_btn.setText("Pick White")
        self.pick_white_btn.setEnabled(pick_ready)
        self.pick_white_btn.setToolTip(
            "Sample the whitest point of the ORIGINAL page with the "
            "screen crosshair."
        )
        self.pick_black_btn = QToolButton(self)
        self.pick_black_btn.setText("Pick Black")
        self.pick_black_btn.setEnabled(pick_ready)
        self.pick_black_btn.setToolTip(
            "Sample the blackest point of the ORIGINAL page with the "
            "screen crosshair."
        )
        self.auto_btn = QPushButton("Auto", self)
        self.auto_btn.setToolTip(
            "Set both points automatically (0.5% percentile clip)."
        )
        self.auto_btn.setEnabled(self._histograms["RGB"] is not None)
        self.pick_readout = QLabel("B: —   W: —", self)
        self.pick_readout.setObjectName("helper_label")
        pick_row = QHBoxLayout()
        pick_row.addWidget(self.pick_white_btn)
        pick_row.addWidget(self.pick_black_btn)
        pick_row.addWidget(self.auto_btn)
        pick_row.addSpacing(12)
        pick_row.addWidget(self.pick_readout)
        pick_row.addStretch(1)
        root.addLayout(pick_row)

        # ---- grayscale-prep row (quick-261104-nar, locked D-4): the SAME
        # toggle+mode the batch options dialog offers. Toggling performs
        # ONE to_grayscale conversion of the working image + ONE histogram
        # recompute + ONE _refresh (the single-driver law); the detached
        # base is never converted in place. The mode combo is enabled iff
        # the checkbox is checked AND a page exists; the checkbox is
        # disabled without a page (nothing to convert).
        self.gray_check = QCheckBox("Convert to grayscale first", self)
        self.gray_check.setEnabled(page_image is not None)
        self.gray_check.setToolTip(
            "Grade a grayscale copy (one-time conversion). Luminance or a "
            "single channel — the stain-buster for recycled-paper scans."
        )
        self.gray_mode_combo = QComboBox(self)
        for label, mode in (
            ("Luminance", "luminance"),
            ("R", "R"),
            ("G", "G"),
            ("B", "B"),
        ):
            self.gray_mode_combo.addItem(label, mode)
        self.gray_mode_combo.setEnabled(False)  # unchecked at birth
        self.gray_mode_combo.setToolTip("The grayscale extraction mode.")
        gray_row = QHBoxLayout()
        gray_row.addWidget(self.gray_check)
        gray_row.addWidget(self.gray_mode_combo)
        gray_row.addStretch(1)
        root.addLayout(gray_row)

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

        # [Apply to All Pages…] [Cancel] [Apply] (Apply default, accent
        # border per the QSS). quick-261104-nar (locked D-1): the batch
        # entry lives INSIDE the Curves dialog — grade here, push
        # everywhere. NOT the default button (plain Apply keeps that).
        buttons = QHBoxLayout()
        self.apply_all_btn = QPushButton("Apply to All Pages\u2026", self)
        self.apply_all_btn.setToolTip(
            "Push this curve to many pages in batch (options, progress, "
            "cancel)."
        )
        self.apply_all_btn.clicked.connect(self._request_batch)
        self.cancel_btn = QPushButton("Cancel", self)
        self.cancel_btn.clicked.connect(self.reject)
        self.apply_btn = QPushButton("Apply", self)
        self.apply_btn.setDefault(True)
        self.apply_btn.clicked.connect(self._on_apply)
        buttons.addStretch(1)
        buttons.addWidget(self.apply_all_btn)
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

        # Level picks (quick-261102-ifg): each dropper arms the fullscreen
        # crosshair overlay (canvas -> ORIGINAL while armed); Auto derives
        # (b, w) from the precomputed RGB histogram. Only an accepted pick
        # or an Auto click fires _refresh, exactly once each; a close
        # while armed drops the overlay (no deferred work outlives the
        # dialog — the finished law).
        self.pick_white_btn.clicked.connect(
            lambda checked=False: self._arm_pick("white")
        )
        self.pick_black_btn.clicked.connect(
            lambda checked=False: self._arm_pick("black")
        )
        self.auto_btn.clicked.connect(self._on_auto)
        self.finished.connect(self._on_finished_end_pick)

        # Grayscale prep (quick-261104-nar): toggle/mode changes funnel
        # through the shared _apply_gray_state -> _refresh (ONE preview
        # fire each — the single-driver law).
        self.gray_check.toggled.connect(self._on_gray_toggled)
        self.gray_mode_combo.currentIndexChanged.connect(
            self._on_gray_mode_changed
        )

        # Apply the initial state once: clamps + preview with the defaults.
        self._refresh()

    # ------------------------------------------------------------ structure
    def _row(self, slider: QSlider, spin) -> QHBoxLayout:
        """A slider + spinbox row (spin right-aligned after a stretch)."""
        row = QHBoxLayout()
        row.addWidget(slider, 1)
        row.addWidget(spin)
        return row

    def _compute_histograms(
        self, src: np.ndarray | None
    ) -> dict[str, np.ndarray | None]:
        """Per-channel histograms from ``src`` (D-08 verbatim math).

        Master = the 0.299/0.587/0.114 float64 luminance, R/G/B = the
        plane (A7). Computed ONCE at open from a detached copy (the ctor)
        and ONCE per grayscale toggle (quick-261104-nar — the gray image
        is what the user grades, so its distribution is what Auto reads);
        never recomputed on control changes. ``src=None`` -> all-None
        (the bare-dialog contract).
        """
        hists: dict[str, np.ndarray | None] = {
            ch: None for ch in self.CHANNELS
        }
        if src is None:
            return hists
        lum = (
            0.299 * src[..., 0].astype(np.float64)
            + 0.587 * src[..., 1].astype(np.float64)
            + 0.114 * src[..., 2].astype(np.float64)
        )
        hists["RGB"] = np.histogram(lum, bins=256, range=(0, 256))[
            0
        ].astype(np.float64)
        for ch, idx in (("R", 0), ("G", 1), ("B", 2)):
            plane = src[..., idx].astype(np.float64)
            hists[ch] = np.histogram(plane, bins=256, range=(0, 256))[
                0
            ].astype(np.float64)
        return hists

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

    # --------------------------------------- grayscale prep (quick-261104-nar)
    def _sync_gray_row(self) -> None:
        """Mode combo enabled iff the toggle is checked AND a page exists."""
        self.gray_mode_combo.setEnabled(
            self._gray_enabled and self._page_image is not None
        )

    def _on_gray_toggled(self, on: bool) -> None:
        """The gray toggle: set state, resync the row, apply once."""
        self._gray_enabled = bool(on)
        self._sync_gray_row()
        self._apply_gray_state()

    def _on_gray_mode_changed(self, _index: int) -> None:
        """A mode change re-converts with the new mode (one apply)."""
        mode = self.gray_mode_combo.currentData()
        if mode in ("luminance", "R", "G", "B"):
            self._gray_mode = mode
        self._apply_gray_state()

    def _apply_gray_state(self) -> None:
        """The ONE gray apply: convert the working image ONCE (never
        per-frame), recompute all four histograms from it, point the curve
        widget at the recomputed current-channel histogram, then fire ONE
        ``_refresh`` (the single-driver law). No page -> preview-only no-op.
        """
        if self._page_image is not None:
            if self._gray_enabled:
                self._work_image = image_ops.to_grayscale(
                    self._page_image.copy(), self._gray_mode
                )
            else:
                self._work_image = self._page_image
            self._histograms = self._compute_histograms(
                self._work_image.copy()
            )
            self.curve_widget._histogram = self._histograms[
                self._current_channel
            ]
            self.curve_widget.update()
        self._refresh()

    # ------------------------------------------- level picks (quick-261102-ifg)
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

    def _arm_pick(self, kind: str) -> None:
        """Arm a dropper: straight to the crosshair, ORIGINAL on canvas.

        No intermediate dialog (the 261102-ifg amd-2 user report): the
        fullscreen overlay appears immediately with a crosshair, and the
        canvas behind swaps to the ORIGINAL pre-Curves page — what the
        user SEES and what the sampler READS agree, so re-picking refines
        against stable values instead of chasing the graded preview. The
        graded preview snaps back via ``_refresh`` on pick, miss, refuse,
        or cancel.
        """
        if self._page_image is None or self._original_level_callback is None:
            return
        if self._pick_overlay is not None:
            return  # already armed — the overlay owns the screen
        self._pick_kind = kind
        screen = self.screen() or QGuiApplication.primaryScreen()
        self._pick_overlay = _LevelPickOverlay(screen, kind, self)
        self._pick_overlay.point_picked.connect(self._on_overlay_picked)
        self._pick_overlay.cancelled.connect(self._on_overlay_cancelled)
        self._pick_overlay.show()
        # ONE refresh: _preview sees the armed state and sends the
        # ORIGINAL base (the single-driver law holds — arming adds no
        # second preview_callback site).
        self._refresh()

    def _close_pick_overlay(self) -> None:
        """Drop the overlay (idempotent); callers clear ``_pick_kind``."""
        overlay = self._pick_overlay
        self._pick_overlay = None
        if overlay is not None:
            overlay.close()
            overlay.deleteLater()

    def _on_overlay_picked(self, global_pos) -> None:
        """A click landed: sample the ORIGINAL page, inject, restore.

        The sampler (``_original_level_callback``) maps the global click
        to a full-res page pixel on the ORIGINAL image and returns its
        level; None means the click missed the page — the graded preview
        is restored and the pick stays armed-free with no state change.
        A refused (inverting) sample also restores the preview — the
        canvas never stays stuck on the original.
        """
        kind = self._pick_kind
        self._pick_kind = None
        self._close_pick_overlay()
        if kind is None or self._original_level_callback is None:
            self._refresh()
            return
        # quick-261104-nar (locked D-4): gray ON -> the mode rides as a 3rd
        # sampler argument so the pick samples the PLANE being graded; OFF
        # -> the legacy 2-arg form (existing sampler stubs keep working).
        if self._gray_enabled:
            v = self._original_level_callback(
                global_pos.x(), global_pos.y(), self._gray_mode
            )
        else:
            v = self._original_level_callback(global_pos.x(), global_pos.y())
        if v is None:
            self._refresh()  # missed the page — graded preview back, no state
            return
        if not self._apply_level_pick(kind, v):
            self._refresh()  # refused — still restore the graded preview

    def _on_overlay_cancelled(self) -> None:
        """Esc / right-click: no state change, graded preview back."""
        self._pick_kind = None
        self._close_pick_overlay()
        self._refresh()

    def _on_finished_end_pick(self) -> None:
        """The finished law: no deferred work outlives the dialog — a
        close while armed just drops the overlay (the MainWindow's
        Cancel/Apply paths restore the canvas themselves)."""
        self._pick_kind = None
        self._close_pick_overlay()

    def _apply_level_pick(self, kind: str, v: int) -> bool:
        """The picked value is an INPUT level: black -> (v, 0), white ->
        (v, 255) — never a black/white row edit (those rows drive the
        endpoint OUTPUTS). The refuse-to-invert guard (the darktable
        precedent) is load-bearing: ``_refresh``'s endpoint cross-clamp
        never touches interior points, so a white pick at v <= the picked
        black (or a black pick at v >= the picked white) is REFUSED — no
        injection, no refresh. Endpoint-x collisions are benign and
        documented: v == 0 rewrites (0, 0) and v == 255 rewrites
        (255, 255) — the endpoint VALUES are unchanged. ONE ``_refresh()``
        per accepted pick (the single preview driver; the rows resync
        themselves from the endpoints). Returns whether the pick was
        accepted (callers restore the graded preview on refusal).
        """
        if kind == "white":
            if self._picked_black_x is not None and v <= self._picked_black_x:
                return False  # refuse to invert
            prev, y = self._picked_white_x, 255
        else:
            if self._picked_white_x is not None and v >= self._picked_white_x:
                return False  # refuse to invert
            prev, y = self._picked_black_x, 0
        self._force_rgb_master()
        self._remove_pick_point(prev)
        self.curve_widget._add_point(v, y)
        if y == 0:
            self._picked_black_x = v
        else:
            self._picked_white_x = v
        self._update_pick_readout()
        self._refresh()
        return True

    def _update_pick_readout(self) -> None:
        """Sync the 'B: … W: …' helper label from the picked values."""
        b = "—" if self._picked_black_x is None else str(self._picked_black_x)
        w = "—" if self._picked_white_x is None else str(self._picked_white_x)
        self.pick_readout.setText(f"B: {b}   W: {w}")

    def _on_auto(self) -> None:
        """Auto levels: percentile (b, w) from the precomputed histogram.

        ``image_ops.auto_levels_points(self._histograms['RGB'], 0.005)``
        reads the ALREADY-COMPUTED D-08 array (never recomputed, never
        mutated) and enforces white >= black + 1 by construction — there
        is no refusal path. Both pick points are replaced, the readout
        updates, and ONE ``_refresh()`` fires.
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
        self._update_pick_readout()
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

        quick-261104-nar: BOTH branches read ``self._work_image`` — the
        one-time gray-converted base when the gray toggle is on (locked
        D-4: the preview derives from the gray image, never a per-frame
        conversion), the detached base otherwise. While a dropper is armed
        (quick-261102-ifg amd 2) the frame is that same working image
        UN-composed: picks are aimed and sampled against what the user is
        grading (gray base when gray is on). Any refresh while armed
        re-sends it; the pick, miss, refusal, or cancel closes the overlay
        first, so the next refresh snaps the canvas back to the graded
        preview.
        """
        if self._page_image is None or self.preview_callback is None:
            return
        src = self._work_image if self._work_image is not None else self._page_image
        if self._pick_overlay is not None:
            # Armed: the frame is the working base, un-composed (above).
            frame = src.copy()
        else:
            frame = image_ops.curves_page(
                src,
                self._channel_points["RGB"],
                {ch: self._channel_points[ch] for ch in ("R", "G", "B")},
            )
        self.preview_callback(frame)

    def _on_apply(self) -> None:
        """Store the collected curve state and accept (no mutation here)."""
        self.result_values = (
            list(self._channel_points["RGB"]),
            {ch: list(pts) for ch, pts in self._channel_points.items()},
        )
        # quick-261104-nar: the gray-prep carrier rides beside the payload
        # (additive — result_values' 2-tuple shape is untouched).
        self.result_gray = (self._gray_enabled, self._gray_mode)
        self.accept()

    def _request_batch(self) -> None:
        """Apply to All Pages… (quick-261104-nar, locked D-1): store the
        SAME payload Apply stores (curve points + result_gray), flag
        ``batch_requested`` and accept — the MainWindow then opens the
        options dialog and dispatches the batch. The canvas restore +
        NO single-page apply happen on the MainWindow side; a rejected
        options dialog applies nothing."""
        self.result_values = (
            list(self._channel_points["RGB"]),
            {ch: list(pts) for ch, pts in self._channel_points.items()},
        )
        self.result_gray = (self._gray_enabled, self._gray_mode)
        self.batch_requested = True
        self.accept()


class _BatchLevelOptionsDialog(QDialog):
    """Options collector for Apply to All Pages… (quick-261104-nar).

    Locked D-2/D-3: the scope radio ("All pages (N)" default vs "Selected
    pages only", disabled when the file-table selection is empty), the
    "Skip likely color pages" checkbox (default ON), and the "Convert to
    grayscale first" checkbox with its Luminance/R/G/B mode combo (default
    ON iff the current page is color — computed by the caller with
    ``image_ops.is_likely_color`` — else the remembered choice read from
    QSettings by the MainWindow). ``op_noun`` ("curve" default) names the
    op in the scope label / gray tooltip / objectName so the Denoise and
    Sharpen batch tails reuse this ONE collector with correct copy.

    PURE COLLECTOR (the LoadTranslationsDialog precedent): OK stores
    ``result_values = {"scope": "all"|"selected", "skip_color": bool,
    "gray_enabled": bool, "gray_mode": "luminance"|"R"|"G"|"B"}`` and
    accepts; Cancel/reject stores NOTHING (``result_values`` stays None).
    The MainWindow persists the remembered keys AFTER accept; the scope is
    transient and never persisted. Rides the canonical ``_DIALOG_QSS``
    chrome verbatim (Curves is the canonical dark template — zero QSS
    duplication); no timers, no deferred work.
    """

    _MODES = (("Luminance", "luminance"), ("R", "R"), ("G", "G"), ("B", "B"))

    def __init__(
        self,
        parent,
        total_pages: int,
        selected_count: int,
        current_page_is_color: bool,
        remembered: dict | None = None,
        op_noun: str = "curve",
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Apply to All Pages")
        self.setObjectName(f"{op_noun}_batch_options")
        self.setModal(True)

        remembered = dict(remembered or {})
        skip_default = bool(remembered.get("skip_color", True))
        gray_default = bool(current_page_is_color) or bool(
            remembered.get("gray_enabled", False)
        )
        mode_default = remembered.get("gray_mode", "luminance")
        if mode_default not in ("luminance", "R", "G", "B"):
            mode_default = "luminance"
        self.result_values: dict | None = None

        base_font = QFont(self.font())
        base_font.setPixelSize(14)
        self.setFont(base_font)

        root = QVBoxLayout(self)
        root.setSpacing(8)

        # ---- scope (locked D-2) ------------------------------------------
        scope_label = QLabel(f"Apply the {op_noun} to:", self)
        scope_label.setObjectName("helper_label")
        root.addWidget(scope_label)
        self.all_radio = QRadioButton(f"All pages ({total_pages})", self)
        self.all_radio.setChecked(True)
        self.selected_radio = QRadioButton("Selected pages only", self)
        self.selected_radio.setEnabled(selected_count > 0)
        self.scope_group = QButtonGroup(self)
        self.scope_group.setExclusive(True)
        self.scope_group.addButton(self.all_radio)
        self.scope_group.addButton(self.selected_radio)
        root.addWidget(self.all_radio)
        root.addWidget(self.selected_radio)

        # ---- skip-color (locked D-2) -------------------------------------
        self.skip_color_check = QCheckBox("Skip likely color pages", self)
        self.skip_color_check.setChecked(skip_default)
        self.skip_color_check.setToolTip(
            "Auto-detect color covers/inserts (channel-spread heuristic) "
            "and leave them ungraded."
        )
        root.addWidget(self.skip_color_check)

        # ---- grayscale prep (locked D-3) ---------------------------------
        self.gray_check = QCheckBox("Convert to grayscale first", self)
        self.gray_check.setChecked(gray_default)
        self.gray_check.setToolTip(
            f"Grayscale every page BEFORE the {op_noun} (8-bit; Luminance "
            "or a single channel — the stain-buster)."
        )
        self.gray_mode_combo = QComboBox(self)
        for label, mode in self._MODES:
            self.gray_mode_combo.addItem(label, mode)
        for i, (_label, mode) in enumerate(self._MODES):
            if mode == mode_default:
                self.gray_mode_combo.setCurrentIndex(i)
                break
        self.gray_mode_combo.setEnabled(gray_default)
        gray_row = QHBoxLayout()
        gray_row.addWidget(self.gray_check)
        gray_row.addWidget(self.gray_mode_combo)
        gray_row.addStretch(1)
        root.addLayout(gray_row)

        # ---- buttons ------------------------------------------------------
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.cancel_btn = QPushButton("Cancel", self)
        self.cancel_btn.clicked.connect(self.reject)
        self.ok_btn = QPushButton("OK", self)
        self.ok_btn.setDefault(True)
        self.ok_btn.clicked.connect(self._on_ok)
        buttons.addWidget(self.cancel_btn)
        buttons.addWidget(self.ok_btn)
        root.addLayout(buttons)

        self.setStyleSheet(_DIALOG_QSS)

        self.gray_check.toggled.connect(self.gray_mode_combo.setEnabled)

    def _on_ok(self) -> None:
        """Store the collected choices and accept (the pure-collector OK)."""
        self.result_values = {
            "scope": "selected" if self.selected_radio.isChecked() else "all",
            "skip_color": self.skip_color_check.isChecked(),
            "gray_enabled": self.gray_check.isChecked(),
            "gray_mode": self.gray_mode_combo.currentData(),
        }
        self.accept()
