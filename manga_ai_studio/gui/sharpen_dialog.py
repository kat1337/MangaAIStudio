"""SharpenDialog — the global Sharpen tool's collector (quick-260927-wl2).

A clone of ``gui/denoise_dialog.py``'s collector discipline (itself a clone
of ``gui/curves_dialog.py``, plan 06-05): modal, pure collector — it NEVER
mutates models, pushes no undo, and holds the caller's detached pre-dialog
image as the preview base. The full-res compute happens ONLY in the
caller's ``transform_fn`` on Apply.

Divergence from Curves (quick-260929-ur9 D-1): the preview renders the
WHOLE page at NATIVE resolution, live — the edge-masked USM stays cheap
enough because a dialog-side memo (``sharpen_page``'s opt-in
``stage_cache``) caches the radius/edge-dependent Gaussian-blur + Scharr-
mask stages, so Amount/Threshold drags recompose only and Radius/preset
changes rebuild. The preview render is SYNCHRONOUS on the GUI thread: a
single-shot ``QTimer`` (100 ms, restarted on any knob change) fires one
full-res render through ``image_ops.sharpen_page`` and fires the
``preview_callback`` with the composed frame. No preview work exists in
any knob's immediate slot; the slots only (re)start the timer. Deliberate
divergence from the Denoise dialog: NO cost warning — sharpen is ~11x
cheaper than fastNlMeans on the identical page (RESEARCH §2), so a warning
would just scare the user.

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

# The live preview renders the WHOLE page at native resolution (D-1,
# quick-260929-ur9): the dialog-side stage cache (sharpen_page's opt-in
# memo of the blur+mask stages) keeps the full-res compose cheap enough to
# run synchronously on the GUI thread.
_PREVIEW_DEBOUNCE_MS = 100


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
        # mutated; Pitfall 2/9). quick-260929-ur9: held at FULL resolution —
        # the preview is the real page, no downscale. The stage cache is
        # THIS base image's memo (one cache per base, the documented
        # sharpen_page contract); the base is fixed at construction.
        self._page_image = page_image
        self.preview_callback = preview_callback
        self._preview_base: np.ndarray | None = None
        self._stage_cache: dict = {}
        if page_image is not None:
            self._preview_base = page_image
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

        # [Apply to All Pages…] [Cancel] [Apply] (Apply default, accent
        # border per the QSS). The batch entry lives INSIDE the dialog —
        # tune here, push everywhere (the Curves dialog's quick-261104-nar
        # pattern). NOT the default button (plain Apply keeps that).
        buttons = QHBoxLayout()
        self.apply_all_btn = QPushButton("Apply to All Pages\u2026", self)
        self.apply_all_btn.setToolTip(
            "Push these sharpen settings to many pages in batch "
            "(options, progress, cancel)."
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
        # Apply-to-All-Pages flag (the Curves batch pattern): only
        # _request_batch ever sets it — a plain Apply/cancel stays False.
        self.batch_requested = False

        # The initial preview frame (debounced like every other render).
        self._on_parameter_changed()

    # ------------------------------------------------------------------ ui
    def _on_parameter_changed(self) -> None:
        """Any knob changed: restart the debounce timer. NOTHING else — the
        render happens only when the user pauses (RESEARCH §3)."""
        self._preview_timer.start()

    def _render_preview_now(self) -> None:
        """The single preview driver: sharpen the FULL-RESOLUTION base with
        the current parameters and fire the callback with the composed frame
        (quick-260929-ur9 D-1). The render is synchronous on the GUI thread;
        the dialog-side ``_stage_cache`` memoizes the blur+mask stages so
        Amount/Threshold-only renders recompose instead of rebuilding.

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
            stage_cache=self._stage_cache,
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

    def _request_batch(self) -> None:
        """Apply to All Pages… (the Curves batch pattern): store the SAME
        payload Apply stores, flag ``batch_requested`` and accept — the
        MainWindow then opens the options dialog and dispatches the batch.
        The canvas restore + NO single-page apply happen on the MainWindow
        side; a rejected options dialog applies nothing."""
        self.result_values = (
            int(self.amount_spin.value()),
            int(self.radius_spin.value()),
            int(self.threshold_spin.value()),
            int(self.edge_combo.currentIndex()),
        )
        self.batch_requested = True
        self.accept()