"""GUI tests for the global Sharpen tool (quick-260927-wl2, Task 2).

Mirrors the Denoise-dialog battery's shape
(``tests/test_gui_denoise_dialog.py``):

- ``SharpenDialog`` widget tests (constructed directly; ``show()``/direct
  method calls ONLY — the no-native-modal-loop house law): the ratified
  4-knob surface at its defaults (60 / 8 / 6 / Balanced), the pure-int
  ``result_values`` carrier (the load-bearing name, STATE.md:265), the
  100 ms-debounced FULL-PAGE full-resolution live preview (quick-260929-ur9
  D-1: two rapid changes -> exactly one render, frame.shape == page.shape,
  the dialog's blur+mask stage cache reused across Amount/Threshold-only
  renders), and the pure-collector contract (the caller's page image held
  unmutated, no canvas reference).
- The Edit-section button contract (8th button, default-action identity,
  trigger parity) lives in ``test_gui_edit_section.py``.
- The ``MainWindow._on_sharpen`` handler tests live in
  ``test_gui_image_dialogs.py``.
"""

from __future__ import annotations

import numpy as np
import pytest

pytest.importorskip("PySide6")

from manga_ai_studio.core import image_ops  # noqa: E402
from manga_ai_studio.gui.sharpen_dialog import SharpenDialog  # noqa: E402


def _big_grain_page(h: int = 1200, w: int = 1600, seed: int = 5) -> np.ndarray:
    """A large channel-identical grain page (the preview-downscale probe)."""
    rng = np.random.default_rng(seed)
    plane = np.clip(
        200 + rng.normal(0.0, 12.0, (h, w)).astype(np.int16), 0, 255
    ).astype(np.uint8)
    return np.stack([plane, plane, plane], axis=-1)


@pytest.mark.gui
def test_sharpen_dialog_theme_matches_curves_dark_qss(qtbot) -> None:
    """Theme contract: the dialog uses the app's dark Curves-dialog QSS.

    Regression pin (the 260927-gde hotfix discipline): a light stylesheet
    clone would be unreadable inside the dark-themed app. The shared rules
    must literally be the Curves dialog's (background + label + default
    button accent) — verbatim _DIALOG_QSS clone.
    """
    from manga_ai_studio.gui import curves_dialog

    dialog = SharpenDialog(page_image=_big_grain_page(240, 320, seed=7), preview_callback=lambda _f: None)
    qtbot.addWidget(dialog)
    qss = dialog.styleSheet()
    assert "#232328" in qss, "dialog background must be the dark chrome color"
    assert "#f5f3f0" not in qss and "#ffffff" not in qss, "light-theme colors leaked in"
    # Single source of discipline: the shared rules must literally be the
    # Curves dialog's (background + label + default-button accent).
    for rule in (
        "QDialog { background: #232328; }",
        "QLabel { color: #e8e8ea; }",
        "QPushButton:default { border: 1px solid #00d4ff; }",
    ):
        assert rule in qss
        assert rule in curves_dialog._DIALOG_QSS


def test_sharpen_dialog_defaults_expose_full_surface(qtbot) -> None:
    """The four knobs boot at the ratified defaults — Amount 60 (10..150),
    Radius 8 (5..25), Threshold 6 (0..25), Edge mask Balanced (index 1,
    the three locked labels) — with the Amount tooltip carrying the halo /
    Amount-first rule; the dialog is modal."""
    dlg = SharpenDialog()
    qtbot.addWidget(dlg)

    assert dlg.amount_spin.value() == 60
    assert (dlg.amount_spin.minimum(), dlg.amount_spin.maximum()) == (10, 150)
    assert dlg.radius_spin.value() == 8
    assert (dlg.radius_spin.minimum(), dlg.radius_spin.maximum()) == (5, 25)
    assert dlg.threshold_spin.value() == 6
    assert (dlg.threshold_spin.minimum(), dlg.threshold_spin.maximum()) == (0, 25)
    assert dlg.edge_combo.currentIndex() == 1
    assert [dlg.edge_combo.itemText(i) for i in range(dlg.edge_combo.count())] == [
        "Gentle",
        "Balanced",
        "Strong",
    ]

    amount_tip = dlg.amount_spin.toolTip().lower()
    assert "halo" in amount_tip and "amount" in amount_tip
    assert dlg.isModal()


@pytest.mark.gui
def test_sharpen_dialog_apply_stores_result_values(qtbot) -> None:
    """Setting the knobs then Apply stores the collected pure-int 4-tuple
    ``(amount_pct, radius_x10, threshold, edge_choice)`` and accepts the
    dialog — the D-2 positional contract the caller splats into
    ``sharpen_page``."""
    dlg = SharpenDialog()
    qtbot.addWidget(dlg)

    dlg.amount_spin.setValue(90)
    dlg.radius_spin.setValue(12)
    dlg.threshold_spin.setValue(4)
    dlg.edge_combo.setCurrentIndex(1)
    dlg._on_apply()

    assert dlg.result() == int(
        __import__("PySide6.QtWidgets", fromlist=["QDialog"]).QDialog.DialogCode.Accepted
    )
    assert dlg.result_values == (90, 12, 4, 1)
    assert all(isinstance(v, int) for v in dlg.result_values), (
        "result_values must be a pure-int 4-tuple (STATE.md:265)"
    )


