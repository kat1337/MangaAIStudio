"""GUI tests for the global Denoise tool (quick-260927-gde, Task 3).

Three layers, mirroring the Curves-dialog suite's shape:

- ``DenoiseDialog`` widget tests (constructed directly; ``show()``/direct
  method calls ONLY — the no-native-modal-loop house law): the full
  fastNlMeans surface at its D-4 defaults (10/10/7/21), the
  ``result_values`` collector carrier (the load-bearing name, STATE.md:265),
  and the pure-collector contract (no external state mutation, the caller's
  page image held unmutated).
- The 1:1 drag-pan loupe (quick-260929-ur9 D-2): a fixed 480x360 pane shows
  a NATIVE-resolution crop (crop = pane size in page pixels, letterboxed
  when the pane exceeds the page); the initial region is the page center;
  dragging pans the region opposite the drag, clamped to the page bounds;
  renders run ASYNC on the pooled ``Worker`` behind the same ~300 ms
  debounce with latest-wins delivery (exactly ONE frame — the newest
  generation's — ever arrives, including nothing after dialog close), and
  the GUI thread never blocks (probe-timer pin).
- The interactive minimap locator (quick-261005-jg0 D-1): a static
  whole-page thumbnail whose region rect tracks `_crop_region()` under
  every mover; click/drag on it recenters the loupe through the SAME
  clamp + debounce + async path as pane dragging.
- The zoom-out levels + pane-size presets (quick-261005-jg0 D-2/D-3):
  region = (pane_w/zoom, pane_h/zoom) clamped — zooming out RENDERS MORE
  page pixels; delivered frames stay pane-sized DISPLAY frames (the crop
  is downscaled GUI-side at zoom < 100%, the resize skipped at 1.0 so the
  shipped 1:1 path is byte-identical); a warning banner is visible iff
  zoom < 100%; S/M/L presets recompute the crop same-center clamped.
- The Edit-section button contract (7th button, default-action identity,
  trigger parity) lives in ``test_gui_edit_section.py``.
- The ``MainWindow._on_denoise`` handler tests live in
  ``test_gui_image_dialogs.py``.
"""

from __future__ import annotations

import time

import cv2
import numpy as np
import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QPoint, Qt, QTimer  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from manga_ai_studio.core import image_ops  # noqa: E402
from manga_ai_studio.gui import denoise_dialog  # noqa: E402
from manga_ai_studio.gui.denoise_dialog import (  # noqa: E402
    _LOUPE_PANE_H,
    _LOUPE_PANE_W,
    DenoiseDialog,
)


def _big_grain_page(h: int = 1200, w: int = 1600, seed: int = 5) -> np.ndarray:
    """A large channel-identical grain page (the preview-downscale probe)."""
    rng = np.random.default_rng(seed)
    plane = np.clip(
        200 + rng.normal(0.0, 12.0, (h, w)).astype(np.int16), 0, 255
    ).astype(np.uint8)
    return np.stack([plane, plane, plane], axis=-1)


