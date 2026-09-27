"""GUI tests for the LaMa inpaint worker wiring + result display (plan 01-05 Task 2).

Guards the load-bearing contract: every numpy<->QImage bridge in the inpaint
result-display path MANDATES ``.copy()`` detachment (RESEARCH Pitfall 2,
PATTERNS.md §Shared Pattern 5). The MangaCleaner_GPU
``main_window.py:on_task_finished`` (lines 234-258) is the BUGGY reference —
line 245 builds ``QImage(rgba.data, ...)`` without ``.copy()``, causing
intermittent segfaults when the numpy buffer is garbage-collected before the
QImage is consumed. The regression guard ``test_inpaint_result_display_uses_copy``
locks the fix: mutating the source numpy array after the QImage is stored must
NOT change the displayed image.

The tests use ``unittest.mock`` / monkeypatching + a fake adapter so they run
WITHOUT torch or SimpleLama model weights in CI.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QThreadPool  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPixmap  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from manga_ai_studio.config.profile_manager import ProfileManager  # noqa: E402
from manga_ai_studio.core.history_manager import HistoryManager  # noqa: E402
from manga_ai_studio.gui.canvas import EditorCanvas  # noqa: E402
from manga_ai_studio.gui.main_window import MainWindow, compute_mask_bbox  # noqa: E402
from manga_ai_studio.gui.worker_thread import Worker, WorkerError  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_window(qtbot, tmp_path):
    """Build a MainWindow wired to a profile manager in tmp_path."""
    pm = ProfileManager(tmp_path)
    window = MainWindow(pm)
    qtbot.addWidget(window)
    return window


def _solid_pixmap(size: int, color: QColor) -> QPixmap:
    img = QImage(size, size, QImage.Format.Format_RGB32)
    img.fill(color)
    return QPixmap.fromImage(img)


def _open_page(window: MainWindow, tmp_path: Path, size: int = 16) -> Path:
    """Open a solid-white page into the window so the canvas has an image."""
    img_path = tmp_path / "page.png"
    img = QImage(size, size, QImage.Format.Format_RGB32)
    img.fill(QColor(255, 255, 255))
    img.save(str(img_path))
    window._open_single_image(img_path)
    return img_path


def _paint_mask_on_canvas(canvas: EditorCanvas) -> None:
    """Paint a small mask region (a 4x4 block) onto the canvas via set_mask.

    Uses the same path as detection: a grayscale QImage with non-zero pixels.
    """
    mask = QImage(canvas.image_item.pixmap().size(), QImage.Format.Format_Grayscale8)
    mask.fill(0)
    from PySide6.QtGui import QPainter

    painter = QPainter(mask)
    painter.setPen(QColor(255, 255, 255))
    # Paint a 4x4 region at (4,4)-(7,7).
    for x in range(4, 8):
        for y in range(4, 8):
            painter.drawPoint(x, y)
    painter.end()
    canvas.set_mask(mask)


class _FakeInpaintModel:
    """Fake inpaint adapter: records calls, returns a known RGB array.

    Mimics the TorchLamaModel.inpaint contract: takes (image_rgb, mask_binary)
    numpy arrays, returns an (H, W, 3) uint8 RGB array. The returned array is
    a DISTINCT buffer the test can later mutate to prove the canvas detached
    its QImage copy.
    """

    def __init__(self, fill_value: int = 7) -> None:
        self.fill_value = fill_value
        self.calls = []
        # Hold a reference to the returned array so the test can mutate it.
        self.last_returned: np.ndarray | None = None

    def load(self, model_path, device: str = "cpu") -> None:
        self.loaded_path = model_path

    def inpaint(self, image_rgb: np.ndarray, mask_binary: np.ndarray) -> np.ndarray:
        self.calls.append(
            {
                "image": image_rgb,
                "mask": mask_binary,
                "image_is_ndarray": isinstance(image_rgb, np.ndarray),
                "mask_is_ndarray": isinstance(mask_binary, np.ndarray),
            }
        )
        out = np.full(image_rgb.shape, self.fill_value, dtype=np.uint8)
        self.last_returned = out
        return out


# ---------------------------------------------------------------------------
# Test 1: action gating
# ---------------------------------------------------------------------------


@pytest.mark.gui
def test_inpaint_action_disabled_without_mask(qtbot, tmp_path) -> None:
    """Inpaint (C) is disabled when no mask is present, enabled when one is.

    Behavior 1: action state tracks page presence + mask presence + _op_running.
    """
    window = _make_window(qtbot, tmp_path)

    # No page open -> action disabled.
    assert not window.action_inpaint.isEnabled()

    # Open a page -> still disabled (no mask).
    _open_page(window, tmp_path)
    assert window.action_inpaint.isEnabled() is False

    # Paint a mask -> enabled.
    _paint_mask_on_canvas(window.canvas)
    # mask_modified is connected to _refresh_action_states (plan 05 wiring).
    window._refresh_action_states()
    assert window.action_inpaint.isEnabled() is True

    # Simulate an async op running -> disabled again.
    window._op_running = True
    window._refresh_action_states()
    assert window.action_inpaint.isEnabled() is False


# ---------------------------------------------------------------------------
# Test 2: worker dispatch (no Qt touched in the task)
# ---------------------------------------------------------------------------


@pytest.mark.gui
def test_inpaint_worker_dispatches_adapter(qtbot, tmp_path, monkeypatch) -> None:
    """The inpaint task calls the adapter with numpy arrays and returns a dict.

    Behavior 2: the worker task touches ONLY numpy + the model (no Qt objects).
    """
    window = _make_window(qtbot, tmp_path)
    _open_page(window, tmp_path)
    _paint_mask_on_canvas(window.canvas)

    fake = _FakeInpaintModel()
    monkeypatch.setattr(
        "manga_ai_studio.gui.main_window.backend_factory",
        lambda kind, backend: fake,
    )

    # Extract the same inputs the GUI thread would extract.
    image_rgb = window.canvas.get_image_numpy()
    mask_binary = np.zeros((image_rgb.shape[0], image_rgb.shape[1]), dtype=np.uint8)
    mask_binary[4:8, 4:8] = 255

    # Run the task function directly (synchronous) — no QThreadPool needed to
    # prove the task contract.
    result = window._run_inpaint_task(image_rgb, mask_binary, Path("fake.pt"), fake)

    assert isinstance(result, dict)
    assert "image" in result and "bbox" in result
    assert isinstance(result["image"], np.ndarray)
    assert result["image"].shape == image_rgb.shape
    # The adapter was called with numpy arrays (NOT QImage/QPixmap).
    assert len(fake.calls) == 1
    assert fake.calls[0]["image_is_ndarray"] is True
    assert fake.calls[0]["mask_is_ndarray"] is True


# ---------------------------------------------------------------------------
# Test 3: Pitfall-2 regression guard (.copy() discipline)
# ---------------------------------------------------------------------------


@pytest.mark.gui
def test_inpaint_result_display_uses_copy(qtbot) -> None:
    """The stored QImage is detached from the numpy buffer (RESEARCH Pitfall 2).

    Behavior 3 / regression guard: after set_image_from_numpy, mutating the
    source numpy array must NOT change the displayed image. This is the
    MangaCleaner_GPU main_window.py:245 fix (which omitted .copy()).
    """
    canvas = EditorCanvas()
    qtbot.addWidget(canvas)
    canvas.set_image(_solid_pixmap(8, QColor(0, 0, 0)))

    # Source numpy array the worker would return.
    src = np.full((8, 8, 3), 100, dtype=np.uint8)
    canvas.set_image_from_numpy(src)

    # Snapshot the displayed pixels BEFORE mutation.
    pix_before = canvas.image_item.pixmap().toImage()

    # Mutate the source array (simulating numpy GC + reuse of the buffer).
    src[:] = 250

    # Snapshot AFTER mutation.
    pix_after = canvas.image_item.pixmap().toImage()

    # The displayed image must be UNCHANGED (the .copy() detached the buffer).
    assert pix_before.pixel(0, 0) == pix_after.pixel(0, 0), (
        "Pitfall-2 regression: mutating the source numpy changed the displayed"
        " QImage — .copy() detachment is missing."
    )
    # The stored pixel should be the original fill (100), not the mutation (250).
    r = (pix_before.pixel(0, 0) >> 16) & 0xFF
    assert r == 100, f"expected original fill 100, got {r}"


# ---------------------------------------------------------------------------
# Test 4: result replaces image layer; mask stays visible
# ---------------------------------------------------------------------------


@pytest.mark.gui
def test_inpaint_replaces_image_layer(qtbot) -> None:
    """After set_image_from_numpy, the image differs + has_inpaint_result is True.

    Behavior 4: the mask overlay remains visible (UI-SPEC surface 7).
    """
    canvas = EditorCanvas()
    qtbot.addWidget(canvas)
    canvas.set_image(_solid_pixmap(8, QColor(0, 0, 0)))
    # Establish a mask so we can prove it stays visible.
    mask = QImage(8, 8, QImage.Format.Format_Grayscale8)
    mask.fill(255)
    canvas.set_mask(mask)
    assert canvas.mask_item.isVisible()

    original_pixel = canvas.image_item.pixmap().toImage().pixel(0, 0)
    result_rgb = np.full((8, 8, 3), 200, dtype=np.uint8)
    canvas.set_image_from_numpy(result_rgb)
    new_pixel = canvas.image_item.pixmap().toImage().pixel(0, 0)

    assert new_pixel != original_pixel
    assert canvas.has_inpaint_result() is True
    # Mask overlay must remain visible after inpaint (UI-SPEC surface 7).
    assert canvas.mask_item.isVisible() is True


# ---------------------------------------------------------------------------
# Test 5: progress status bar
# ---------------------------------------------------------------------------


@pytest.mark.gui
def test_inpaint_progress_status_bar(qtbot, tmp_path) -> None:
    """During the worker run, status bar reads 'Inpainting… N%' (UI-SPEC §Copy).

    Behavior 5: the 3px progress bar updates and the status-bar left field
    carries the 'Inpainting…' copy.
    """
    window = _make_window(qtbot, tmp_path)

    # Drive the progress handler directly (the worker signal would do this).
    window._on_inpaint_progress((42, "working"))

    assert "42" in window.status_bar_left.text()
    assert "Inpainting" in window.status_bar_left.text()
    assert window.progress_bar.value() == 42


# ---------------------------------------------------------------------------
# Test 6: error chip + critical dialog
# ---------------------------------------------------------------------------


@pytest.mark.gui
def test_inpaint_error_chip(qtbot, tmp_path, monkeypatch) -> None:
    """On a worker error, MainWindow shows the #7a1f1f chip + critical dialog.

    Behavior 6: the dialog copy contains 'Couldn't load the inpainting model.'
    (UI-SPEC §Copywriting).
    """
    window = _make_window(qtbot, tmp_path)

    # Capture the critical dialog text without showing a modal.
    captured = {}

    def _capture_critical(parent, title, text, *a, **k):
        captured["title"] = title
        captured["text"] = text
        return None

    monkeypatch.setattr(
        "manga_ai_studio.gui.main_window.QMessageBox.critical", _capture_critical
    )

    # Build a fake WorkerError.
    try:
        raise RuntimeError("boom")
    except RuntimeError:
        import sys

        exc_type, value, tb = sys.exc_info()
        we = WorkerError(exc_type, value, tb, (), {})

    assert window.error_chip.isHidden()
    window._on_inpaint_error(we)

    assert not window.error_chip.isHidden()
    assert "#7a1f1f" in window.error_chip.styleSheet()
    # The title carries the UI-SPEC §Copywriting copy; the body is the guidance.
    assert "Couldn't load the inpainting model." in captured["title"]
    assert "models/" in captured["text"]


# ---------------------------------------------------------------------------
# Test 7: preview hold button
# ---------------------------------------------------------------------------


@pytest.mark.gui
def test_preview_hold_button(qtbot) -> None:
    """The 'Preview (hold)' button swaps original<->inpainted on press/release.

    Behavior 7: btn_preview_hold exists; show_original(True) sets the flag and
    swaps the pixmap to the original; show_original(False) restores the result.
    """
    canvas = EditorCanvas()
    qtbot.addWidget(canvas)
    canvas.set_image(_solid_pixmap(8, QColor(10, 20, 30)))

    # No inpaint result yet -> show_original is a safe no-op on either side.
    canvas.show_original(True)
    assert canvas._showing_original is True
    canvas.show_original(False)
    assert canvas._showing_original is False

    # Now stage an inpaint result so the swap has both sides.
    result_rgb = np.full((8, 8, 3), 200, dtype=np.uint8)
    canvas.set_image_from_numpy(result_rgb)
    inpainted_pix = canvas.image_item.pixmap().toImage().pixel(0, 0)

    # Press: show the original.
    canvas.show_original(True)
    assert canvas._showing_original is True
    original_pix = canvas.image_item.pixmap().toImage().pixel(0, 0)
    # The original pixel differs from the inpainted pixel.
    assert original_pix != inpainted_pix

    # Release: restore the inpainted result.
    canvas.show_original(False)
    assert canvas._showing_original is False
    restored_pix = canvas.image_item.pixmap().toImage().pixel(0, 0)
    assert restored_pix == inpainted_pix


# ---------------------------------------------------------------------------
# Test 8: sticky P toggle
# ---------------------------------------------------------------------------


@pytest.mark.gui
def test_preview_sticky_p(qtbot, tmp_path) -> None:
    """View -> Show Original (P) is checkable + toggles show_original.

    Behavior 8: first activation -> show_original(True); second -> False.
    """
    window = _make_window(qtbot, tmp_path)

    assert window.action_show_original.isCheckable()

    calls = []
    window.canvas.show_original = lambda show: calls.append(show)  # type: ignore

    window.action_show_original.setChecked(True)
    assert calls[-1] is True

    window.action_show_original.setChecked(False)
    assert calls[-1] is False


# ---------------------------------------------------------------------------
# Test 9: no confirmation dialog (inpaint is non-destructive)
# ---------------------------------------------------------------------------


@pytest.mark.gui
def test_inpaint_no_confirmation_dialog(qtbot, tmp_path, monkeypatch) -> None:
    """Triggering Inpaint does NOT show a confirmation dialog.

    Behavior 9: inpaint is non-destructive (UI-SPEC §Copywriting) — unlike
    detect_text (which confirms Replace Mask), inpaint never calls
    QMessageBox.question.
    """
    window = _make_window(qtbot, tmp_path)
    _open_page(window, tmp_path)
    _paint_mask_on_canvas(window.canvas)

    question_calls = []
    monkeypatch.setattr(
        "manga_ai_studio.gui.main_window.QMessageBox.question",
        lambda *a, **k: question_calls.append(1),
    )
    # Also suppress the worker dispatch so the test doesn't block on a real
    # SimpleLama load — patch the factory to return a fake that errors fast.
    fake = _FakeInpaintModel()
    monkeypatch.setattr(
        "manga_ai_studio.gui.main_window.backend_factory",
        lambda kind, backend: fake,
    )
    # Patch QThreadPool.start to a no-op so no real worker runs.
    monkeypatch.setattr(
        "manga_ai_studio.gui.main_window.QThreadPool.globalInstance",
        lambda: _NoStartPool(),
    )

    window.inpaint()
    assert question_calls == [], (
        "inpaint() must not invoke QMessageBox.question — it is non-destructive"
    )


class _NoStartPool:
    """A stub QThreadPool whose start() is a no-op (prevents real worker runs)."""

    def start(self, worker, priority=0):
        return None


# ---------------------------------------------------------------------------
# Test 10: image-patch push to history (plan 06 hook)
# ---------------------------------------------------------------------------


@pytest.mark.gui
def test_inpaint_pushes_image_history(qtbot, tmp_path, monkeypatch) -> None:
    """_on_inpaint_finished pushes the BBOX patch onto the history stack.

    CR-03 gap closure: the previous test stubbed history with a ``_StubHistory``
    that only recorded (x, y, isinstance(patch, np.ndarray)) and could NOT
    catch the shape bug (the buggy code pushed the FULL image). This widened
    version uses a REAL ``HistoryManager`` (no stub on the buggy site) and
    asserts the popped patch is bbox-shaped — exactly what
    ``pop_image_undo`` + ``apply_undo_image`` expect.

    Behavior 10: when self.history is wired, push_image_action is called with
    (x, y, bbox_patch) where bbox_patch.shape[:2] == (bbox_h, bbox_w). The
    CR-03 bug would push a patch of shape (16, 16, _) for a (4, 4, 4, 4) bbox;
    this assertion catches it.
    """
    window = _make_window(qtbot, tmp_path)
    _open_page(window, tmp_path)
    _paint_mask_on_canvas(window.canvas)

    # REAL HistoryManager — no stub. This is the widening requirement: the
    # previous _StubHistory only asserted x/y/isinstance, missing the shape bug.
    window.history = HistoryManager(limit=20)

    # Build a known inpaint result + bbox that lands inside the page.
    image_rgb = window.canvas.get_image_numpy()
    result_rgb = np.full(image_rgb.shape, 123, dtype=np.uint8)
    bbox = (4, 4, 4, 4)  # x, y, w, h matching _paint_mask_on_canvas

    window._on_inpaint_finished({"image": result_rgb, "bbox": bbox})

    # Pop the undo entry — proves push_image_action was called and lets us
    # assert the pushed patch shape.
    current = window.canvas.get_image_numpy()
    popped = window.history.pop_image_undo(current)
    assert popped is not None, "history.push_image_action was not called"
    x, y, patch = popped
    assert (x, y) == (4, 4)
    assert isinstance(patch, np.ndarray)
    # CR-03 SHAPE GUARD — the load-bearing assertion that was MISSING.
    # The CR-03 bug (full image pushed) would yield patch.shape[:2] == (16, 16).
    assert patch.shape[:2] == (4, 4), (
        f"patch must be bbox-shaped (4, 4, _) — pop_image_undo reads "
        f"patch.shape[:2] as the dims and apply_undo_image writes "
        f"current[y:y+h, x:x+w]. Full-image patch corrupts the region. "
        f"Got {patch.shape}"
    )


@pytest.mark.gui
def test_inpaint_undo_roundtrip_preserves_surrounding_region(qtbot, tmp_path) -> None:
    """Ctrl+Z after inpaint writes ONLY the bbox region — surrounding art unchanged.

    CR-03 round-trip guard: builds a 16x16 page with distinct pixel values,
    runs _on_inpaint_finished with a 4x4 bbox, then simulates Ctrl+Z by
    popping the undo entry and applying it. Pixels OUTSIDE the bbox (top-left
    (0,0) and bottom-right (15,15)) must be UNCHANGED — proving apply_undo_image
    wrote only the 4x4 bbox region. The CR-03 bug (full-image patch) would
    overwrite up to a 12x12 region sourced from the wrong slice, corrupting
    these pixels.
    """
    window = _make_window(qtbot, tmp_path)
    # Build a 16x16 page where every pixel is distinct, so any corruption is
    # immediately detectable via np.array_equal on corner pixels.
    page = np.arange(16 * 16 * 3, dtype=np.uint8).reshape(16, 16, 3)
    window.canvas.set_image_from_numpy(page)
    # Snapshot the corner pixels BEFORE the inpaint — they are outside the
    # (4, 4, 4, 4) bbox and must survive the Ctrl+Z round-trip.
    tl_before = page[0, 0].copy()
    br_before = page[15, 15].copy()

    window.history = HistoryManager(limit=20)

    # Result is a distinct known pattern; bbox (4, 4, 4, 4) is the inpainted
    # region. _on_inpaint_finished slices the pre-inpaint bbox before
    # set_image_from_numpy overwrites the canvas with the result.
    result_rgb = np.full(page.shape, 200, dtype=np.uint8)
    bbox = (4, 4, 4, 4)
    window._on_inpaint_finished({"image": result_rgb, "bbox": bbox})

    # Simulate Ctrl+Z: pop the undo entry and apply it.
    current = window.canvas.get_image_numpy()
    popped = window.history.pop_image_undo(current)
    assert popped is not None
    ux, uy, upatch = popped
    window.canvas.apply_undo_image(ux, uy, upatch)

    after = window.canvas.get_image_numpy()
    # Surrounding region MUST be unchanged (the CR-03 bug would corrupt it).
    assert np.array_equal(after[0, 0], tl_before), (
        f"top-left pixel (outside bbox) was corrupted by Ctrl+Z: "
        f"before={tl_before}, after={after[0, 0]}"
    )
    assert np.array_equal(after[15, 15], br_before), (
        f"bottom-right pixel (outside bbox) was corrupted by Ctrl+Z: "
        f"before={br_before}, after={after[15, 15]}"
    )


@pytest.mark.unit
def test_inpaint_finished_push_uses_bbox_slice(qtbot, tmp_path) -> None:
    """The pushed patch is exactly (bbox_h, bbox_w, 3) for an RGB page.

    Explicit shape guard (complements test_inpaint_pushes_image_history):
    asserts the HistoryManager-recorded patch matches the bbox slice on an
    RGB page. The CR-03 bug would yield the full page shape (16, 16, 3).
    """
    window = _make_window(qtbot, tmp_path)
    _open_page(window, tmp_path, size=16)  # 16x16 RGB page
    _paint_mask_on_canvas(window.canvas)

    window.history = HistoryManager(limit=20)

    image_rgb = window.canvas.get_image_numpy()
    assert image_rgb.shape == (16, 16, 3)
    result_rgb = np.full(image_rgb.shape, 99, dtype=np.uint8)
    bbox = (4, 4, 4, 4)

    window._on_inpaint_finished({"image": result_rgb, "bbox": bbox})

    current = window.canvas.get_image_numpy()
    popped = window.history.pop_image_undo(current)
    assert popped is not None
    _x, _y, patch = popped
    assert patch.shape == (4, 4, 3), (
        f"pushed patch must be bbox-shaped (4, 4, 3) for an RGB page; "
        f"got {patch.shape} (CR-03 bug would be (16, 16, 3))"
    )


@pytest.mark.unit
def test_inpaint_clears_consumed_mask_without_pushing_mask_undo(
    qtbot, tmp_path
) -> None:
    """CR-16: _on_inpaint_finished clears the mask so it does not sit on top
    of the inpainted result, and does NOT push a spurious mask-undo entry.

    Before CR-16 the red mask overlay stayed after inpaint, visually covering
    the cleaned region and causing a subsequent inpaint to re-process the same
    area. The fix clears the mask with mask_modified blocked (the user's action
    was "inpaint", not "paint a mask", so the mask-undo stack must not gain an
    entry for the consumption).
    """
    window = _make_window(qtbot, tmp_path)
    _open_page(window, tmp_path, size=16)
    _paint_mask_on_canvas(window.canvas)
    assert window.canvas.has_mask(), "precondition: mask must be present"

    window.history = HistoryManager(limit=20)
    # Seed a baseline mask-undo count by recording one prior mask state.
    window.history.push_mask_state(window.canvas.get_mask())
    mask_undo_before = len(window.history._mask_undo) if hasattr(window.history, "_mask_undo") else None

    image_rgb = window.canvas.get_image_numpy()
    result_rgb = np.full(image_rgb.shape, 99, dtype=np.uint8)
    bbox = (4, 4, 4, 4)
    window._on_inpaint_finished({"image": result_rgb, "bbox": bbox})

    # The mask must be cleared (consumed).
    assert not window.canvas.has_mask_content(), (
        "mask overlay must be cleared after inpaint (CR-16) so it does not "
        "sit on top of the cleaned region"
    )
    # The image-undo stack gains exactly one entry (the inpaint), but the
    # mask-undo stack must NOT gain an entry for the clear.
    assert window.history.can_undo_image(), (
        "image-undo entry for the inpaint must be present"
    )
    if mask_undo_before is not None:
        # mask-undo depth unchanged (clear did not push).
        mask_undo_after = len(window.history._mask_undo)
        assert mask_undo_after == mask_undo_before, (
            f"clearing the consumed mask pushed a mask-undo entry "
            f"({mask_undo_before} -> {mask_undo_after}); the mask-undo stack "
            f"must not gain an entry for inpaint-mask consumption (CR-16)"
        )


# ---------------------------------------------------------------------------
# Bonus: compute_mask_bbox unit contract (pure numpy, no Qt)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_compute_mask_bbox_returns_xywh() -> None:
    """compute_mask_bbox returns (x, y, w, h) for a painted region or None."""
    mask = np.zeros((10, 10), dtype=np.uint8)
    assert compute_mask_bbox(mask) is None

    mask[3:6, 4:7] = 255  # rows 3-5, cols 4-6 -> w=3, h=3
    bbox = compute_mask_bbox(mask)
    assert bbox == (4, 3, 3, 3)

    # Empty / None inputs are safe.
    assert compute_mask_bbox(None) is None
    empty = np.zeros((0, 0), dtype=np.uint8)
    assert compute_mask_bbox(empty) is None


@pytest.mark.unit
def test_compute_mask_bbox_non_rectangular_uses_true_min_max() -> None:
    """CR-12: bbox of an L-shaped (non-rectangular) mask tightly encloses ALL pixels.

    The pre-CR-12 implementation used ``xs[0]``/``xs[-1]`` from ``np.where``,
    which return indices in ROW-MAJOR order — so for a mask whose horizontal
    extent varies by row, xs[0]/xs[-1] are columns of the first/last nonzero
    PIXEL, not the global min/max column. An L-shaped mask exposed this: a
    vertical strip at col 10 across all rows + a horizontal strip at the
    bottom row across cols 50-90 yielded a 1px-wide bbox at col 10 instead of
    the true 10..90 span. The fix uses min()/max() over the index arrays.
    """
    mask = np.zeros((30, 100), dtype=np.uint8)
    # Vertical strip: col 10, every row (rows 0..29).
    mask[:, 10] = 255
    # Horizontal strip: row 25, cols 50..90.
    mask[25, 50:91] = 255

    bbox = compute_mask_bbox(mask)
    # True bbox: x from col 10 to col 90 (width 81), y from row 0 to row 29
    # (height 30, since the vertical strip spans all rows). The buggy code
    # returned (10, 0, 1, 30) — correct height but 1px-wide column.
    assert bbox == (10, 0, 81, 30), (
        f"L-shaped bbox must span the full painted extent; got {bbox}"
    )

    # Every nonzero pixel must lie within the returned bbox, and the bbox
    # must be tight (each edge touched by at least one painted pixel).
    x, y, w, h = bbox
    ys, xs = np.where(mask > 0)
    assert xs.min() == x and xs.max() == x + w - 1
    assert ys.min() == y and ys.max() == y + h - 1


@pytest.mark.unit
def test_inpaint_second_pass_preserves_first_result(qtbot, tmp_path) -> None:
    """CR-13: a second inpaint composites onto the CURRENT image, not the
    pre-first-inpaint base.

    Before CR-13, ``set_image_from_numpy`` composited the bbox region onto
    ``_original_image_numpy`` (captured once, before the FIRST inpaint). A
    second inpaint of a disjoint region reverted the first region to its
    original (un-inpainted) state. The fix composites onto the live pixmap
    read via ``get_image_numpy()`` so prior inpaints survive.
    """
    window = _make_window(qtbot, tmp_path)
    canvas = window.canvas
    # Load a solid-color base image (distinctive value so we can detect reversion).
    base_img = QImage(20, 20, QImage.Format.Format_RGB32)
    base_img.fill(QColor(10, 20, 30))
    canvas.set_image(QPixmap.fromImage(base_img))
    QApplication.processEvents()

    # Simulate inpaint of region A (bbox 2,2,4,4): replace that region with a
    # distinctive "inpainted" color.
    inpaint_a = canvas.get_image_numpy().copy()
    inpaint_a[2:6, 2:6] = np.array([200, 100, 50], dtype=np.uint8)
    canvas.set_image_from_numpy(inpaint_a, bbox=(2, 2, 4, 4))
    QApplication.processEvents()
    after_a = canvas.get_image_numpy()
    # Region A now reflects the inpaint.
    assert tuple(after_a[3, 3]) == (200, 100, 50), "region A not inpainted on pass 1"

    # Simulate a second inpaint of disjoint region B (bbox 10,10,4,4) onto the
    # CURRENT (already-A-inpainted) image.
    current = canvas.get_image_numpy().copy()
    current[10:14, 10:14] = np.array([90, 190, 20], dtype=np.uint8)
    canvas.set_image_from_numpy(current, bbox=(10, 10, 4, 4))
    QApplication.processEvents()
    after_b = canvas.get_image_numpy()

    # Region B reflects the second inpaint.
    assert tuple(after_b[11, 11]) == (90, 190, 20), "region B not inpainted on pass 2"
    # CR-13: region A MUST still reflect the FIRST inpaint (not reverted to base).
    assert tuple(after_b[3, 3]) == (200, 100, 50), (
        "region A was reverted to base on second inpaint (CR-13 regressed)"
    )

    # The before/after preview original is still the pre-any-inpaint base.
    assert canvas._original_image_numpy is not None
    assert tuple(canvas._original_image_numpy[3, 3]) == (10, 20, 30), (
        "preview original should remain the pre-first-inpaint base"
    )


# ===========================================================================
# quick-260927-gde — in-worker post-inpaint denoise (Task 2)
# ===========================================================================


def _grain_page_16x() -> np.ndarray:
    """A 128x128 channel-identical grain page (denoise on it is ms-fast)."""
    rng = np.random.default_rng(11)
    plane = np.clip(190 + rng.normal(0.0, 14.0, (128, 128)).astype(np.int16), 0, 255).astype(np.uint8)
    return np.stack([plane, plane, plane], axis=-1)


def _page_mask(page: np.ndarray) -> np.ndarray:
    """The 48x48 inpaint block the worker tests paint."""
    mask = np.zeros(page.shape[:2], dtype=np.uint8)
    mask[40:88, 40:88] = 255
    return mask


def _run_inpaint_on_page(window: MainWindow, page: np.ndarray, model) -> dict:
    """Drive the 7-arg worker form directly: the page's mask rides
    manual_bin (a 48x48 block), profile from the window."""
    return window._run_inpaint_task(
        page.copy(),
        [],              # boxes_snapshot
        _page_mask(page),  # manual_bin
        np.zeros(page.shape[:2], dtype=np.uint8),  # erase_bin
        (2048, 2048),    # max_size
        "fake.pt",       # model_path
        model,           # model
    )


class _NoisyInpaintModel(_FakeInpaintModel):
    """_FakeInpaintModel family member: the "inpainted" output is seeded
    GRAIN around fill_value instead of a constant — a post-inpaint denoise
    has real noise to remove (a constant region denoises to itself, which
    would false-negative the toggle-on assertion)."""

    def inpaint(self, image_rgb: np.ndarray, mask_binary: np.ndarray) -> np.ndarray:
        self.calls.append({"image": image_rgb, "mask": mask_binary})
        rng = np.random.default_rng(23)
        out = np.clip(
            np.full(image_rgb.shape, self.fill_value, dtype=np.int16)
            + rng.normal(0, 15.0, image_rgb.shape).astype(np.int16),
            0,
            255,
        ).astype(np.uint8)
        self.last_returned = out
        return out


@pytest.mark.gui
def test_inpaint_worker_denoises_inpaint_region_when_enabled(
    qtbot, tmp_path
) -> None:
    """Toggle on (the default): the worker output differs from a toggle-off
    run inside the inpainted region and stays byte-identical far outside it."""
    window = _make_window(qtbot, tmp_path)
    page = _grain_page_16x()
    model = _NoisyInpaintModel(fill_value=190)

    window.detection_body.denoise_checkbox.setChecked(True)
    result_on = _run_inpaint_on_page(window, page, model)
    window.detection_body.denoise_checkbox.setChecked(False)
    result_off = _run_inpaint_on_page(window, page, model)

    img_on = result_on["image"]
    img_off = result_off["image"]
    assert img_on.shape == img_off.shape == page.shape

    # Inside the mask core: the denoised run differs from the raw inpaint.
    core = np.zeros(page.shape[:2], dtype=bool)
    core[44:84, 44:84] = True
    assert not np.array_equal(img_on[core], img_off[core]), (
        "the denoise must alter the inpainted region when enabled"
    )
    # Far outside the grown+faded mask: byte-identical to the legacy result.
    outer = np.ones(page.shape[:2], dtype=bool)
    outer[30:98, 30:98] = False
    assert np.array_equal(img_on[outer], img_off[outer]), (
        "pixels outside the inpaint region must never be touched"
    )


@pytest.mark.gui
def test_inpaint_worker_fill_only_run_skips_denoise(qtbot, tmp_path) -> None:
    """fill_only=True: the output is byte-identical to the legacy fill-only
    result — the guard proves the denoise never runs on a fill pass."""
    window = _make_window(qtbot, tmp_path)
    window.detection_body.denoise_checkbox.setChecked(True)  # ON, and still skipped
    page = _grain_page_16x()

    result = window._run_inpaint_task(
        page.copy(),
        [],              # boxes_snapshot
        _page_mask(page),
        np.zeros(page.shape[:2], dtype=np.uint8),
        (2048, 2048),
        "fake.pt",
        _FakeInpaintModel(fill_value=7),
        fill_only=True,
    )

    # The fill-only return zeroes the inpaint plane, so the expected legacy
    # output is the page itself (no fill specs either — boxes_snapshot empty).
    assert result["image"].shape == page.shape
    assert np.array_equal(result["image"], page), (
        "a fill-only run with empty fill specs must stay byte-identical"
    )
    assert result.get("mode") == "fill_only"


@pytest.mark.gui
def test_inpaint_worker_toggle_off_is_byte_identical_to_legacy(
    qtbot, tmp_path
) -> None:
    """Toggle off: the worker output is byte-identical to the pre-task
    behavior — no accidental denoise (also pins the ON default not leaking
    into tests that never touched the checkbox)."""
    window = _make_window(qtbot, tmp_path)
    window.detection_body.denoise_checkbox.setChecked(False)
    page = _grain_page_16x()
    model = _FakeInpaintModel(fill_value=7)

    result = _run_inpaint_on_page(window, page, model)

    # Legacy shape: inpaint_patches whole-page fast path -> fake fills the
    # whole page with 7, halo-limited to the mask.
    from manga_ai_studio.core.inpaint_patching import inpaint_patches

    legacy, _ = inpaint_patches(
        page.copy(), _page_mask(page), (2048, 2048), lambda rgb, m: model.inpaint(rgb, m)
    )
    assert np.array_equal(result["image"], legacy), (
        "a disabled toggle must leave the inpaint result byte-identical"
    )


@pytest.mark.gui
def test_inpaint_worker_denoise_failure_keeps_inpaint_result(
    qtbot, tmp_path, monkeypatch
) -> None:
    """A denoise hiccup must never fail a finished inpaint: the patched
    core helper raises, the worker logs and returns the UNdenoised page."""
    window = _make_window(qtbot, tmp_path)
    window.detection_body.denoise_checkbox.setChecked(True)
    page = _grain_page_16x()
    model = _FakeInpaintModel(fill_value=7)

    def _boom(*args, **kwargs):
        raise RuntimeError("denoise exploded")

    # main_window binds the helper by name at import; the wiring pin must
    # patch THAT name (the one the worker resolves) — patching the core
    # module attribute alone would never be reached.
    monkeypatch.setattr(
        "manga_ai_studio.gui.main_window.denoise_inpaint_region", _boom
    )
    monkeypatch.setattr(
        "manga_ai_studio.core.image_ops.denoise_inpaint_region", _boom
    )
    result = _run_inpaint_on_page(window, page, model)

    from manga_ai_studio.core.inpaint_patching import inpaint_patches

    legacy, _ = inpaint_patches(
        page.copy(), _page_mask(page), (2048, 2048), lambda rgb, m: model.inpaint(rgb, m)
    )
    assert np.array_equal(result["image"], legacy), (
        "the inpaint result must survive a denoise failure untouched"
    )