@pytest.mark.gui
def test_sharpen_dialog_preview_frame_is_full_resolution_and_byte_identical_to_core(
    qtbot,
) -> None:
    """The preview frame is the WHOLE page at native resolution and is
    BYTE-IDENTICAL to a direct ``image_ops.sharpen_page`` call with the
    current parameters — including after an amount change, where the warm
    stage cache must still produce the identical frame (structural
    byte-identity: same code, deterministic cv2 stages)."""
    page = _big_grain_page()
    frames: list[np.ndarray] = []
    dlg = SharpenDialog(page_image=page, preview_callback=frames.append)
    qtbot.addWidget(dlg)
    dlg._render_preview_now()  # direct render — no modal loop

    frame = frames[-1]
    assert frame.shape == page.shape, (
        f"preview must be full resolution, got {frame.shape} vs {page.shape}"
    )
    params = (
        dlg.amount_spin.value(),
        dlg.radius_spin.value(),
        dlg.threshold_spin.value(),
        dlg.edge_combo.currentIndex(),
    )
    assert np.array_equal(frame, image_ops.sharpen_page(page, *params)), (
        "preview frame must be byte-identical to a direct core call"
    )

    # Amount-only change: the warm stage cache recomposes and STILL matches
    # the uncached reference byte for byte.
    dlg.amount_spin.setValue(120)
    dlg._render_preview_now()
    frame2 = frames[-1]
    assert frame2.shape == page.shape
    params2 = (
        dlg.amount_spin.value(),
        dlg.radius_spin.value(),
        dlg.threshold_spin.value(),
        dlg.edge_combo.currentIndex(),
    )
    assert np.array_equal(frame2, image_ops.sharpen_page(page, *params2))
    assert dlg._stage_cache, "the dialog must own a warm stage cache after a render"


@pytest.mark.gui
def test_sharpen_dialog_stage_cache_reuses_blur_mask_on_amount_threshold_and_rebuilds_on_radius_edge(
    qtbot,
) -> None:
    """The dialog-side cache REUSES the cached blur+mask stage objects
    (``is``-identical) across Amount/Threshold-only renders and REBUILDS them
    (a NEW key) when Radius or the Edge preset changes — key =
    (radius_x10, edge_choice, plane shape)."""
    page = _big_grain_page(240, 320, seed=13)
    frames: list[np.ndarray] = []
    dlg = SharpenDialog(page_image=page, preview_callback=frames.append)
    qtbot.addWidget(dlg)
    dlg._render_preview_now()

    cache = dlg._stage_cache
    assert len(cache) == 1, "one key after the first render"
    key = next(iter(cache))
    g0, m0 = cache[key]

    # Amount-only render: same key, SAME stage objects (no recompute).
    dlg.amount_spin.setValue(140)
    dlg._render_preview_now()
    assert len(cache) == 1 and cache[key][0] is g0 and cache[key][1] is m0

    # Threshold-only render: gate/compose are LIVE (recompute), stages stay.
    dlg.threshold_spin.setValue(2)
    dlg._render_preview_now()
    assert len(cache) == 1 and cache[key][0] is g0 and cache[key][1] is m0

    # Radius change: a NEW key is built.
    dlg.radius_spin.setValue(20)
    dlg._render_preview_now()
    assert len(cache) == 2, "radius change must add a new stage key"

    # Edge preset change: another NEW key.
    dlg.edge_combo.setCurrentIndex(2)
    dlg._render_preview_now()
    assert len(cache) == 3, "edge-preset change must add a new stage key"
    assert frames, "every render fired a frame"


@pytest.mark.gui
def test_sharpen_dialog_reduced_resolution_note_is_removed(qtbot) -> None:
    """The 'reduced resolution' preview note is GONE (D-1 — the preview is
    the real thing now); the helper geometry label stays with its copy."""
    dlg = SharpenDialog(page_image=_big_grain_page(240, 320, seed=15))
    qtbot.addWidget(dlg)

    assert not hasattr(dlg, "preview_note"), (
        "the reduced-resolution note must be removed"
    )
    assert hasattr(dlg, "helper_label")
    assert "geometry" in dlg.helper_label.text().lower()


@pytest.mark.gui
def test_sharpen_dialog_debounce_tightened_to_100ms(qtbot) -> None:
    """The debounce interval tightened 300 -> 100 ms (D-1)."""
    dlg = SharpenDialog()
    qtbot.addWidget(dlg)
    assert dlg._preview_timer.interval() == 100


