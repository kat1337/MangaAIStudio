"""SharpenDialog — the global Sharpen tool's collector (quick-260927-wl2).

A clone of ``gui/denoise_dialog.py``'s collector discipline (itself a clone
of ``gui/curves_dialog.py``, plan 06-05): modal, pure collector — it NEVER
mutates models, pushes no undo, and holds the caller's detached pre-dialog
image as the preview base. The full-res compute happens ONLY in the
caller's ``transform_fn`` on Apply.

Divergence from Curves by the same necessity as Denoise (RESEARCH §3): the
edge-masked USM is a full-page blur+gradient stack, not LUT-fast, so live
preview is DEBOUNCED — a single-shot ``QTimer`` (~300 ms, restarted on any
knob change) renders a DOWNSCALED copy (long edge ~= 800 px) through
``image_ops.sharpen_page`` and fires the ``preview_callback`` with the
composed frame. No preview work exists in any knob's immediate slot; the
slots only (re)start the timer. Deliberate divergence from the Denoise
dialog: NO cost warning — sharpen is ~11x cheaper than fastNlMeans on the
identical page (RESEARCH §2), so a warning would just scare the user.

The result carrier is ``result_values`` (the load-bearing name — ``result``
shadows ``QDialog.result()``, STATE.md:265) as the pure-int 4-tuple
``(amount_pct, radius_x10, threshold, edge_choice)`` — the exact positional
contract the caller splats into ``sharpen_page``.
"""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from manga_ai_studio.core import image_ops

# D-12: the 14px Body typography QSS — the dark chrome (the f838e9a hotfix
# discipline): cloned VERBATIM from denoise_dialog._DIALOG_QSS (theme pin).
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

# The live preview renders a DOWNSCALED copy with this long edge (RESEARCH
# §3: seconds-scale math on full-res pages must never run per-spintick).
_PREVIEW_LONG_EDGE = 800
_PREVIEW_DEBOUNCE_MS = 300