class _FakeDenoise:
    """Deterministic ``denoise_page`` stand-in (math NOT under test).

    Records every (crop, params) it is handed — the crop must already be a
    detached copy the dialog prepared for the thread boundary — and returns
    ``crop.copy()`` so frame-pixel pins compare against the exact 1:1 crop.
    Optionally sleeps to model the seconds-scale fastNlMeans cost.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[np.ndarray, tuple[int, int, int, int]]] = []
        self.sleep_s: float = 0.0

    def __call__(
        self,
        crop: np.ndarray,
        strength: int,
        color_strength: int,
        template_window: int,
        search_window: int,
    ) -> np.ndarray:
        self.calls.append(
            (crop, (strength, color_strength, template_window, search_window))
        )
        if self.sleep_s:
            time.sleep(self.sleep_s)
        return crop.copy()


@pytest.fixture()
def fake_denoise(monkeypatch) -> _FakeDenoise:
    """Swap ``core.image_ops.denoise_page`` for the deterministic stub."""
    fake = _FakeDenoise()
    monkeypatch.setattr(image_ops, "denoise_page", fake)
    return fake


@pytest.mark.gui
def test_denoise_dialog_theme_matches_curves_dark_qss(qtbot) -> None:
    """Theme contract: the dialog uses the app's dark Curves-dialog QSS.

    Regression pin: the executor's first clone shipped a LIGHT stylesheet
    (#f5f3f0 background) inside the dark-themed app — labels rendered
    light-gray-on-light-gray and were unreadable (user report, 260927-gde).
    The QSS must stay the Curves dialog's dark palette verbatim.
    """
    from manga_ai_studio.gui import curves_dialog

    dialog = DenoiseDialog(page_image=_big_grain_page(240, 320, seed=7), preview_callback=lambda _f: None)
    qtbot.addWidget(dialog)
    qss = dialog.styleSheet()
    assert "#232328" in qss, "dialog background must be the dark chrome color"
    assert "#f5f3f0" not in qss and "#ffffff" not in qss, "light-theme colors leaked back in"
    # Single source of discipline: the shared rules must literally be the
    # Curves dialog's (background + label + default-button accent).
    for rule in ("QDialog { background: #232328; }", "QLabel { color: #e8e8ea; }",
                 "QPushButton:default { border: 1px solid #00d4ff; }"):
        assert rule in qss
        assert rule in curves_dialog._DIALOG_QSS


def test_denoise_dialog_defaults_expose_full_surface(qtbot) -> None:
    """The four spins boot at the D-4 defaults — Strength 10 (0..30), Color
    strength 10 (0..30), Template window 7 (3..15), Search window 21 (5..35)
    — and the search-window tooltip carries the cost warning."""
    dlg = DenoiseDialog()
    qtbot.addWidget(dlg)

    assert dlg.strength_spin.value() == 10
    assert (dlg.strength_spin.minimum(), dlg.strength_spin.maximum()) == (0, 30)
    assert dlg.color_strength_spin.value() == 10
    assert (dlg.color_strength_spin.minimum(), dlg.color_strength_spin.maximum()) == (0, 30)
    assert dlg.template_window_spin.value() == 7
    assert (dlg.template_window_spin.minimum(), dlg.template_window_spin.maximum()) == (3, 15)
    assert dlg.search_window_spin.value() == 21
    assert (dlg.search_window_spin.minimum(), dlg.search_window_spin.maximum()) == (5, 35)

    assert "performance" in dlg.search_window_spin.toolTip().lower() or "cost" in dlg.search_window_spin.toolTip().lower()
    assert dlg.isModal()


@pytest.mark.gui
def test_denoise_dialog_apply_stores_result_values(qtbot) -> None:
    """Setting the spins then Apply stores the collected tuple
    ``(strength, color_strength, template_window, search_window)`` and
    accepts the dialog — the D-4 positional contract the caller splats into
    ``denoise_page``."""
    dlg = DenoiseDialog()
    qtbot.addWidget(dlg)

    dlg.strength_spin.setValue(12)
    dlg.color_strength_spin.setValue(8)
    dlg.template_window_spin.setValue(5)
    dlg.search_window_spin.setValue(15)
    dlg._on_apply()

    assert dlg.result() == int(__import__("PySide6.QtWidgets", fromlist=["QDialog"]).QDialog.DialogCode.Accepted)
    assert dlg.result_values == (12, 8, 5, 15)


# ===========================================================================
# quick-260929-ur9 — the 1:1 drag-pan loupe (async latest-wins rendering)
# ===========================================================================


@pytest.mark.gui
def test_denoise_loupe_initial_region_is_page_center(qtbot, fake_denoise) -> None:
    """The loupe opens on the page CENTER: origin = (page − crop)//2 per
    axis (1200x1600 page, 480x360 pane -> origin (560, 420)), and
    ``_crop_region`` reports exactly that window at pane size."""
    page = _big_grain_page()  # 1200 rows x 1600 cols
    dlg = DenoiseDialog(page_image=page, preview_callback=lambda _f: None)
    qtbot.addWidget(dlg)

    assert dlg._loupe_origin == (560, 420), (
        f"initial region must be the page center, got {dlg._loupe_origin}"
    )
    x, y, cw, ch = dlg._crop_region()
    assert (x, y, cw, ch) == (560, 420, 480, 360)


@pytest.mark.gui
def test_denoise_loupe_frame_is_1to1_pane_sized_crop(qtbot, fake_denoise) -> None:
    """The delivered frame is (360, 480, 3) and its pixels are the
    native-resolution denoise of EXACTLY the visible crop region — the
    identity stub returns its input, so frame == the crop the dialog handed
    the worker == base[y:y+360, x:x+480]. The crop must be a detached copy
    (the thread-boundary law), not a view into the held page."""
    page = _big_grain_page()
    frames: list[np.ndarray] = []
    dlg = DenoiseDialog(page_image=page, preview_callback=frames.append)
    qtbot.addWidget(dlg)
    dlg._preview_timer.stop()  # drive the render manually, no debounce wait

    dlg._render_preview_now()  # the async kick
    qtbot.waitUntil(lambda: bool(frames), timeout=5000)

    frame = frames[-1]
    assert frame.shape == (_LOUPE_PANE_H, _LOUPE_PANE_W, 3) == (360, 480, 3), (
        f"loupe frame must be pane-sized 1:1, got {frame.shape}"
    )

    assert len(fake_denoise.calls) == 1, "exactly one worker render ran"
    crop, params = fake_denoise.calls[-1]
    assert params == (10, 10, 7, 21), "the four D-4 defaults must reach the math"
    # The crop crossed to the worker DETACHED — never a view of the page.
    assert crop.base is None, "the worker crop must be a .copy()-detached array"
    x, y, cw, ch = dlg._crop_region()
    assert (cw, ch) == (480, 360)
    assert np.array_equal(crop, page[y : y + 360, x : x + 480]), (
        "the worker must receive exactly the visible crop region"
    )
    # Identity stub: the delivered frame IS the denoised crop (full-bleed —
    # no letterbox on a page larger than the pane).
    assert np.array_equal(frame, crop)


@pytest.mark.gui
def test_denoise_loupe_drag_pans_region_and_clamps_to_bounds(qtbot, fake_denoise) -> None:
    """Dragging the pane pans the region OPPOSITE the drag delta (+40 px
    rightward drag -> origin_x 560 -> 520), over-drags clamp to [0,
    page − crop] per axis, and a drag only restarts the debounce timer (no
    render mid-motion)."""
    page = _big_grain_page()
    dlg = DenoiseDialog(page_image=page, preview_callback=lambda _f: None)
    qtbot.addWidget(dlg)
    dlg.show()
    pane = dlg.loupe_pane

    assert dlg._loupe_origin == (560, 420)

    # A REAL +40 px rightward drag through Qt event delivery.
    QTest.mousePress(pane, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(240, 180))
    QTest.mouseMove(pane, QPoint(280, 180))
    QTest.mouseRelease(pane, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(280, 180))

    assert dlg._loupe_origin == (520, 420), (
        f"the region must pan opposite the drag, got {dlg._loupe_origin}"
    )
    assert dlg._preview_timer.isActive(), "a drag must restart the debounce timer"
    assert len(fake_denoise.calls) == 0, "dragging must NOT render mid-motion"

    # Over-drags clamp to the page bounds (direct _pan_by assertions).
    dlg._pan_by(10_000, 0)  # far left -> origin_x clamps to 0
    assert dlg._crop_region() == (0, 420, 480, 360)
    dlg._pan_by(-10_000, -10_000)  # far up-left -> clamps to page − crop
    assert dlg._crop_region() == (1600 - 480, 1200 - 360, 480, 360)


@pytest.mark.gui
def test_denoise_loupe_rapid_pans_deliver_only_the_latest_render(qtbot, fake_denoise) -> None:
    """Latest-wins: three overlapping ~150 ms renders (a region change
    between kicks) deliver EXACTLY ONE frame — the LAST region's — and
    every stale generation is dropped."""
    page = _big_grain_page()
    frames: list[np.ndarray] = []
    dlg = DenoiseDialog(page_image=page, preview_callback=frames.append)
    qtbot.addWidget(dlg)
    dlg._preview_timer.stop()  # silence the construction-time initial render
    assert dlg._preview_gen == 0

    fake_denoise.sleep_s = 0.15  # model the seconds-scale fastNlMeans cost
    dlg._render_preview_now()  # gen 1 — slow, still in flight
    dlg._pan_by(100, 0)  # region change between kicks
    dlg._render_preview_now()  # gen 2 — newer
    dlg._pan_by(0, 100)  # region change between kicks
    dlg._render_preview_now()  # gen 3 — THE latest
    assert dlg._preview_gen == 3
    dlg._preview_timer.stop()  # the pans re-armed it; keep the test hermetic

    x, y, cw, ch = dlg._crop_region()
    assert (x, y) == (460, 320), "the last region must be the panned window"

    qtbot.waitUntil(lambda: bool(frames), timeout=5000)
    qtbot.wait(400)  # settle: every remaining worker drains (3x150ms < this)

    assert len(frames) == 1, (
        f"exactly ONE frame (the newest generation's) may be delivered, "
        f"got {len(frames)}"
    )
    crop, _params = fake_denoise.calls[-1]
    assert np.array_equal(frames[0], crop), "the delivered frame is the LAST region's render"
    assert np.array_equal(crop, page[y : y + ch, x : x + cw])
    assert dlg._preview_gen == 3


@pytest.mark.gui
def test_denoise_dialog_stays_responsive_during_a_render(qtbot, fake_denoise) -> None:
    """The GUI thread is never blocked by a Denoise render: while a ~400 ms
    worker is in flight, a 20 ms probe QTimer keeps ticking through a
    250 ms wait and NO frame has arrived yet — the event loop never
    starved; delivery then lands via the loop."""
    page = _big_grain_page()
    frames: list[np.ndarray] = []
    dlg = DenoiseDialog(page_image=page, preview_callback=frames.append)
    qtbot.addWidget(dlg)
    dlg._preview_timer.stop()  # drive the render manually

    fake_denoise.sleep_s = 0.4
    dlg._render_preview_now()  # the async kick — returns immediately

    ticks: list[int] = []
    probe = QTimer()
    probe.setInterval(20)  # the ~60fps-responsiveness probe
    probe.timeout.connect(lambda: ticks.append(1))
    probe.start()

    qtbot.wait(250)  # the worker is mid-sleep the whole window
    probe.stop()
    assert not frames, "no frame may arrive while the render is in flight"
    assert len(ticks) >= 8, (
        f"the GUI loop starved during the render: only {len(ticks)} probe "
        f"ticks in 250 ms (expected ~12)"
    )

    qtbot.waitUntil(lambda: bool(frames), timeout=3000)
    assert frames[-1].shape == (360, 480, 3)


@pytest.mark.gui
def test_denoise_loupe_letterboxes_when_pane_exceeds_page(qtbot, fake_denoise) -> None:
    """A 240x320 page inside the 480x360 pane letterboxes: the frame stays
    (360, 480, 3), the interior is the denoised FULL page centered at
    offset (80, 60), and the padding is the dialog chrome color
    (35, 35, 40)."""
    page = _big_grain_page(240, 320, seed=21)  # 240 rows x 320 cols
    frames: list[np.ndarray] = []
    dlg = DenoiseDialog(page_image=page, preview_callback=frames.append)
    qtbot.addWidget(dlg)
    dlg._preview_timer.stop()

    x, y, cw, ch = dlg._crop_region()
    assert (x, y, cw, ch) == (0, 0, 320, 240), "crop = min(pane, page) per axis"

    dlg._render_preview_now()
    qtbot.waitUntil(lambda: bool(frames), timeout=5000)

    frame = frames[-1]
    assert frame.shape == (360, 480, 3)
    crop, _params = fake_denoise.calls[-1]
    assert np.array_equal(crop, page), "the whole (tiny) page is the crop"
    # Interior: the denoised full page, centered — (480−320)//2 = 80,
    # (360−240)//2 = 60.
    interior = frame[60:60 + 240, 80:80 + 320]
    assert np.array_equal(interior, crop)
    # The ring just outside the interior is already padding.
    assert (frame[59, 80:400] == (35, 35, 40)).all()
    assert (frame[300, 80:400] == (35, 35, 40)).all()
    assert (frame[60:300, 79] == (35, 35, 40)).all()
    # And the four corners carry the pad color.
    for py, px in ((0, 0), (0, 479), (359, 0), (359, 479)):
        assert (frame[py, px] == (35, 35, 40)).all(), (
            f"corner ({py}, {px}) must be the (35, 35, 40) chrome pad"
        )


@pytest.mark.gui
def test_denoise_preview_note_says_1to1_drag_to_pan(qtbot, fake_denoise) -> None:
    """The helper note is now ZOOM-AWARE (quick-261005-jg0): the default
    100% copy still pins \"1:1 — drag to pan\" (no 'reduced resolution'
    wording, debounce stays 300 ms, S pane 480x360 from birth, the old
    downscale machinery stays gone); switching to 50% rewrites it to the
    zoomed-out copy; and the zoom + pane-size combo surfaces exist with
    the exact 100/50/25 and S/M/L presets."""
    dlg = DenoiseDialog()
    qtbot.addWidget(dlg)

    text = dlg.preview_note.text()
    assert "1:1" in text and "drag" in text.lower()
    assert "reduc" not in text.lower(), "the reduced-resolution copy must be gone"
    assert dlg._preview_timer.interval() == 300, "the debounce stays 300 ms"
    assert (dlg.loupe_pane.width(), dlg.loupe_pane.height()) == (480, 360), (
        "the loupe pane boots at the S preset 480x360"
    )
    assert not hasattr(denoise_dialog, "_PREVIEW_LONG_EDGE"), (
        "the downscale long-edge constant must be deleted"
    )
    assert not hasattr(dlg, "_downscale"), "the downscale helper must be deleted"

    # The zoom + pane-size surfaces (quick-261005-jg0 D-2/D-3).
    assert dlg._zoom_combo.currentText() == "100%"
    assert [dlg._zoom_combo.itemText(i) for i in range(dlg._zoom_combo.count())] == [
        "100%",
        "50%",
        "25%",
    ]
    assert dlg._pane_size_combo.currentText() == "S"
    assert [
        dlg._pane_size_combo.itemText(i)
        for i in range(dlg._pane_size_combo.count())
    ] == ["S", "M", "L"]

    # The note tracks the zoom: 50% rewrites it, 100% restores it.
    dlg._zoom_combo.setCurrentIndex(1)  # 50%
    assert "50%" in dlg.preview_note.text(), "the note says the zoomed-out level"
    assert "1:1" not in dlg.preview_note.text()
    dlg._zoom_combo.setCurrentIndex(0)  # back to 100%
    assert "1:1" in dlg.preview_note.text(), "the 1:1 copy is restored at 100%"


# ===========================================================================
# quick-260927-gde — reworked honest pins (downscaled preview -> 1:1 loupe)
# ===========================================================================


@pytest.mark.gui
def test_denoise_dialog_preview_is_debounced_1to1(qtbot) -> None:
    """Two rapid value changes render exactly ONE preview after the ~300 ms
    debounce window (single-shot QTimer restart semantics), and the frame
    is the 1:1 loupe pane size (360, 480, 3) — the downscale contract is
    gone (quick-260929-ur9). Runs on the REAL denoise op."""
    page = _big_grain_page()
    frames: list[np.ndarray] = []
    dlg = DenoiseDialog(page_image=page, preview_callback=frames.append)
    qtbot.addWidget(dlg)
    dlg.show()
    qtbot.waitUntil(lambda: len(frames) == 1, timeout=8000)  # construction render
    assert len(frames) == 1, "exactly one initial render"

    # Two rapid changes inside the debounce window: the single-shot timer
    # RESTARTS on the second change (no intermediate render fired).
    dlg.strength_spin.setValue(14)
    dlg.strength_spin.setValue(18)
    assert dlg._preview_timer.isActive()
    qtbot.wait(120)  # well inside the 300 ms window since the last change
    assert len(frames) == 1, "no render may fire inside the window"

    qtbot.waitUntil(lambda: len(frames) == 2, timeout=8000)  # past the debounce
    frame = frames[-1]
    assert frame.shape == (360, 480, 3), (
        f"preview must be the 1:1 pane-size loupe frame, got {frame.shape}"
    )


@pytest.mark.gui
def test_denoise_dialog_is_pure_collector(qtbot) -> None:
    """The dialog holds the caller's page image UNMUTATED and mutates no
    external state across a preview + reject cycle — it collects, it never
    commits (the CurvesDialog collector discipline). The frame arrives
    ASYNC now: the direct ``_render_preview_now()`` kick is awaited via
    ``qtbot.waitUntil`` (the worker got a detached copy, so purity also
    pins the thread-boundary law)."""
    page = _big_grain_page(240, 320, seed=9)
    snapshot = page.copy()
    frames: list[np.ndarray] = []
    dlg = DenoiseDialog(page_image=page, preview_callback=frames.append)
    qtbot.addWidget(dlg)
    dlg._preview_timer.stop()  # drive the render manually, no debounce wait

    dlg.strength_spin.setValue(16)
    dlg._render_preview_now()  # direct render kick — no modal loop
    qtbot.waitUntil(lambda: bool(frames), timeout=8000)
    dlg.reject()

    assert np.array_equal(page, snapshot), "the held page image must be untouched"
    # The preview fired through the callback only — no undo, no model, no
    # canvas reference exists on the dialog at all.
    assert not hasattr(dlg, "canvas")
    assert frames, "the direct render should have produced a frame"
    assert frames[-1].shape == (360, 480, 3)


@pytest.mark.gui
def test_denoise_dialog_finished_stops_debounce_timer(qtbot) -> None:
    """Finishing the dialog STOPS the debounce timer AND invalidates any
    in-flight render (M-1, extended to async in quick-260929-ur9): the
    wrapper outlives exec() (parented to MainWindow), so an orphan preview
    render firing after accept()/reject() would paint a stale loupe frame
    over the just-applied full-res result (or the restored base on Cancel).
    Armed timer + in-flight worker + close -> timer inactive, the generation
    bumped, and the preview_callback receives NO further calls — not even
    from the worker that was mid-flight at close."""
    page = _big_grain_page(240, 320, seed=11)
    frames: list[np.ndarray] = []
    dlg = DenoiseDialog(page_image=page, preview_callback=frames.append)
    qtbot.addWidget(dlg)
    dlg.show()
    dlg._preview_timer.stop()  # silence the construction-time initial render
    assert len(frames) == 0

    # Arm the debounce with a spin change...
    dlg.strength_spin.setValue(17)
    assert dlg._preview_timer.isActive()
    # ...and put a worker in flight, then close the dialog (no exec()):
    # the ONE finished signal must stop the timer AND bump the generation.
    dlg._render_preview_now()
    gen_in_flight = dlg._preview_gen
    assert gen_in_flight >= 1, "a render was kicked"
    dlg.close()

    assert not dlg._preview_timer.isActive(), (
        "the debounce timer must be stopped when the dialog finishes"
    )
    assert dlg._preview_gen > gen_in_flight, (
        "finishing must invalidate the in-flight generation (M-1 async)"
    )
    # Hand control back to the event loop well past the point where the
    # in-flight worker's real denoise (a fast 240x320 gray page) would have
    # landed — and assert total silence.
    qtbot.wait(1500)
    assert len(frames) == 0, (
        "no preview render may fire or deliver after the dialog has finished"
    )


# ===========================================================================
# quick-261005-jg0 — the interactive minimap locator (D-1)
# ===========================================================================


@pytest.mark.gui
def test_minimap_shows_whole_page_downscale_and_rect_tracks_region(
    qtbot, fake_denoise
) -> None:
    """The minimap is a STATIC whole-page downscale (fit within 200x280,
    aspect-preserving, never upscaled — the 1200x1600 page fits 200x150 at
    scale 0.125) and its region rect tracks `_crop_region()` under a PANE
    drag through the single sync choke point — the thumbnail pixmap object
    is never rebuilt (no re-render; only the rect moves)."""
    page = _big_grain_page()  # 1200 rows x 1600 cols
    dlg = DenoiseDialog(page_image=page, preview_callback=lambda _f: None)
    qtbot.addWidget(dlg)
    dlg._preview_timer.stop()

    mm = dlg.minimap
    assert mm is not None, "the dialog must expose the minimap widget"
    pm = mm._page_pixmap
    assert pm is not None, "a held page means the minimap got set_page"
    assert (pm.width(), pm.height()) == (200, 150), (
        "thumbnail = min(200/1600, 280/1200, 1.0) = 0.125 fit, never upscaled"
    )

    x, y, cw, ch = dlg._crop_region()
    assert (x, y, cw, ch) == (560, 420, 480, 360)
    rx, ry, rw, rh = mm._rect_for(x, y, cw, ch)
    assert (rx, ry, rw, rh) == pytest.approx((70.0, 52.5, 60.0, 45.0)), (
        "the rect is region x scale"
    )
    assert (
        0.0 <= rx
        and rx + rw <= 200.0
        and 0.0 <= ry
        and ry + rh <= 150.0
    ), "the rect must sit inside the thumbnail bounds"

    # The rect tracks a PANE drag (one mover) via the sync choke point, and
    # the static thumbnail is never rebuilt.
    pm_before = mm._page_pixmap
    dlg._pan_by(100, 0)
    assert mm._region == dlg._crop_region() == (460, 420, 480, 360), (
        "the stored region must equal the new crop region after the drag"
    )
    assert mm._page_pixmap is pm_before, "set_page must NOT run again on pan"


@pytest.mark.gui
def test_minimap_click_recenters_loupe_and_fires_one_debounced_render(
    qtbot, fake_denoise
) -> None:
    """A minimap click CENTERS the loupe region on the click (page coords =
    widget pos / scale; origin = clamp(center − crop/2) per axis) and fires
    exactly ONE debounced async render through the SAME
    `_on_parameter_changed` path as pane dragging — nothing renders before
    the settle."""
    page = _big_grain_page()
    frames: list[np.ndarray] = []
    dlg = DenoiseDialog(page_image=page, preview_callback=frames.append)
    qtbot.addWidget(dlg)
    dlg._preview_timer.stop()  # silence the construction-time initial render
    dlg.show()
    assert len(fake_denoise.calls) == 0

    QTest.mouseClick(
        dlg.minimap,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
        QPoint(40, 75),
    )

    assert dlg._loupe_origin == (80, 420), (
        "click at widget (40, 75) -> page (320, 600) -> center-on-click origin"
    )
    assert dlg._preview_timer.isActive(), "the click must arm the SAME debounce"
    assert len(fake_denoise.calls) == 0, "debounced: no render before the settle"

    qtbot.waitUntil(lambda: len(fake_denoise.calls) == 1, timeout=5000)
    qtbot.wait(60)  # settle past any second kick
    assert len(fake_denoise.calls) == 1, "exactly ONE debounced render"
    crop, _params = fake_denoise.calls[-1]
    assert crop.base is None, "the worker crop must be .copy()-detached"
    assert np.array_equal(crop, page[420:780, 80:560]), (
        "the render must cover the NEW centered region at native size"
    )
    assert len(frames) == 1
    assert frames[0].shape == (360, 480, 3)


@pytest.mark.gui
def test_minimap_drag_tracks_rect_without_mid_motion_renders(
    qtbot, fake_denoise
) -> None:
    """A minimap DRAG (press + two moves + release) ends with the loupe
    centered on the LAST position, the rect synced from the minimap mover
    itself at every step, ZERO renders mid-motion, and exactly one render
    after the settle — the `_LoupePane` no-render-logic discipline,
    mirrored."""
    page = _big_grain_page()
    frames: list[np.ndarray] = []
    dlg = DenoiseDialog(page_image=page, preview_callback=frames.append)
    qtbot.addWidget(dlg)
    dlg._preview_timer.stop()
    dlg.show()
    mm = dlg.minimap
    assert len(fake_denoise.calls) == 0

    QTest.mousePress(
        mm, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(100, 60)
    )
    assert dlg._loupe_origin == (560, 300), "press centers on the press point"
    assert mm._region == dlg._crop_region(), "rect synced from the minimap mover"
    QTest.mouseMove(mm, QPoint(120, 75))
    assert dlg._loupe_origin == (720, 420)
    assert mm._region == dlg._crop_region()
    QTest.mouseMove(mm, QPoint(140, 90))
    assert dlg._loupe_origin == (880, 540), "origin ends centered on the LAST pos"
    assert mm._region == dlg._crop_region()
    assert len(fake_denoise.calls) == 0, "zero renders mid-motion"
    assert dlg._preview_timer.isActive(), "the drag armed the debounce"

    QTest.mouseRelease(
        mm,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
        QPoint(140, 90),
    )
    qtbot.waitUntil(lambda: len(frames) == 1, timeout=5000)
    assert len(fake_denoise.calls) == 1, "exactly one settled render"
    crop, _params = fake_denoise.calls[-1]
    assert np.array_equal(crop, page[540:900, 880:1360]), (
        "the render covers the LAST drag position's region"
    )


@pytest.mark.gui
def test_minimap_click_near_page_edge_clamps_center(qtbot, fake_denoise) -> None:
    """Edge clicks clamp the center-on-click origin into [0, page − crop]
    per axis, and every clamped click still settles into exactly one
    delivered frame (no dead clicks)."""
    page = _big_grain_page()
    frames: list[np.ndarray] = []
    dlg = DenoiseDialog(page_image=page, preview_callback=frames.append)
    qtbot.addWidget(dlg)
    dlg._preview_timer.stop()
    dlg.show()
    mm = dlg.minimap

    QTest.mouseClick(
        mm, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(2, 2)
    )
    assert dlg._loupe_origin == (0, 0), "page (16, 16) clamps to the top-left"
    qtbot.waitUntil(lambda: len(frames) == 1, timeout=5000)
    crop, _params = fake_denoise.calls[-1]
    assert np.array_equal(crop, page[0:360, 0:480])

    QTest.mouseClick(
        mm,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
        QPoint(199, 149),
    )
    assert dlg._loupe_origin == (1600 - 480, 1200 - 360), (
        "bottom-right click clamps to (page − crop) per axis"
    )
    qtbot.waitUntil(lambda: len(frames) == 2, timeout=5000)
    crop, _params = fake_denoise.calls[-1]
    assert np.array_equal(crop, page[840:1200, 1120:1600])


# ===========================================================================
# quick-261005-jg0 — zoom-out levels (D-2) + pane-size presets (D-3)
# ===========================================================================


@pytest.mark.gui
def test_zoom_out_renders_more_pixels_and_delivers_pane_sized_display_frame(
    qtbot, fake_denoise
) -> None:
    """50% zoom on the S pane: the region becomes pane/zoom (960x720 — MORE
    page pixels than the 480x360 1:1 crop), the worker receives the FULL
    larger crop (.copy()-detached), and the delivered frame is STILL the
    (360, 480, 3) DISPLAY frame — the GUI side downscales the denoised
    crop by INTER_AREA (identity stub: frame == resize of the exact crop).
    """
    page = _big_grain_page()
    frames: list[np.ndarray] = []
    dlg = DenoiseDialog(page_image=page, preview_callback=frames.append)
    qtbot.addWidget(dlg)
    dlg._preview_timer.stop()  # silence the construction-time initial render

    dlg._zoom_combo.setCurrentIndex(1)  # 50%
    x, y, cw, ch = dlg._crop_region()
    assert (x, y, cw, ch) == (320, 240, 960, 720), (
        "region = (pane_w/zoom, pane_h/zoom) same-center clamped"
    )

    qtbot.waitUntil(lambda: bool(frames), timeout=5000)
    assert len(fake_denoise.calls) == 1, "exactly one settled render"
    crop, _params = fake_denoise.calls[-1]
    assert crop.shape == (720, 960, 3), (
        f"the worker must receive the FULL {cw}x{ch} native crop"
    )
    assert crop.base is None, "the larger crop crosses to the worker DETACHED"
    assert np.array_equal(crop, page[240:960, 320:1280])

    frame = frames[-1]
    assert frame.shape == (_LOUPE_PANE_H, _LOUPE_PANE_W, 3) == (360, 480, 3), (
        "the delivered frame stays the pane-sized DISPLAY frame"
    )
    expected = cv2.resize(crop, (480, 360), interpolation=cv2.INTER_AREA)
    assert np.array_equal(frame, expected), (
        "zoom < 100% downscales the denoised crop by INTER_AREA on the GUI side"
    )


@pytest.mark.gui
def test_zoom_banner_visible_iff_zoom_below_100(qtbot, fake_denoise) -> None:
    """The warning banner is visible IFF zoom < 100%: hidden at boot
    (defaults 100% + S pinned), shown at 50% and 25% with the approved
    copy, auto-hidden again at 100%."""
    dlg = DenoiseDialog()
    qtbot.addWidget(dlg)
    dlg.show()

    assert dlg._zoom_combo.currentText() == "100%"
    assert dlg._pane_size_combo.currentText() == "S"
    assert dlg._zoom_banner.isHidden(), "the banner is hidden at the 100% default"
    assert "1:1" in dlg.preview_note.text()

    dlg._zoom_combo.setCurrentIndex(1)  # 50%
    assert dlg._zoom_banner.isVisible(), "the banner shows below 100%"
    assert "Zoomed out" in dlg._zoom_banner.text()
    assert "50%" in dlg.preview_note.text()

    dlg._zoom_combo.setCurrentIndex(2)  # 25%
    assert dlg._zoom_banner.isVisible()

    dlg._zoom_combo.setCurrentIndex(0)  # back to 100%
    assert dlg._zoom_banner.isHidden(), "the banner auto-hides at 100%"
    assert "1:1" in dlg.preview_note.text()


@pytest.mark.gui
def test_zoom_change_recenters_same_center_clamped_and_syncs_minimap(
    qtbot, fake_denoise
) -> None:
    """A zoom change keeps the region CENTER and re-clamps the origin into
    [0, page − crop] at the NEW dims; a zoom from an edge-pinned region
    stays legal; and the minimap rect syncs from the zoom mover too (the
    third mover for D-1's rect-sync truth)."""
    page = _big_grain_page()
    dlg = DenoiseDialog(page_image=page, preview_callback=lambda _f: None)
    qtbot.addWidget(dlg)
    dlg._preview_timer.stop()

    assert dlg._loupe_origin == (560, 420)  # center (800, 600)
    dlg._zoom_combo.setCurrentIndex(1)  # 50% -> crop 960x720
    dlg._preview_timer.stop()  # keep the math-only assertions hermetic
    assert dlg._loupe_origin == (320, 240), (
        "same center (800, 600) at the 960x720 crop"
    )
    assert dlg._crop_region() == (320, 240, 960, 720)
    assert dlg.minimap._region == dlg._crop_region(), (
        "the rect synced from the zoom mover"
    )

    # Edge-pinned center: pan hard-left at 50%, then zoom out again.
    dlg._pan_by(10_000, 0)  # origin_x pins to 0 (edge no-op would be exact)
    dlg._preview_timer.stop()
    x, y, cw, ch = dlg._crop_region()
    assert (x, y) == (0, 240), "the region is edge-pinned left"
    dlg._zoom_combo.setCurrentIndex(2)  # 25% -> pre-clamp 1920x1440
    dlg._preview_timer.stop()
    x, y, cw, ch = dlg._crop_region()
    assert (x, y, cw, ch) == (0, 0, 1600, 1200), (
        "the clamped origin stays legal at the new dims (center kept, clamped)"
    )
    assert dlg.minimap._region == dlg._crop_region()


@pytest.mark.gui
def test_pane_size_presets_recompute_region_same_center_clamped(
    qtbot, fake_denoise
) -> None:
    """The S/M/L presets resize the pane fixed-size, recompute the crop
    SAME-CENTER clamped, and re-render (debounced — exactly one new worker
    call per change after settle); a preset larger than the page clamps the
    crop to min(preset, page)."""
    page = _big_grain_page()
    frames: list[np.ndarray] = []
    dlg = DenoiseDialog(page_image=page, preview_callback=frames.append)
    qtbot.addWidget(dlg)
    dlg._preview_timer.stop()

    dlg._pane_size_combo.setCurrentIndex(1)  # M 720x540
    assert (dlg.loupe_pane.width(), dlg.loupe_pane.height()) == (720, 540), (
        "the preset resizes the pane fixed-size"
    )
    assert dlg._loupe_origin == (440, 330), (
        "same center (800, 600) at the 720x540 crop"
    )
    assert dlg._crop_region() == (440, 330, 720, 540)
    qtbot.waitUntil(lambda: len(fake_denoise.calls) == 1, timeout=5000)

    dlg._pane_size_combo.setCurrentIndex(2)  # L 960x720
    assert (dlg.loupe_pane.width(), dlg.loupe_pane.height()) == (960, 720)
    assert dlg._loupe_origin == (320, 240), "same center at the 960x720 crop"
    assert dlg._crop_region() == (320, 240, 960, 720)
    qtbot.waitUntil(lambda: len(fake_denoise.calls) == 2, timeout=5000)
    crop, _params = fake_denoise.calls[-1]
    assert crop.shape == (720, 960, 3), "the L preset renders the larger crop"

    # A preset larger than the page: the 240x320 page clamps L to (320, 240).
    # Math-only pin (timer stopped — this leg asserts no dead preset on a
    # page smaller than the pane, per the plan).
    tiny = _big_grain_page(240, 320, seed=13)
    frames2: list[np.ndarray] = []
    dlg2 = DenoiseDialog(page_image=tiny, preview_callback=frames2.append)
    qtbot.addWidget(dlg2)
    dlg2._preview_timer.stop()
    dlg2._pane_size_combo.setCurrentIndex(2)  # L
    assert dlg2._crop_region() == (0, 0, 320, 240), (
        "crop = min(preset, page) per axis, origin degenerates to (0, 0)"
    )
    assert (dlg2.loupe_pane.width(), dlg2.loupe_pane.height()) == (960, 720)


@pytest.mark.gui
def test_zoom_and_pane_compose_region_equals_pane_over_zoom(
    qtbot, fake_denoise
) -> None:
    """Zoom and pane size COMPOSE: region == (pane_w/zoom, pane_h/zoom)
    clamped to the page — M + 50% renders 1440x1080 (the CONTEXT benchmark
    shape), L + 25% pre-clamps 3840x2880 and clamps to the whole
    1200x1600 page. Math-only assertions; the debounce is stopped so no
    render ever kicks."""
    page = _big_grain_page()
    dlg = DenoiseDialog(page_image=page, preview_callback=lambda _f: None)
    qtbot.addWidget(dlg)
    dlg._preview_timer.stop()

    dlg._pane_size_combo.setCurrentIndex(1)  # M
    dlg._preview_timer.stop()
    dlg._zoom_combo.setCurrentIndex(1)  # 50%
    dlg._preview_timer.stop()
    assert dlg._crop_region() == (80, 60, 1440, 1080), (
        "M + 50% = 1440x1080 same-center clamped (origin (80, 60))"
    )
    assert dlg._loupe_origin == (80, 60)

    dlg._pane_size_combo.setCurrentIndex(2)  # L
    dlg._preview_timer.stop()
    dlg._zoom_combo.setCurrentIndex(2)  # 25%
    dlg._preview_timer.stop()
    assert dlg._crop_region() == (0, 0, 1600, 1200), (
        "pane/zoom 3840x2880 clamps to the whole 1200x1600 page"
    )
    assert dlg._loupe_origin == (0, 0)
    assert len(fake_denoise.calls) == 0, "math-only: no render ever kicked"


@pytest.mark.gui
def test_denoise_dialog_apply_to_all_pages_button_contract(qtbot) -> None:
    """The batch entry (the Curves quick-261104-nar pattern): the button is
    present and NOT the default button (plain Apply keeps that), at rest
    ``batch_requested`` is False, and clicking it stores the SAME 4-tuple
    payload Apply stores, flags ``batch_requested`` and accepts."""
    page = _big_grain_page(240, 320, seed=7)
    dlg = DenoiseDialog(page_image=page, preview_callback=lambda _f: None)
    qtbot.addWidget(dlg)
    dlg._preview_timer.stop()  # math-only: no render ever kicks
    assert dlg.batch_requested is False
    assert dlg.apply_btn.isDefault()
    assert not dlg.apply_all_btn.isDefault()

    dlg.strength_spin.setValue(24)
    dlg.color_strength_spin.setValue(8)
    dlg._preview_timer.stop()
    accepted: list = []
    dlg.accept = lambda: accepted.append(True)  # type: ignore[method-assign]
    QTest.mouseClick(dlg.apply_all_btn, Qt.MouseButton.LeftButton)

    assert accepted == [True]
    assert dlg.batch_requested is True
    assert dlg.result_values == (24, 8, 7, 21), (
        "the batch request carries the exact Apply payload"
    )