@pytest.mark.gui
def test_sharpen_dialog_preview_is_debounced_full_page(qtbot) -> None:
    """Two rapid value changes render exactly ONE preview after the 100 ms
    debounce window (single-shot QTimer restart semantics), and the frame IS
    the full page — frame.shape == page.shape (the reduced-resolution
    downscale path is gone, D-1)."""
    page = _big_grain_page()
    frames: list[np.ndarray] = []
    dlg = SharpenDialog(page_image=page, preview_callback=frames.append)
    qtbot.addWidget(dlg)
    dlg.show()
    qtbot.wait(400)  # the construction-time render lands after its debounce
    initial_count = len(frames)
    assert initial_count == 1, f"exactly one initial render, got {initial_count}"

    # Two rapid changes inside the debounce window: the single-shot timer
    # RESTARTS on the second change (no intermediate render fired).
    dlg.amount_spin.setValue(90)
    dlg.amount_spin.setValue(120)
    assert dlg._preview_timer.isActive()
    qtbot.wait(40)  # inside the 100 ms window since the last change
    assert len(frames) == initial_count, "no render may fire inside the window"
    qtbot.wait(400)  # past the debounce now

    assert len(frames) == initial_count + 1, (
        f"two rapid changes must collapse to ONE debounced render "
        f"(got {len(frames) - initial_count})"
    )
    frame = frames[-1]
    assert frame.shape == page.shape, (
        f"preview must render the FULL page live, got {frame.shape} vs {page.shape}"
    )


@pytest.mark.gui
def test_sharpen_dialog_is_pure_collector(qtbot) -> None:
    """The dialog holds the caller's page image UNMUTATED and mutates no
    external state across a preview + reject cycle — it collects, it never
    commits (the CurvesDialog collector discipline). The render stays
    SYNCHRONOUS on the GUI thread (the stage cache makes full-res live
    viable), so the frame has landed by the time _render_preview_now()
    returns."""
    page = _big_grain_page(240, 320, seed=9)
    snapshot = page.copy()
    frames: list[np.ndarray] = []
    dlg = SharpenDialog(page_image=page, preview_callback=frames.append)
    qtbot.addWidget(dlg)

    dlg.amount_spin.setValue(100)
    dlg._render_preview_now()  # direct render — no modal loop
    dlg.reject()

    assert np.array_equal(page, snapshot), "the held page image must be untouched"
    # The preview fired through the callback only — no undo, no model, no
    # canvas reference exists on the dialog at all.
    assert not hasattr(dlg, "canvas")
    assert frames, "the direct render should have produced a frame"


@pytest.mark.gui
def test_sharpen_dialog_finished_stops_debounce_timer(qtbot) -> None:
    """Finishing the dialog STOPS the debounce timer (the M-1 pin): the
    wrapper outlives exec() (parented to MainWindow), so an orphan preview
    render firing after accept()/reject() would paint a stale FULL-RES frame
    over the just-applied full-res result (or the restored base on Cancel).
    Sharpen renders stay synchronous (no async workers to invalidate), so the
    discipline is exactly the timer stop + post-finish silence — armed timer
    + close -> timer inactive and the preview_callback receives NO further
    calls."""
    page = _big_grain_page(240, 320, seed=11)
    frames: list[np.ndarray] = []
    dlg = SharpenDialog(page_image=page, preview_callback=frames.append)
    qtbot.addWidget(dlg)
    dlg.show()
    qtbot.wait(450)  # the construction-time render lands after its debounce
    initial_count = len(frames)
    assert initial_count == 1, f"exactly one initial render, got {initial_count}"

    # Arm the debounce with a knob change...
    dlg.amount_spin.setValue(150)
    assert dlg._preview_timer.isActive()
    # ...then close the dialog (no exec()): finish must stop the timer.
    dlg.close()

    assert not dlg._preview_timer.isActive(), (
        "the debounce timer must be stopped when the dialog finishes"
    )
    # Hand control back to the event loop — the window in which the orphan
    # fire WOULD have landed before the fix — and assert silence.
    qtbot.wait(500)
    assert len(frames) == initial_count, (
        "no preview render may fire after the dialog has finished"
    )


@pytest.mark.gui
def test_sharpen_dialog_apply_to_all_pages_button_contract(qtbot) -> None:
    """The batch entry (the Curves quick-261104-nar pattern): the button is
    present and NOT the default button (plain Apply keeps that), at rest
    ``batch_requested`` is False, and clicking it stores the SAME pure-int
    4-tuple payload Apply stores, flags ``batch_requested`` and accepts."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    page = _big_grain_page(240, 320, seed=7)
    frames: list[np.ndarray] = []
    dlg = SharpenDialog(page_image=page, preview_callback=frames.append)
    qtbot.addWidget(dlg)
    assert dlg.batch_requested is False
    assert dlg.apply_btn.isDefault()
    assert not dlg.apply_all_btn.isDefault()

    dlg.amount_spin.setValue(90)
    dlg.radius_spin.setValue(12)
    accepted: list = []
    dlg.accept = lambda: accepted.append(True)  # type: ignore[method-assign]
    QTest.mouseClick(dlg.apply_all_btn, Qt.MouseButton.LeftButton)

    assert accepted == [True]
    assert dlg.batch_requested is True
    assert dlg.result_values == (90, 12, 6, 1), (
        "the batch request carries the exact Apply payload"
    )