class SharpenDialog(QDialog):
    """The modal sharpen parameter collector (the ratified D-2 surface).

    Amount spans 10..150 percent default 60 (the halo rule: reduce Amount
    BEFORE Radius when white rims or thickened strokes appear); Radius spans
    5..25 x0.1px default 8 (the halo axis); Threshold spans 0..25 default 6
    (the grain guard — protects Denoise's work); the Edge mask combo picks
    the paper protection floor (Gentle/Balanced/Strong). Apply stores
    ``result_values`` and accepts; the caller owns ALL image work.
    """

    def __init__(self, parent=None, page_image=None, preview_callback=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Sharpen")
        self.setObjectName("sharpen_dialog")
        self.setModal(True)

        # The caller's detached pre-dialog image (the preview base — never
        # mutated; Pitfall 2/9). CurvesDialog verbatim.
        self._page_image = page_image
        self.preview_callback = preview_callback
        # A downscaled cache of the page for the debounced preview render.
        self._preview_base: np.ndarray | None = None
        if page_image is not None:
            self._preview_base = self._downscale(page_image)
        # Single-shot debounce timer: restarted by every knob change, fires
        # ONE preview render when the user pauses (RESEARCH §3).
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(_PREVIEW_DEBOUNCE_MS)
        self._preview_timer.timeout.connect(self._render_preview_now)
        # M-1 (260927-gde review): this wrapper OUTLIVES exec() (parented to
        # MainWindow), so a timer armed inside the debounce window when the
        # dialog is accepted/rejected would fire an orphan preview render —
        # painting a stale downscaled frame over the just-applied full-res
        # result (or the restored base on Cancel). finished covers BOTH
        # closing paths (accept() and reject()/close()).
        self.finished.connect(self._preview_timer.stop)

        # D-12: 14px Body base font from birth (A4 — assert pixelSize).
        base_font = QFont(self.font())
        base_font.setPixelSize(14)
        self.setFont(base_font)

        root = QVBoxLayout(self)
        root.setSpacing(8)

        # ---- the four ratified rows (D-2) --------------------------------
        form = QFormLayout()
        form.setVerticalSpacing(6)

        self.amount_spin = QSpinBox(self)
        self.amount_spin.setRange(10, 150)
        self.amount_spin.setValue(60)
        self.amount_spin.setToolTip(
            "Sharpening amount (percent of the edge high-pass). Higher"
            " crispens more but can halo. White rims or thickened strokes?"
            " Reduce Amount before touching Radius. Default 60."
        )
        form.addRow("Amount:", self.amount_spin)

        self.radius_spin = QSpinBox(self)
        self.radius_spin.setRange(5, 25)
        self.radius_spin.setValue(8)
        self.radius_spin.setToolTip(
            "Blur radius in tenths of a pixel (the halo axis) — the scale"
            " of the detail the sharpening acts on. Default 8 (0.8 px)."
        )
        form.addRow("Radius \u00d70.1px:", self.radius_spin)

        self.threshold_spin = QSpinBox(self)
        self.threshold_spin.setRange(0, 25)
        self.threshold_spin.setValue(6)
        self.threshold_spin.setToolTip(
            "Level difference below which pixels are left alone (the grain"
            " guard) — protects Denoise's work from being ground back in."
            " Default 6."
        )
        form.addRow("Threshold:", self.threshold_spin)

        self.edge_combo = QComboBox(self)
        self.edge_combo.addItems(["Gentle", "Balanced", "Strong"])
        self.edge_combo.setCurrentIndex(1)
        self.edge_combo.setToolTip(
            "Edge-mask strength (paper protection): Gentle trusts only the"
            " strongest edges, Strong lets sharpening reach into flat"
            " areas. Default Balanced."
        )
        form.addRow("Edge mask:", self.edge_combo)
        root.addLayout(form)

        self.helper_label = QLabel(
            "Sharpening steepens existing edges; it cannot recreate"
            " geometry erased by denoising.",
            self,
        )
        self.helper_label.setObjectName("helper_label")
        self.helper_label.setWordWrap(True)
        root.addWidget(self.helper_label)

        self.preview_note = QLabel(
            "Preview shown at reduced resolution", self
        )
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
        # Every knob change RESTARTS the single-shot debounce timer — the
        # slots carry ZERO preview work (no full-page math on a spintick).
        for spin in (
            self.amount_spin,
            self.radius_spin,
            self.threshold_spin,
        ):
            spin.valueChanged.connect(self._on_parameter_changed)
        self.edge_combo.currentIndexChanged.connect(self._on_parameter_changed)

        # Result carrier (read by the MainWindow after exec() == Accepted).
        # Initialized to the boot defaults so a never-touched Apply is legal.
        self.result_values: tuple[int, int, int, int] = (
            self.amount_spin.value(),
            self.radius_spin.value(),
            self.threshold_spin.value(),
            self.edge_combo.currentIndex(),
        )

        # The initial preview frame (debounced like every other render).
        self._on_parameter_changed()

    # ------------------------------------------------------------------ ui
    def _on_parameter_changed(self) -> None:
        """Any knob changed: restart the debounce timer. NOTHING else — the
        render happens only when the user pauses (RESEARCH §3)."""
        self._preview_timer.start()

    @staticmethod
    def _downscale(page: np.ndarray) -> np.ndarray:
        """Long-edge ~= 800 px downscale of the preview base (PIL LANCZOS,
        uint8-safe — the same entry normalization core sharpen_page uses)."""
        h, w = page.shape[:2]
        long_edge = max(h, w)
        if long_edge <= _PREVIEW_LONG_EDGE:
            return np.ascontiguousarray(page, dtype=np.uint8)
        scale = _PREVIEW_LONG_EDGE / float(long_edge)
        new_w = max(1, int(round(w * scale)))
        new_h = max(1, int(round(h * scale)))
        from PIL import Image

        pil = Image.fromarray(np.ascontiguousarray(page, dtype=np.uint8), "RGB")
        return np.asarray(pil.resize((new_w, new_h), Image.Resampling.LANCZOS))

    def _render_preview_now(self) -> None:
        """The single preview driver: sharpen the DOWNSCALED base with the
        current parameters and fire the callback with the composed frame.

        Only call site of ``preview_callback`` in this file. No image, no
        callback -> no-op (CurvesDialog._preview verbatim discipline).
        """
        if self._preview_base is None or self.preview_callback is None:
            return
        composed = image_ops.sharpen_page(
            self._preview_base,
            self.amount_spin.value(),
            self.radius_spin.value(),
            self.threshold_spin.value(),
            self.edge_combo.currentIndex(),
        )
        self.preview_callback(composed)

    def _on_apply(self) -> None:
        """Store the collected parameters and accept (no mutation here)."""
        self.result_values = (
            int(self.amount_spin.value()),
            int(self.radius_spin.value()),
            int(self.threshold_spin.value()),
            int(self.edge_combo.currentIndex()),
        )
        self.accept()