"""DenoiseDialog — the global Denoise tool's collector (quick-260927-gde).

A clone of ``gui/curves_dialog.py``'s collector discipline (plan 06-05):
modal, pure collector — it NEVER mutates models, pushes no undo, and holds
the caller's detached pre-dialog image as the preview base. The full-res
compute happens ONLY in the caller's ``transform_fn`` on Apply.

Divergence from Curves by necessity (RESEARCH §3): fastNlMeans is
seconds-scale, not LUT-fast, so live preview is DEBOUNCED — a single-shot
``QTimer`` (~300 ms, restarted on any spin change) renders a DOWNSCALED
copy (long edge ≈ 800 px) through ``image_ops.denoise_page`` and fires the
``preview_callback`` with the composed frame. No preview work exists in any
spin's immediate slot; the slots only (re)start the timer.

The result carrier is ``result_values`` (the load-bearing name — ``result``
shadows ``QDialog.result()``, STATE.md:265) as
``(strength, color_strength, template_window, search_window)`` — the exact
positional contract the caller splats into ``denoise_page``.
"""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont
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

# The live preview renders a DOWNSCALED copy with this long edge (RESEARCH
# §3: seconds-scale math on full-res pages must never run per-spintick).
_PREVIEW_LONG_EDGE = 800
_PREVIEW_DEBOUNCE_MS = 300


class DenoiseDialog(QDialog):
    """The modal fastNlMeans parameter collector (D-4 full surface).

    Strength (h) and Color strength (h_color) span 0..30 default 10; the
    Template window spans 3..15 odd default 7; the Search window spans
    5..35 odd default 21 — the cost axis, its tooltip says so. Apply stores
    ``result_values`` and accepts; the caller owns ALL image work.
    """

    def __init__(self, parent=None, page_image=None, preview_callback=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Denoise")
        self.setObjectName("denoise_dialog")
        self.setModal(True)

        # The caller's detached pre-dialog image (the preview base — never
        # mutated; Pitfall 2/9). CurvesDialog verbatim.
        self._page_image = page_image
        self.preview_callback = preview_callback
        # A downscaled cache of the page for the debounced preview render.
        self._preview_base: np.ndarray | None = None
        if page_image is not None:
            self._preview_base = self._downscale(page_image)
        # Single-shot debounce timer: restarted by every spin change, fires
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

    # ------------------------------------------------------------------ ui
    def _on_parameter_changed(self) -> None:
        """Any spin changed: restart the debounce timer. NOTHING else — the
        render happens only when the user pauses (RESEARCH §3)."""
        self._preview_timer.start()

    @staticmethod
    def _downscale(page: np.ndarray) -> np.ndarray:
        """Long-edge ~= 800 px downscale of the preview base (PIL LANCZOS,
        uint8-safe — the same entry normalization core denoise_page uses)."""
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
        """The single preview driver: denoise the DOWNSCALED base with the
        current parameters and fire the callback with the composed frame.

        Only call site of ``preview_callback`` in this file. No image, no
        callback -> no-op (CurvesDialog._preview verbatim discipline).
        """
        if self._preview_base is None or self.preview_callback is None:
            return
        composed = image_ops.denoise_page(
            self._preview_base,
            self.strength_spin.value(),
            self.color_strength_spin.value(),
            self.template_window_spin.value(),
            self.search_window_spin.value(),
        )
        self.preview_callback(composed)

    def _on_apply(self) -> None:
        """Store the collected parameters and accept (no mutation here)."""
        self.result_values = (
            self.strength_spin.value(),
            self.color_strength_spin.value(),
            self.template_window_spin.value(),
            self.search_window_spin.value(),
        )
        self.accept()
