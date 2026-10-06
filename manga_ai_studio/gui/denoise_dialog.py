"""DenoiseDialog — the global Denoise tool's collector (quick-260927-gde).

A clone of ``gui/curves_dialog.py``'s collector discipline (plan 06-05):
modal, pure collector — it NEVER mutates models, pushes no undo, and holds
the caller's detached pre-dialog image as the preview base. The full-res
compute happens ONLY in the caller's ``transform_fn`` on Apply.

Divergence from Curves (quick-260929-ur9 D-2): fastNlMeans is seconds-scale
at full page size, so the preview is a **1:1 loupe** — a fixed 480x360 pane
showing a NATIVE-resolution crop (crop = pane size in page pixels,
letterboxed when the pane exceeds the page), initialized to the page
center. The user drags the image to pan: origin moves opposite the drag
delta, clamped to the page bounds, and every settled position restarts the
SAME single-shot ~300 ms debounce ``QTimer`` (renders happen only on
settle — never mid-drag). Each render runs ASYNC on the pooled
``gui/worker_thread.Worker`` (module-level ``_denoise_crop`` — numpy/PIL
only, the worker-body law) with latest-wins coalescing: a generation
counter is bumped per kick on the GUI thread and only the newest
generation's result is delivered; finishing the dialog bumps the
generation too (the M-1 orphan-render pin extended to async), so nothing
stale ever lands after close. ``_deliver_loupe_frame`` letterboxes the
denoised crop into a (360, 480, 3) uint8 canvas padded (35, 35, 40) — the
dialog chrome — and hands ONE frame to both consumers: the pane pixmap and
the ``preview_callback`` (GUI thread only).

The result carrier is ``result_values`` (the load-bearing name — ``result``
shadows ``QDialog.result()``, STATE.md:265) as
``(strength, color_strength, template_window, search_window)`` — the exact
positional contract the caller splats into ``denoise_page``.
"""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import QPoint, QRectF, Qt, QThreadPool, QTimer
from PySide6.QtGui import (
    QColor,
    QFont,
    QImage,
    QPainter,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from manga_ai_studio.core import image_ops
from manga_ai_studio.gui.worker_thread import Worker

# D-12: the 14px Body typography QSS (CurvesDialog verbatim discipline).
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
QPushButton {
    background: #2d2d33;
    border: 1px solid #3a3a42;
    border-radius: 2px;
    padding: 4px 12px;
    color: #e8e8ea;
}
QPushButton:hover { background: #34343c; }
QPushButton:default { border: 1px solid #00d4ff; }
"""

# The 1:1 loupe pane (quick-260929-ur9 D-2): fixed size, deterministic in
# headless tests — no layout dependence.
_LOUPE_PANE_W = 480
_LOUPE_PANE_H = 360
_PREVIEW_DEBOUNCE_MS = 300

# The orientation minimap (quick-261005-jg0 D-1): whole-page thumbnail fit
# within these bounds — aspect-preserving, never upscaled.
_MINIMAP_MAX_W = 200
_MINIMAP_MAX_H = 280

# The letterbox pad — the dialog chrome color (#232328).
_PAD_RGB = (35, 35, 40)


class _LoupePane(QLabel):
    """The fixed-size 1:1 preview pane — mouse DRAG only, no render logic.

    The pane never starts renders and never touches the debounce timer: it
    reports cumulative drag deltas to the dialog's ``on_pan`` callback,
    which owns the origin state and the debounce. ``set_frame`` converts
    the (H, W, 3) uint8 frame via ``QImage(...).copy()`` — the ``.copy()``
    DETACHES the pixels from the numpy buffer so the pixmap owns its memory
    past the ndarray's lifetime (the Qt-boundary law).
    """

    def __init__(self, on_pan, parent=None) -> None:
        super().__init__(parent)
        self._on_pan = on_pan
        self.setFixedSize(_LOUPE_PANE_W, _LOUPE_PANE_H)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self._press_pos: QPoint | None = None
        self._drag_origin: tuple[int, int] | None = None

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self._press_pos = event.position().toPoint()
        self._drag_origin = self._on_pan("origin")
        self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event) -> None:
        if self._press_pos is None:
            return
        delta = event.position().toPoint() - self._press_pos
        self._on_pan(int(delta.x()), int(delta.y()))

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self._press_pos = None
        self._drag_origin = None
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def set_frame(self, frame: np.ndarray) -> None:
        """Paint a (H, W, 3) uint8 frame — the QImage .copy() is the
        Qt-boundary detach."""
        h, w = frame.shape[:2]
        img = QImage(frame.data, w, h, w * 3, QImage.Format.Format_RGB888)
        self.setPixmap(QPixmap.fromImage(img.copy()))


class _Minimap(QLabel):
    """The orientation minimap (quick-261005-jg0 D-1) — reports, never
    renders (the ``_LoupePane`` split, mirrored).

    Holds NO dialog state, NO timer, and never starts a render: ``set_page``
    builds the STATIC whole-page thumbnail ONCE (a fit-scale downscale of
    the unedited base, never upscaled); ``set_region`` stores the tuple it
    is told and repaints; mouse press/move(while pressed)/release report
    ``on_locate(px, py)`` in PAGE coordinates (widget pos / scale). The
    dialog owns the origin state and the debounce. The stored scale is the
    single source for both the rect map and the inverse click map.
    """

    def __init__(self, on_locate, parent=None) -> None:
        super().__init__(parent)
        self._on_locate = on_locate
        self._page_pixmap: QPixmap | None = None
        self._scale: float = 1.0
        self._region: tuple[int, int, int, int] | None = None
        self._pressed = False
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_page(self, page: np.ndarray) -> None:
        """Build the static thumbnail ONCE from the unedited base page:
        ``scale = min(mw/pw, mh/ph, 1.0)`` (cap 1.0 — never upscale). The
        ``QImage(...).copy()`` is the Qt-boundary detach (pixmap owns its
        pixels past the ndarray's lifetime)."""
        ph, pw = page.shape[:2]
        scale = min(
            _MINIMAP_MAX_W / pw, _MINIMAP_MAX_H / ph, 1.0
        )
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

    def _rect_for(self, x: float, y: float, cw: float, ch: float) -> tuple[
        float, float, float, float
    ]:
        """The region rect in thumbnail coordinates: region x scale,
        clamped into the thumbnail bounds — pure math, directly assertable
        headless."""
        if self._page_pixmap is None:
            return (0.0, 0.0, 0.0, 0.0)
        tw, th = self._page_pixmap.width(), self._page_pixmap.height()
        rx = min(max(x * self._scale, 0.0), float(tw))
        ry = min(max(y * self._scale, 0.0), float(th))
        rw = min(max(cw * self._scale, 0.0), float(tw) - rx)
        rh = min(max(ch * self._scale, 0.0), float(th) - ry)
        return (rx, ry, rw, rh)

    def set_region(self, x: int, y: int, cw: int, ch: int) -> None:
        """Store the region tuple (test-visible) and repaint — the ONLY
        trigger for a repaint besides the page itself."""
        self._region = (x, y, cw, ch)
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        if self._page_pixmap is not None:
            painter.drawPixmap(0, 0, self._page_pixmap)
        if self._region is not None:
            rx, ry, rw, rh = self._rect_for(*self._region)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            pen = QPen(QColor("#00d4ff"))  # the QSS accent — zero new palette colors
            pen.setWidth(2)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(QRectF(rx, ry, rw, rh))
        painter.end()

    def _page_pos(self, event) -> tuple[int, int]:
        """Inverse map: widget pos / scale -> PAGE coordinates, clamped to
        the page's last pixel (the widget may be smaller than the page at
        scale 1.0 on tiny pages)."""
        px = int(event.position().x() / self._scale)
        py = int(event.position().y() / self._scale)
        if self._page_pixmap is not None:
            pw = int(round(self._page_pixmap.width() / self._scale))
            ph = int(round(self._page_pixmap.height() / self._scale))
            px = min(max(px, 0), pw - 1)
            py = min(max(py, 0), ph - 1)
        return (px, py)

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self._pressed = True
        self._on_locate(*self._page_pos(event))

    def mouseMoveEvent(self, event) -> None:
        if not self._pressed:
            return
        self._on_locate(*self._page_pos(event))

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self._pressed = False


def _denoise_crop(
    crop: np.ndarray,
    strength: int,
    color_strength: int,
    template_window: int,
    search_window: int,
) -> np.ndarray:
    """The worker task fn (module-level — runs on a QThreadPool thread).

    numpy/PIL only — no Qt objects in a worker body (the T-01-07 law).
    ``denoise_page`` returns a NEW array and never mutates its input.
    """
    return image_ops.denoise_page(
        crop, strength, color_strength, template_window, search_window
    )


class DenoiseDialog(QDialog):
    """The modal fastNlMeans parameter collector (D-4 full surface).

    Strength (h) and Color strength (h_color) span 0..30 default 10; the
    Template window spans 3..15 odd default 7; the Search window spans
    5..35 odd default 21 — the cost axis, its tooltip says so. The preview
    is the 1:1 drag-pan loupe (class docstring). Apply stores
    ``result_values`` and accepts; the caller owns ALL image work.
    """

    def __init__(self, parent=None, page_image=None, preview_callback=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Denoise")
        self.setObjectName("denoise_dialog")
        self.setModal(True)

        # The caller's detached pre-dialog image (the preview base — never
        # mutated; Pitfall 2/9). CurvesDialog verbatim. quick-260929-ur9:
        # held at FULL resolution — the loupe crops it per render.
        self._page_image = page_image
        self.preview_callback = preview_callback
        # FULL resolution, held unmutated — the loupe crops it per render.
        self._preview_base: np.ndarray | None = None
        if page_image is not None:
            self._preview_base = page_image
        # Latest-wins state: bumped per kick (and on finish — M-1 async);
        # only the newest generation's result is ever delivered.
        self._preview_gen = 0
        self._live_workers: set = set()
        # The orientation minimap (quick-261005-jg0 D-1): built BEFORE the
        # layout so a held page can seed it — the thumbnail is a STATIC
        # downscale of the unedited base; only the rect ever moves. With no
        # page it stays page-less and locate no-ops (bare-ctor lawful).
        self.minimap = _Minimap(self._minimap_locate, self)
        if self._preview_base is not None:
            self.minimap.set_page(self._preview_base)
        # The loupe origin (top-left of the visible crop, page pixels).
        # _pan_by clamps it; starts centered (or (0, 0) without a page).
        if page_image is not None:
            ph, pw = page_image.shape[:2]
            cw, ch = _LOUPE_PANE_W, _LOUPE_PANE_H
            ox = max(0, (pw - cw) // 2) if pw > cw else 0
            oy = max(0, (ph - ch) // 2) if ph > ch else 0
            self._loupe_origin = (ox, oy)
        else:
            self._loupe_origin = (0, 0)
        # Single-shot debounce timer: restarted by every spin change AND by
        # every pan drag; fires ONE preview render when the user pauses
        # (RESEARCH §3 — settled position ⇒ one render, never mid-drag).
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(_PREVIEW_DEBOUNCE_MS)
        self._preview_timer.timeout.connect(self._render_preview_now)
        # M-1 (260927-gde review), extended to async (quick-260929-ur9):
        # this wrapper OUTLIVES exec() (parented to MainWindow), so an armed
        # debounce timer OR an in-flight worker at accept/reject time would
        # deliver an orphan loupe frame after close — painting a stale frame
        # over the just-applied full-res result (or the restored base on
        # Cancel). finished covers BOTH closing paths (accept() and
        # reject()/close()). Keep the verbatim timer stop AND bump the
        # generation so any in-flight worker's result is dropped on arrival.
        self.finished.connect(self._preview_timer.stop)
        self.finished.connect(self._invalidate_pending_renders)

        # D-12: 14px Body base font from birth (A4 — assert pixelSize).
        base_font = QFont(self.font())
        base_font.setPixelSize(14)
        self.setFont(base_font)

        root = QVBoxLayout(self)
        root.setSpacing(8)

        # ---- the orientation minimap + the 1:1 loupe pane (D-2) -----------
        # The minimap sits in its own row ABOVE the pane.
        root.addWidget(self.minimap, 0, Qt.AlignmentFlag.AlignHCenter)
        self.loupe_pane = _LoupePane(self._on_pan_message, self)
        root.addWidget(self.loupe_pane, 0, Qt.AlignmentFlag.AlignHCenter)

        # ---- the four fastNlMeans rows (D-4) -----------------------------
        form = QFormLayout()
        form.setVerticalSpacing(6)

        self.strength_spin = QSpinBox(self)
        self.strength_spin.setRange(0, 30)
        self.strength_spin.setValue(10)
        self.strength_spin.setToolTip(
            "Denoise strength (fastNlMeans h). Higher removes more noise"
            " but can smear detail. Default 10."
        )
        form.addRow("Strength:", self.strength_spin)

        self.color_strength_spin = QSpinBox(self)
        self.color_strength_spin.setRange(0, 30)
        self.color_strength_spin.setValue(10)
        self.color_strength_spin.setToolTip(
            "Color denoise strength (fastNlMeans h_color). Higher removes"
            " more color noise. Default 10."
        )
        form.addRow("Color strength:", self.color_strength_spin)

        self.template_window_spin = QSpinBox(self)
        self.template_window_spin.setRange(3, 15)
        self.template_window_spin.setValue(7)
        self.template_window_spin.setToolTip(
            "Template patch size in px (odd) used to compute weights."
            " Default 7."
        )
        form.addRow("Template window:", self.template_window_spin)

        self.search_window_spin = QSpinBox(self)
        self.search_window_spin.setRange(5, 35)
        self.search_window_spin.setValue(21)
        self.search_window_spin.setToolTip(
            "Search window size in px (odd) used to compute the weighted"
            " average. Default 21. WARNING: the performance axis —"
            " raising this sharply increases denoise time."
        )
        form.addRow("Search window:", self.search_window_spin)
        root.addLayout(form)

        self.preview_note = QLabel("Preview 1:1 — drag to pan", self)
        self.preview_note.setObjectName("helper_label")
        root.addWidget(self.preview_note)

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
        # Every spin change RESTARTS the single-shot debounce timer — the
        # slots carry ZERO preview work (no seconds-scale math on a spintick).
        for spin in (
            self.strength_spin,
            self.color_strength_spin,
            self.template_window_spin,
            self.search_window_spin,
        ):
            spin.valueChanged.connect(self._on_parameter_changed)

        # Result carrier (read by the MainWindow after exec() == Accepted).
        # Initialized to the boot defaults so a never-touched Apply is legal.
        self.result_values: tuple[int, int, int, int] = (
            self.strength_spin.value(),
            self.color_strength_spin.value(),
            self.template_window_spin.value(),
            self.search_window_spin.value(),
        )

        # The initial preview frame (debounced like every other render).
        self._on_parameter_changed()

    # ------------------------------------------------------------- loupe ui
    def _on_pan_message(self, *msg) -> tuple[int, int] | None:
        """The pane's single pan channel: ``("origin",)`` queries the drag
        anchor origin; ``(dx, dy)`` applies a cumulative drag delta."""
        if len(msg) == 1 and msg[0] == "origin":
            return self._loupe_origin
        assert len(msg) == 2, "pan messages are ('origin',) or (dx, dy)"
        self._pan_by(int(msg[0]), int(msg[1]))
        return None

    def _minimap_locate(self, px: int, py: int) -> None:
        """The minimap's single locate channel (quick-261005-jg0 D-1): a
        click/drag on the thumbnail CENTERS the region on the page point —
        origin = clamp(center − crop/2) per axis (the ``_pan_by`` clamp
        form) — then restarts the SAME debounce timer, so minimap motion
        rides the identical clamp + debounce + async latest-wins path as
        pane dragging. No-op without a page."""
        if self._preview_base is None:
            return
        ph, pw = self._preview_base.shape[:2]
        cw = min(_LOUPE_PANE_W, pw)
        ch = min(_LOUPE_PANE_H, ph)
        max_x = max(0, pw - cw)
        max_y = max(0, ph - ch)
        nx = min(max(px - cw // 2, 0), max_x)
        ny = min(max(py - ch // 2, 0), max_y)
        if (nx, ny) == self._loupe_origin:
            return  # same origin: no state change, no re-render kick
        self._loupe_origin = (nx, ny)
        self._on_parameter_changed()

    def _sync_minimap(self) -> None:
        """The ONE rect-sync choke point: mirror ``_crop_region()`` into the
        minimap. Called from ``_on_parameter_changed`` — every mover (pane
        drag, minimap click/drag, zoom, pane preset, and the construction-
        time initial call) funnels through there, so the rect can never
        desync from the region math."""
        if self.minimap._page_pixmap is not None:
            self.minimap.set_region(*self._crop_region())

    def _crop_region(self) -> tuple[int, int, int, int]:
        """The visible crop window (x, y, cw, ch) in page pixels: the crop
        is min(pane, page) per axis (1:1 — never scaled), and the origin is
        clamped to [0, page − crop] (also degenerates to (0, 0) when the
        pane fully covers the page)."""
        if self._preview_base is None:
            return (0, 0, 0, 0)
        ph, pw = self._preview_base.shape[:2]
        cw = min(_LOUPE_PANE_W, pw)
        ch = min(_LOUPE_PANE_H, ph)
        max_x = max(0, pw - cw)
        max_y = max(0, ph - ch)
        ox = min(max(0, self._loupe_origin[0]), max_x)
        oy = min(max(0, self._loupe_origin[1]), max_y)
        return (ox, oy, cw, ch)

    def _pan_by(self, dx: int, dy: int) -> None:
        """Pan the visible region OPPOSITE the drag delta, clamped to the
        page bounds, then restart the SAME debounce timer — the settled
        position fires one render; nothing renders mid-drag."""
        if self._preview_base is None:
            return
        ph, pw = self._preview_base.shape[:2]
        cw = min(_LOUPE_PANE_W, pw)
        ch = min(_LOUPE_PANE_H, ph)
        max_x = max(0, pw - cw)
        max_y = max(0, ph - ch)
        nx = min(max(self._loupe_origin[0] - dx, 0), max_x)
        ny = min(max(self._loupe_origin[1] - dy, 0), max_y)
        if (nx, ny) == self._loupe_origin:
            return  # the pan hit an edge and did not move: no re-render
        self._loupe_origin = (nx, ny)
        self._on_parameter_changed()

    # ------------------------------------------------------------- preview
    def _on_parameter_changed(self) -> None:
        """Any spin change or settled pan: restart the debounce timer.
        NOTHING else — the render happens only when the user pauses
        (RESEARCH §3). The minimap rect mirrors the region here too: this
        is the single sync choke point every mover funnels through."""
        self._preview_timer.start()
        self._sync_minimap()

    def _invalidate_pending_renders(self) -> None:
        """M-1 async: finishing the dialog bumps the generation so any
        in-flight worker's result is dropped on delivery (the dialog may
        outlive exec(), parented to MainWindow)."""
        self._preview_gen += 1

    def _render_preview_now(self) -> None:
        """The single preview driver — now an ASYNC KICK (quick-260929-ur9
        D-2): crop the visible window DETACHED, bump the generation, and
        start a pooled ``Worker`` on the global QThreadPool. Delivery is
        latest-wins via ``_deliver_loupe_frame``; a failed preview is
        dropped silently (it must never crash the dialog).

        No image, no callback -> no-op (CurvesDialog._preview verbatim
        discipline). GUI thread only ever touches gen/origin/state — no
        locks.
        """
        if self._preview_base is None or self.preview_callback is None:
            return
        self._preview_gen += 1
        gen = self._preview_gen
        x, y, cw, ch = self._crop_region()
        # The crop crosses to the worker DETACHED — never a view into the
        # held page (the .copy() thread-boundary law).
        crop = self._preview_base[y : y + ch, x : x + cw].copy()
        worker = Worker(
            _denoise_crop,
            crop,
            self.strength_spin.value(),
            self.color_strength_spin.value(),
            self.template_window_spin.value(),
            self.search_window_spin.value(),
            no_progress_callback=True,
        )
        worker.signals.result.connect(
            lambda frame, gen=gen: self._deliver_loupe_frame(frame, gen)
        )
        # A failed preview must never crash the dialog: drop it silently.
        worker.signals.error.connect(lambda _err: None)
        worker.signals.finished.connect(
            lambda *_: self._live_workers.discard(worker)
        )
        self._live_workers.add(worker)
        QThreadPool.globalInstance().start(worker)

    def _deliver_loupe_frame(self, frame: np.ndarray, gen: int) -> None:
        """The ONE delivery site (GUI thread — WorkerSignals lives on the
        main thread, so pool-thread emissions queue here): stale
        generations are dropped (latest-wins), the denoised crop is
        letterboxed into the pane-size canvas, and ONE frame goes to BOTH
        consumers — the pane pixmap and the ``preview_callback``."""
        if gen != self._preview_gen or self.preview_callback is None:
            return
        canvas = np.full(
            (_LOUPE_PANE_H, _LOUPE_PANE_W, 3), _PAD_RGB, dtype=np.uint8
        )
        fh, fw = frame.shape[:2]
        if fh < _LOUPE_PANE_H or fw < _LOUPE_PANE_W:
            oy = (_LOUPE_PANE_H - fh) // 2
            ox = (_LOUPE_PANE_W - fw) // 2
            canvas[oy : oy + fh, ox : ox + fw] = frame
        else:
            canvas = np.ascontiguousarray(frame[:_LOUPE_PANE_H, :_LOUPE_PANE_W])
        self.loupe_pane.set_frame(canvas)
        self.preview_callback(canvas)

    def _on_apply(self) -> None:
        """Store the collected parameters and accept (no mutation here)."""
        self.result_values = (
            self.strength_spin.value(),
            self.color_strength_spin.value(),
            self.template_window_spin.value(),
            self.search_window_spin.value(),
        )
        self.accept()
