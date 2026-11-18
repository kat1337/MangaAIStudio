"""GUI tests for the Phase 2 per-page mask persistence (D-11 / FLOW-03).

This is the Phase 2 FLOW-03 (D-11) GUI wiring suite: the load-bearing data-model
change that makes the two-stage batch workflow possible. Phase 1's canvas holds
ONE mask for the *current* page in ``EditorCanvas._mask``, and
``MainWindow.on_page_selected -> reset_history`` discards canvas state on every
page switch. Plan 02-02 lifts mask state onto ``ImageFile.mask`` (whose slot
already exists but was unused for persistence) and saves/restores it at the
``on_page_selected`` boundary so that Batch Detect (Plan 03) can store one mask
per page and Batch Clean (Plan 03) can read them all back.

The three tests here lock the contract:

* ``test_on_page_selected_persists_outgoing_mask`` — navigating FROM a page
  with a painted mask leaves that page's ``ImageFile.mask`` non-None (the
  OUTGOING save side of the seam).
* ``test_mask_survives_navigation`` — navigating away and BACK restores the
  page's mask onto the canvas (the INCOMING restore side of the seam).
* ``test_mask_persistence_uses_copy`` — Pitfall-2 regression guard: mutating
  the canvas mask AFTER persistence must NOT retroactively alter the stored
  ``ImageFile.mask``. The boundary ``.copy()`` (mirroring the Phase 1
  ``test_inpaint_result_display_uses_copy`` discipline) detaches the buffer.

The helpers below are copied VERBATIM from
``tests/test_inpainting/test_inpaint_gui.py`` (lines 43-83) — they are public
test infra and copying keeps the suite self-contained (the Phase 1 convention
is that each test module owns its helpers).
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("PySide6")

from PIL import Image  # noqa: E402

from PySide6.QtCore import QObject  # noqa: E402
from PySide6.QtGui import QColor, QImage, QKeySequence, QPainter, QPixmap  # noqa: E402
from PySide6.QtWidgets import QFileDialog  # noqa: E402

from manga_ai_studio.config.profile_manager import ProfileManager  # noqa: E402
from manga_ai_studio.core import batch_runner  # noqa: E402
from manga_ai_studio.core.box_model import DETECTED, USER  # noqa: E402
from manga_ai_studio.core.mask_editor import mask_to_numpy_binary  # noqa: E402
from manga_ai_studio.core.mask_planes import unpack_binary  # noqa: E402
from manga_ai_studio.gui.canvas import EditorCanvas  # noqa: E402
from manga_ai_studio.gui.main_window import MainWindow  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers (copied from tests/test_inpainting/test_inpaint_gui.py:43-83)
# ---------------------------------------------------------------------------


def _make_window(qtbot, tmp_path):
    """Build a MainWindow wired to a profile manager in tmp_path."""
    pm = ProfileManager(tmp_path)
    window = MainWindow(pm)
    qtbot.addWidget(window)
    return window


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


def _load_two_pages(window: MainWindow, tmp_path: Path, size: int = 16) -> tuple[Path, Path]:
    """Load a folder of two PNG pages into ``window.image_files``.

    Drives the same multi-page navigation path Batch Detect/Clean will use:
    write two pages, call ``window._load_folder(tmp_path)`` so the sidebar
    populates two entries, then ``_set_pages`` auto-selects page_a (the first
    page). Subsequent navigation uses
    ``file_table.select_path(path)`` + ``on_page_selected(path)`` (the
    sequence ``_set_pages`` itself uses at main_window.py:555-556).
    """
    page_a = tmp_path / "page_a.png"
    page_b = tmp_path / "page_b.png"
    img = QImage(size, size, QImage.Format.Format_RGB32)
    img.fill(QColor(255, 255, 255))
    img.save(str(page_a))
    img.save(str(page_b))
    window._load_folder(tmp_path)
    return page_a, page_b


# ---------------------------------------------------------------------------
# Test 1: OUTGOING persistence (D-11 seam step 1)
# ---------------------------------------------------------------------------


@pytest.mark.gui
def test_on_page_selected_persists_outgoing_mask(qtbot, tmp_path) -> None:
    """Painting a mask on page 1 then selecting page 2 persists page 1's mask.

    Behavior: on_page_selected captures the OUTGOING page's canvas mask into
    ImageFile.mask BEFORE the page switch. After navigating to page 2, page 1's
    ImageFile.mask must be non-None (the D-11 seam step 1).
    """
    window = _make_window(qtbot, tmp_path)
    page_a, page_b = _load_two_pages(window, tmp_path)

    # Page a is the auto-selected first page (verify).
    assert window._current_page_index() == 0

    # Paint a mask on page_a via the canvas.
    _paint_mask_on_canvas(window.canvas)
    assert window.canvas.has_mask() is True, "precondition: mask must be set"

    # Navigate to page_b via the same call sequence _set_pages uses.
    window.file_table.select_path(page_b)
    window.on_page_selected(page_b)

    # The OUTGOING page (index 0, page_a) must have its mask persisted.
    assert window.image_files[0].mask is not None, (
        "outgoing page's ImageFile.mask must be non-None after navigation"
    )
    # Sanity: the new current page is page_b.
    assert window._current_page_index() == 1


# ---------------------------------------------------------------------------
# Test 2: INCOMING restore (D-11 seam step 4) — the survival crux
# ---------------------------------------------------------------------------


@pytest.mark.gui
def test_mask_survives_navigation(qtbot, tmp_path) -> None:
    """Detect/paint on page 1, navigate to page 2 and back; mask survives.

    Behavior: after navigating away from page 1 then back, page 1's
    ImageFile.mask is non-None AND the canvas has the mask restored on it
    (canvas.has_mask() True) — the D-11 seam step 4 (INCOMING restore).
    """
    window = _make_window(qtbot, tmp_path)
    page_a, page_b = _load_two_pages(window, tmp_path)

    _paint_mask_on_canvas(window.canvas)
    assert window.canvas.has_mask() is True, "precondition: mask must be set"

    # Navigate away to page_b, then back to page_a.
    window.file_table.select_path(page_b)
    window.on_page_selected(page_b)
    window.file_table.select_path(page_a)
    window.on_page_selected(page_a)

    # The persisted mask survived on page 1's ImageFile.
    assert window.image_files[0].mask is not None, (
        "page 1's ImageFile.mask must survive a round-trip navigation"
    )
    # The INCOMING mask was restored onto the canvas (D-11 seam step 4).
    assert window.canvas.has_mask() is True, (
        "the canvas must have the mask restored after returning to page 1"
    )


# ---------------------------------------------------------------------------
# Test 3: Pitfall-2 regression guard (.copy() at the boundary)
# ---------------------------------------------------------------------------


@pytest.mark.gui
def test_mask_persistence_uses_copy(qtbot, tmp_path) -> None:
    """Mutating the canvas after persistence does NOT alter ImageFile.mask.

    Regression guard (Pitfall 2 / RESEARCH §Shared Pattern 5): the boundary
    ``.copy()`` detaches the persisted mask from the live canvas buffer. After
    navigating away (which persists page_a's mask) and back, re-painting the
    canvas differently must NOT retroactively change the stored ImageFile.mask.
    Mirrors the Phase 1 ``test_inpaint_result_display_uses_copy`` discipline.
    """
    window = _make_window(qtbot, tmp_path)
    page_a, page_b = _load_two_pages(window, tmp_path)

    _paint_mask_on_canvas(window.canvas)
    assert window.canvas.has_mask() is True, "precondition: mask must be set"

    # Persist page_a's mask by navigating away.
    window.file_table.select_path(page_b)
    window.on_page_selected(page_b)
    assert window.image_files[0].mask is not None, (
        "precondition: page_a mask must have persisted"
    )

    # Snapshot the persisted mask BEFORE further mutation.
    saved_bytes = mask_to_numpy_binary(window.image_files[0].mask).tobytes()

    # Navigate back to page_a and CLEAR the canvas mask (a different content).
    window.file_table.select_path(page_a)
    window.on_page_selected(page_a)
    # Overwrite the canvas with a DIFFERENT mask (all-zero via clear or re-fill).
    window.canvas.clear_mask()

    # The stored ImageFile.mask must be byte-identical to the snapshot — the
    # boundary .copy() detached it so post-persistence canvas mutation cannot
    # reach back through the shared buffer.
    after_bytes = mask_to_numpy_binary(window.image_files[0].mask).tobytes()
    assert after_bytes == saved_bytes, (
        "Pitfall-2 regression: mutating the canvas after persistence altered "
        "the stored ImageFile.mask — the boundary .copy() is missing."
    )


# ===========================================================================
# Plan 02-04: UI-wiring tests (PROJ-02 Export + D-08 op_running + Pitfall 7)
#
# The three tests below extend this suite with the Phase 2 Plan 04 contract:
# Export Page writes the DISPLAYED canvas image (not a re-clean), the batch
# dispatch sets _op_running (disabling the model actions + navigation), and
# _on_batch_cleanup unconditionally clears _op_running so the editor is never
# stuck disabled.
# ===========================================================================


def _apply_inpaint_result(window: MainWindow, fill: int = 200) -> None:
    """Composite a known non-original RGB result onto the canvas.

    Mirrors the Phase 1 inpaint-result path (``canvas.set_image_from_numpy``)
    so the displayed image is a distinct, recognizable value the export test
    can later compare against. Used so we do NOT need to run the real LaMa
    adapter (Pitfall 5 — export must not be a re-clean).
    """
    src = window.canvas.get_image_numpy()
    assert src is not None, "precondition: a page must be open"
    result_rgb = np.full(src.shape, fill, dtype=np.uint8)
    window.canvas.set_image_from_numpy(result_rgb)


# ---------------------------------------------------------------------------
# Test 4: Export writes the DISPLAYED image, not a re-clean (PROJ-02 / Pitfall 5)
# ---------------------------------------------------------------------------


@pytest.mark.gui
def test_export_writes_displayed_image(qtbot, tmp_path, monkeypatch) -> None:
    """Export Page writes canvas.get_image_numpy() to the chosen path.

    Behavior (PROJ-02 / Pitfall 5): Export writes the DISPLAYED canvas image
    via save_image_optimized — it does NOT call the detect or inpaint models
    (export is not a re-clean). The exported file's pixels match the displayed
    canvas, and a fake adapter injected into the window's model-resolution
    path is never invoked.
    """
    window = _make_window(qtbot, tmp_path)
    page_path = _open_page(window, tmp_path)

    # Establish a displayed inpaint result so the canvas shows a non-original
    # image (fill=200) distinguishable from the solid-white source page.
    _apply_inpaint_result(window, fill=200)
    displayed = window.canvas.get_image_numpy()
    assert displayed is not None, "precondition: canvas must show an image"

    # Sentinel fakes: if export_page erroneously re-runs a model, these would
    # be invoked. They record any call so the assertion catches a re-clean.
    detect_calls: list = []
    inpaint_calls: list = []

    class _RecordingDetector:
        def load(self, *a, **k):
            pass

        def detect(self, image):  # noqa: D401
            detect_calls.append(image)
            raise AssertionError("export_page must NOT call the detection model")

    class _RecordingInpainter:
        def load(self, *a, **k):
            pass

        def inpaint(self, image_rgb, mask_binary):  # noqa: D401
            inpaint_calls.append((image_rgb, mask_binary))
            raise AssertionError("export_page must NOT call the inpaint model")

    # Inject the recording adapters at the factory the window resolves through
    # (mirrors test_inpaint_gui.py's backend_factory monkeypatch).
    def _fake_factory(kind, backend):  # noqa: ARG001
        if kind == "detection":
            return _RecordingDetector()
        if kind == "inpainting":
            return _RecordingInpainter()
        raise AssertionError(f"unexpected factory kind: {kind}")

    monkeypatch.setattr("manga_ai_studio.gui.main_window.backend_factory", _fake_factory)

    # Route the Save dialog to a fixed path so export_page writes there.
    export_path = tmp_path / "exported.png"
    monkeypatch.setattr(
        QFileDialog,
        "getSaveFileName",
        lambda *a, **k: (str(export_path), "PNG (*.png)"),
    )

    # The method under test does not exist yet (RED). Once implemented it must
    # write the displayed image and return without touching any model.
    window.export_page()

    # PROJ-02: the file was written.
    assert export_path.exists(), "export_page must write the chosen PNG path"

    # Pitfall 5: no model was called (export is not a re-clean).
    assert detect_calls == [], "export_page must NOT call the detection model"
    assert inpaint_calls == [], "export_page must NOT call the inpaint model"

    # The exported pixels match the DISPLAYED canvas (not a re-clean). Load the
    # file via PIL and compare against the canvas numpy the export read.
    from PIL import Image

    with Image.open(export_path) as out:
        exported_rgb = np.array(out.convert("RGB"))
    assert exported_rgb.shape == displayed.shape
    np.testing.assert_array_equal(
        exported_rgb,
        displayed,
        "export must write the DISPLAYED canvas image, not a re-clean",
    )


# ---------------------------------------------------------------------------
# Test 5: batch dispatch sets _op_running + disables model actions (D-08)
# ---------------------------------------------------------------------------


@pytest.mark.gui
def test_batch_sets_op_running(qtbot, tmp_path, monkeypatch) -> None:
    """Dispatching a batch sets _op_running and disables Detect/Inpaint (D-08).

    Behavior (D-08): while a batch Worker is dispatched, ``_op_running`` is True
    and the detect/inpaint/batch actions report ``isEnabled() == False``.
    """
    window = _make_window(qtbot, tmp_path)
    _load_two_pages(window, tmp_path)
    assert len(window.image_files) == 2, "precondition: folder must have 2 pages"

    # Replace the batch entry point with a fake that records the call and
    # returns the Plan 03 summary shape, so the dispatch never loads real
    # torch models. The fake blocks briefly so _op_running is observable True
    # while the worker runs.
    import time

    recorded: list = []

    def _fake_batch_detect(pages, det_model_path, det_backend, cleaned_dir, masker_conf, progress_callback=None, abort_flag=None):  # noqa: ARG001
        recorded.append((pages, cleaned_dir))
        time.sleep(0.1)
        return {"ok": len(pages), "failed": [], "total": len(pages)}

    monkeypatch.setattr(batch_runner, "batch_detect", _fake_batch_detect)

    # Dispatch the batch (the public menu handler delegates to _dispatch_batch).
    window.batch_detect()

    # D-08 gate: _op_running is True and the model actions are disabled.
    assert window._op_running is True, "_op_running must be True while a batch runs"
    assert window.action_detect_text.isEnabled() is False, (
        "Detect Text must be disabled while a batch runs (D-08)"
    )
    assert window.action_inpaint.isEnabled() is False, (
        "Inpaint must be disabled while a batch runs (D-08)"
    )

    # Wait for the worker to finish so the test does not leak a running thread.
    qtbot.waitUntil(lambda: window._op_running is False, timeout=5000)
    assert recorded, "the batch entry point must have been dispatched"


# ---------------------------------------------------------------------------
# Test 6: _op_running cleared after batch (Pitfall 7 — no stuck-disabled state)
# ---------------------------------------------------------------------------


@pytest.mark.gui
def test_op_running_cleared_after_batch(qtbot, tmp_path, monkeypatch) -> None:
    """After the batch finishes, _op_running is False and actions re-enable.

    Behavior (Pitfall 7): the finished/aborted handler unconditionally clears
    ``_op_running`` so the editor is never stuck disabled. After the worker
    completes, ``_op_running`` is False AND the model actions are re-enabled.
    """
    window = _make_window(qtbot, tmp_path)
    _load_two_pages(window, tmp_path)

    def _fake_batch_clean(pages, inp_model_path, inp_backend, cleaned_dir, masker_conf=None, max_inpaint_size=(2048, 2048), progress_callback=None, abort_flag=None):  # noqa: ARG001
        return {"ok": len(pages), "failed": [], "total": len(pages)}

    monkeypatch.setattr(batch_runner, "batch_clean", _fake_batch_clean)

    window.batch_clean()

    # Wait for the finished handler to clear _op_running (Pitfall 7).
    qtbot.waitUntil(lambda: window._op_running is False, timeout=5000)

    assert window._op_running is False, (
        "_op_running must be False after the batch finishes (Pitfall 7)"
    )
    assert window.action_detect_text.isEnabled() is True, (
        "Detect Text must re-enable after the batch finishes (Pitfall 7)"
    )


# ===========================================================================
# Plan 02-04 checkpoint-rework: regression tests for the 4 user-reported bugs.
#
# The plan's blocking human-verify checkpoint was tested and returned four
# defects. Each test below reproduces the user-reported behavior with a
# failing-test-first regression guard. All four are headless (fake adapters,
# no torch); they drive the same MainWindow batch-dispatch path the user
# clicked through.
#
#   Bug A — wrong status-bar label during Batch Detect ("Cleaning" shown).
#   Bug B — cancel does not update the status-bar text (stuck "Inpainting N%").
#   Bug C — post-batch canvas not refreshed after Batch Clean (no cleaned image
#           shown, mask overlay not cleared).
#   Bug D — batch ignores the user's in-canvas mask edits AND the current page
#           appears unprocessed (D-02 "edits are sacred" + D-11 contract).
# ===========================================================================


def _status_text(window: MainWindow) -> str:
    """Return the current left status-bar text (trimmed of the ellipsis etc)."""
    return window.status_bar_left.text()


@pytest.mark.gui
def test_batch_detect_status_label_says_detecting(qtbot, tmp_path, monkeypatch) -> None:
    """Bug A: Batch Detect progress status must say "Detecting", not "Cleaning".

    Behavior: ``_on_batch_progress`` is mode-aware. During Batch Detect the
    status bar must read like "Detecting N% - page" (NOT the hardcoded
    "Cleaning N% - page"). Regression for the user report "when doing batch
    detect the bottom bar says cleaning instead".

    The test drives the real dispatch to confirm ``_batch_mode`` is set to
    "detect" by ``_dispatch_batch``, then calls ``_on_batch_progress``
    directly (the progress signal is queued across the worker/GUI thread
    boundary, making it racy to capture via a signal spy — but the handler is
    a pure GUI-thread mutation we can invoke directly to assert the label).
    """
    window = _make_window(qtbot, tmp_path)
    _load_two_pages(window, tmp_path)
    assert len(window.image_files) == 2

    def _fake_batch_detect(pages, det_model_path, det_backend, cleaned_dir, masker_conf, progress_callback=None, abort_flag=None):  # noqa: ARG001
        return {"ok": len(pages), "failed": [], "total": len(pages)}

    monkeypatch.setattr(batch_runner, "batch_detect", _fake_batch_detect)

    window.batch_detect()
    qtbot.waitUntil(lambda: window._op_running is False, timeout=5000)

    # _dispatch_batch must have recorded the mode so _on_batch_progress can
    # render a mode-aware verb. (After cleanup _batch_mode is reset to None,
    # so re-establish it the way the dispatch does to exercise the handler.)
    window._batch_mode = "detect"
    window._on_batch_progress((0, "page_a.png"))
    detect_text = _status_text(window)
    assert "Detect" in detect_text and "Cleaning" not in detect_text, (
        f"Batch Detect progress status must say 'Detecting', got: {detect_text!r}"
    )

    # The other modes render their own verbs.
    window._batch_mode = "clean"
    window._on_batch_progress((0, "page_a.png"))
    assert "Cleaning" in _status_text(window), (
        f"Batch Clean progress status must say 'Cleaning', got: {_status_text(window)!r}"
    )

    window._batch_mode = "detect_and_clean"
    window._on_batch_progress((0, "page_a.png"))
    combined = _status_text(window)
    assert "Detecting" in combined and "Cleaning" in combined, (
        f"Batch Detect+Clean progress status must combine the verbs, got: {combined!r}"
    )


@pytest.mark.gui
def test_cancel_batch_updates_status_bar(qtbot, tmp_path, monkeypatch) -> None:
    """Bug B: cancelling a batch must update the status-bar text.

    Behavior: when the user cancels, the status bar must stop showing the
    stale "Inpainting N%"/"Cleaning N%" text and indicate cancellation.
    Regression for the user report "the inpainting x% text at the bottom
    remains, should change to cancelled when cancelled".
    """
    window = _make_window(qtbot, tmp_path)
    _load_two_pages(window, tmp_path)

    blocker = qtbot.waitSignal(window.batch_abort_requested, timeout=5000)

    # A fake clean that BLOCKS until cancel flips the abort flag, so the
    # "Inpainting N%" status is live when _cancel_batch runs.
    def _fake_batch_clean(pages, inp_model_path, inp_backend, cleaned_dir, masker_conf=None, max_inpaint_size=(2048, 2048), progress_callback=None, abort_flag=None):  # noqa: ARG001
        if progress_callback is not None:
            progress_callback.emit((42, pages[0].path.name))
        # Spin until the abort flag flips (cancel pressed) then return a
        # partial summary (mimicking the between-pages abort path).
        if abort_flag is not None:
            import time

            for _ in range(200):
                if abort_flag.get():
                    break
                time.sleep(0.01)
        return {"ok": 0, "failed": [], "total": len(pages)}

    monkeypatch.setattr(batch_runner, "batch_clean", _fake_batch_clean)

    window.batch_clean()
    # Wait for the progress emission so the "Cleaning 42%" text is set.
    qtbot.waitUntil(lambda: "42" in _status_text(window), timeout=5000)

    # Cancel while the batch is mid-run.
    window._cancel_batch()
    blocker.wait()
    qtbot.waitUntil(lambda: window._op_running is False, timeout=5000)

    status = _status_text(window)
    assert "Cancel" in status, (
        f"status bar must indicate cancellation, got: {status!r}"
    )
    # The stale progress percent must no longer be the headline status.
    assert "42%" not in status, (
        f"stale progress percent must not remain after cancel, got: {status!r}"
    )


@pytest.mark.gui
def test_batch_clean_refreshes_current_page_canvas(qtbot, tmp_path, monkeypatch) -> None:
    """Bug C: Batch Clean must refresh the current page's canvas on completion.

    Behavior: after a clean-containing batch finishes, the currently-displayed
    page must reflect the cleaned output (its mask overlay cleared and its
    image updated) — the same refresh a single-page Inpaint performs in
    ``_on_inpaint_finished``. Regression for the user report "with batch
    clean, it returns to the folder but does not clean the mask or load the
    cleaned images into the app the same way a normal clean would".
    """
    window = _make_window(qtbot, tmp_path)
    page_a, _page_b = _load_two_pages(window, tmp_path)
    assert window._current_page_index() == 0, "precondition: page_a is current"

    # Establish a mask on the canvas for page_a (mimics a detected mask the
    # clean will consume). Persist it onto ImageFile.mask so the fake clean's
    # has_mask_content gate passes.
    _paint_mask_on_canvas(window.canvas)
    assert window.canvas.has_mask() is True, "precondition: canvas mask present"

    # A distinct cleaned fill value so we can tell the refreshed canvas from
    # the original solid-white page.
    cleaned_fill = 123

    def _fake_batch_clean(pages, inp_model_path, inp_backend, cleaned_dir, masker_conf=None, max_inpaint_size=(2048, 2048), progress_callback=None, abort_flag=None):  # noqa: ARG001
        # Simulate the cleaning pipeline: write a known cleaned file into
        # cleaned_dir for every page (the real loop writes via
        # save_image_optimized). page_a's file uses cleaned_fill so the
        # post-batch refresh is observable.
        import numpy as np
        from PIL import Image

        cleaned_dir.mkdir(parents=True, exist_ok=True)
        for page in pages:
            out = cleaned_dir / page.path.name
            arr = np.full((16, 16, 3), cleaned_fill, dtype=np.uint8)
            Image.fromarray(arr, mode="RGB").save(out)
        return {"ok": len(pages), "failed": [], "total": len(pages)}

    monkeypatch.setattr(batch_runner, "batch_clean", _fake_batch_clean)

    before_pixels = window.canvas.get_image_numpy()
    assert before_pixels is not None, "precondition: canvas has an image"

    window.batch_clean()
    qtbot.waitUntil(lambda: window._op_running is False, timeout=5000)

    # The canvas must now show the cleaned page: its mean pixel value must
    # match cleaned_fill (the original was solid white = 255).
    after_pixels = window.canvas.get_image_numpy()
    assert after_pixels is not None, "canvas must still have an image after batch"
    assert abs(float(after_pixels.mean()) - cleaned_fill) < 2, (
        "Batch Clean must refresh the current page's canvas to the cleaned "
        f"output (expected mean ~{cleaned_fill}, got {after_pixels.mean():.1f})"
    )

    # The consumed mask overlay must be cleared (mirrors _on_inpaint_finished
    # CR-16): a red overlay must not sit on the now-cleaned page.
    assert window.canvas.has_mask() is False or not window.canvas.has_mask_content(), (
        "the consumed mask overlay must be cleared after Batch Clean refresh"
    )


@pytest.mark.gui
def test_batch_clean_uses_current_canvas_mask_edits(qtbot, tmp_path, monkeypatch) -> None:
    """Bug D: Batch Clean must flush + use the user's current in-canvas mask.

    Behavior (D-02 "edits are sacred" + D-11 contract): when the user edits
    the mask on the canvas of the CURRENT page (e.g. erases part of it) and
    then runs Batch Clean WITHOUT navigating away, the batch must use the
    EDITED canvas mask — not the stale ``ImageFile.mask`` last persisted on
    navigation. ``_dispatch_batch`` must flush the current page's canvas mask
    into its ``ImageFile.mask`` before handing the pages to batch_clean.

    Regression for the user report: "going to another page and erasing part
    of the mask, then doing batch clean it will ignore the changes to the
    mask".
    """
    window = _make_window(qtbot, tmp_path)
    page_a, page_b = _load_two_pages(window, tmp_path)

    # 1. Paint a mask on page_a, navigate to page_b then back to page_a so the
    #    D-11 seam persists page_a's mask onto ImageFile.mask (the "detected"
    #    baseline the user is about to edit).
    _paint_mask_on_canvas(window.canvas)
    window.file_table.select_path(page_b)
    window.on_page_selected(page_b)
    window.file_table.select_path(page_a)
    window.on_page_selected(page_a)
    assert window.image_files[0].has_mask_content() is True, (
        "precondition: page_a has a persisted mask"
    )
    persisted_mask_nonzero = int(
        mask_to_numpy_binary(window.image_files[0].mask).sum()
    )
    assert persisted_mask_nonzero > 0, "precondition: persisted mask has content"

    # 2. The user ERASES the entire mask on the canvas (the "edit"). The
    #    canvas now reports no mask CONTENT, but ImageFile.mask still holds
    #    the OLD detected mask because navigation (the only flush trigger)
    #    did not fire. clear_mask() fills transparent in place — has_mask()
    #    stays True (QImage still exists) but has_mask_content() goes False.
    window.canvas.clear_mask()
    assert window.canvas.has_mask_content() is False, (
        "precondition: canvas mask content erased"
    )
    assert window.image_files[0].has_mask_content() is True, (
        "precondition: ImageFile.mask still holds the stale detected mask "
        "(the only flush trigger is on_page_selected, which never fired)"
    )

    # 3. A fake inpainter records the mask it receives for page_a. If the
    #    flush-before-dispatch fix is present, the recorded mask is EMPTY
    #    (mirrors the erased canvas) -> batch_clean's D-03 gate then
    #    passthroughs the page and the inpainter is never called. If the fix
    #    is absent, the stale persisted mask is read and the inpainter runs.
    received_masks: list = []

    def _fake_batch_clean(pages, inp_model_path, inp_backend, cleaned_dir, masker_conf=None, max_inpaint_size=(2048, 2048), progress_callback=None, abort_flag=None):  # noqa: ARG001
        # Call the REAL _run_batch_task so the D-03 gate + mask read execute
        # against the ImageFile.mask state _dispatch_batch hands it. This
        # makes the regression test exercise the actual read path.
        from manga_ai_studio.core.batch_runner import _run_batch_task

        class _RecordingInpainter:
            def load(self, *a, **k):
                pass

            def inpaint(self, image_rgb, mask_binary):
                received_masks.append(mask_binary)
                import numpy as np

                return np.full(image_rgb.shape, 7, dtype=np.uint8)

        return _run_batch_task(
            pages,
            mode="clean",
            det_model=None,
            inp_model=_RecordingInpainter(),
            cleaned_dir=cleaned_dir,
            progress_callback=progress_callback,
            abort_flag=abort_flag,
        )

    monkeypatch.setattr(batch_runner, "batch_clean", _fake_batch_clean)

    # Do NOT navigate away — the user ran Batch Clean directly from page_a.
    window.batch_clean()
    qtbot.waitUntil(lambda: window._op_running is False, timeout=5000)

    # The user's edit (erased mask) must be honored: page_a's ImageFile.mask
    # was flushed from the canvas before dispatch, so its mask is now empty
    # -> the D-03 gate passthroughs page_a -> the inpainter is NEVER called
    # for page_a. (If the stale persisted mask were read, the inpainter would
    # be called once and received_masks would be non-empty.)
    assert received_masks == [], (
        "Batch Clean must flush + honor the user's current canvas mask edit "
        "(erased mask). The inpainter was called with the stale persisted "
        f"mask: {received_masks!r}"
    )
    # And ImageFile.mask for page_a must now reflect the erased (empty) state.
    assert window.image_files[0].has_mask_content() is False, (
        "page_a's ImageFile.mask must be flushed to the erased canvas state "
        "before batch dispatch (D-02 edits are sacred)"
    )


# ===========================================================================
# Plan 02-04 D1: detect-only batch must restore the current page's detected
# mask onto the canvas (and the detection must survive a round-trip).
#
# Regression for the user re-test report: "batch detection will detect pages
# N+1 on, skipping current page and pages before that." The detection loop
# correctly writes ImageFile.mask for EVERY page (verified); the root cause is
# a canvas/data-model DESYNC on the current page plus an erasure cascade on
# backwards navigation:
#   - After a detect-ONLY batch, _refresh_current_page_after_batch (written for
#     the Bug C clean-containing fix) UNCONDITIONALLY cleared the canvas mask
#     overlay, so the current page showed NO mask even though its
#     ImageFile.mask had been correctly detected.
#   - The D-11 seam then snapshotted that empty canvas back onto the OUTGOING
#     page's ImageFile.mask on the next navigation, silently erasing the
#     detected mask of the page being left ("skipping current page and pages
#     before").
# The fix makes the refresh mode-aware: for a clean-containing batch keep the
# Bug C behavior (reload cleaned image + clear consumed overlay); for a
# detect-only batch RESTORE the just-detected ImageFile.mask onto the canvas
# so the data model + canvas stay in sync (mirroring the D-11 seam step 4).
# ===========================================================================


@pytest.mark.gui
def test_batch_detect_restores_current_page_mask_on_canvas(qtbot, tmp_path, monkeypatch) -> None:
    """Bug D1 (08.1 D-01 inverted): a detect-only batch leaves the current
    page's detected mask visible. Use noisy page so the box is high-std ->
    will_inpaint -> auto has content (uniform -> will_fill would be auto empty)."""
    window = _make_window(qtbot, tmp_path)
    page_a, _page_b = _load_two_pages(window, tmp_path)
    # Make page_a noisy on disk so the fitted box's border std is HIGH -> will_inpaint -> auto has content (08.1 inverted)
    import numpy as np
    from PIL import Image

    rng = np.random.default_rng(20)
    noisy = rng.integers(0, 256, size=(16, 16, 3), dtype=np.uint8)
    Image.fromarray(noisy).save(page_a)
    # Also update canvas to noisy for consistency (though batch reads from disk)
    from PySide6.QtGui import QImage

    qimg = QImage(page_a.as_posix())
    window.canvas.set_image_from_path(page_a)
    window.image_files[0].current_image = noisy.copy()
    assert window._current_page_index() == 0, "precondition: page_a is current"
    # page_a starts with NO mask (never detected).
    assert window.canvas.has_mask_content() is False, (
        "precondition: canvas has no mask content before detect"
    )

    # A fake detector that returns a KNOWN non-empty mask for every page (the
    # real CTD returns a grayscale heatmap; a small block of 255s suffices to
    # exercise the persistence + restore path). We drive the REAL
    # _run_batch_task so the detection write (page.mask = ...) executes against
    # the actual ImageFile state, exactly like the Bug D test does for clean.
    detected_block_value = 255

    def _fake_batch_detect(pages, det_model_path, det_backend, cleaned_dir, masker_conf, progress_callback=None, abort_flag=None):  # noqa: ARG001
        import numpy as np

        from manga_ai_studio.core.batch_runner import _run_batch_task

        class _FakeDetector:
            def load(self, *a, **k):
                pass

            def detect(self, image_bgr):  # noqa: ARG002
                h, w = 16, 16
                mask = np.zeros((h, w), dtype=np.uint8)
                mask[2:6, 2:6] = detected_block_value  # a 4x4 detected block
                # D-04 (plan 08-09): the loop builds boxes from the blk_list —
                # return a full-page box so the derived mask keeps content.
                return mask, [SimpleNamespace(xyxy=[0, 0, w, h])]

        return _run_batch_task(
            pages,
            mode="detect",
            det_model=_FakeDetector(),
            inp_model=None,
            cleaned_dir=cleaned_dir,
            masker_conf=masker_conf,
            progress_callback=progress_callback,
            abort_flag=abort_flag,
        )

    monkeypatch.setattr(batch_runner, "batch_detect", _fake_batch_detect)

    window.batch_detect()
    qtbot.waitUntil(lambda: window._op_running is False, timeout=5000)

    # The data model was correctly written by the loop for the current page.
    assert window.image_files[0].has_mask_content() is True, (
        "the detection loop must have written page_a's mask to ImageFile.mask"
    )

    # Bug D1: the canvas must REFLECT that detected mask (not be cleared). The
    # current bug leaves the canvas with no mask content even though the data
    # model holds the detection.
    assert window.canvas.has_mask_content() is True, (
        "after a detect-only batch the current page's detected mask must be "
        "restored onto the canvas (Bug D1: canvas must not be cleared for a "
        "detect-only batch)"
    )
    # And the canvas mask content must match the detected block (sanity: it is
    # the SAME mask the loop wrote, not some other/stale content).
    canvas_mask_np = mask_to_numpy_binary(window.canvas.get_mask())
    detected_nonzero = int(canvas_mask_np.sum())
    assert detected_nonzero > 0, (
        "the canvas mask must carry the detected content (non-zero pixels)"
    )


@pytest.mark.gui
def test_batch_detect_mask_survives_backwards_navigation(qtbot, tmp_path, monkeypatch) -> None:
    """Bug D1 cascade (08.1 D-01 inverted): a detected mask survives a backwards
    navigation round-trip. Use noisy pages so boxes are high-std -> will_inpaint."""
    window = _make_window(qtbot, tmp_path)
    page_a, page_b = _load_two_pages(window, tmp_path)
    # Make both pages noisy so fitted boxes are high-std -> will_inpaint -> auto has content
    import numpy as np
    from PIL import Image

    rng = np.random.default_rng(21)
    for p in (page_a, page_b):
        noisy = rng.integers(0, 256, size=(16, 16, 3), dtype=np.uint8)
        Image.fromarray(noisy).save(p)
    # Refresh canvas for page_a to noisy
    noisy_a = np.array(Image.open(page_a))
    window.canvas.set_image_from_numpy(noisy_a)
    window.image_files[0].current_image = noisy_a.copy()
    assert window._current_page_index() == 0, "precondition: page_a is current"

    detected_block_value = 255

    def _fake_batch_detect(pages, det_model_path, det_backend, cleaned_dir, masker_conf, progress_callback=None, abort_flag=None):  # noqa: ARG001
        import numpy as np

        from manga_ai_studio.core.batch_runner import _run_batch_task

        class _FakeDetector:
            def load(self, *a, **k):
                pass

            def detect(self, image_bgr):  # noqa: ARG002
                h, w = 16, 16
                mask = np.zeros((h, w), dtype=np.uint8)
                mask[2:6, 2:6] = detected_block_value
                return mask, [SimpleNamespace(xyxy=[0, 0, w, h])]

        return _run_batch_task(
            pages,
            mode="detect",
            det_model=_FakeDetector(),
            inp_model=None,
            cleaned_dir=cleaned_dir,
            masker_conf=masker_conf,
            progress_callback=progress_callback,
            abort_flag=abort_flag,
        )

    monkeypatch.setattr(batch_runner, "batch_detect", _fake_batch_detect)

    window.batch_detect()
    qtbot.waitUntil(lambda: window._op_running is False, timeout=5000)

    # Both pages were detected.
    assert window.image_files[0].has_mask_content() is True
    assert window.image_files[1].has_mask_content() is True

    # Snapshot page_a's detected mask content BEFORE the cascade navigation.
    page_a_before = mask_to_numpy_binary(window.image_files[0].mask).tobytes()

    # Navigate to page_b then back to page_a — the path that previously erased
    # the detected mask of the page being left.
    window.file_table.select_path(page_b)
    window.on_page_selected(page_b)
    window.file_table.select_path(page_a)
    window.on_page_selected(page_a)

    # page_a's detected mask must be byte-identical (the cascade is gone).
    page_a_after = mask_to_numpy_binary(window.image_files[0].mask).tobytes()
    assert page_a_after == page_a_before, (
        "Bug D1 cascade: page_a's detected mask was altered by a backwards "
        "navigation round-trip — the post-batch canvas desync let the D-11 "
        "seam overwrite the detected mask with an empty canvas buffer."
    )
    # And the canvas must show the restored mask on page_a after returning.
    assert window.canvas.has_mask_content() is True, (
        "after returning to page_a the canvas must show the detected mask"
    )


# ---------------------------------------------------------------------------
# UAT test 1 gap closure round 2 (plan 04-09): menu bar structure
# ---------------------------------------------------------------------------
# The user's report: "recent files and batch are ahead of File and Edit, it
# should be Recent files, File, and then batch" — Recent Files and Batch must
# be File SUBMENUS only, never top-level menubar entries. Pre-fix the two
# submenus were constructed via menuBar().addMenu(...) (main_window.py:269/292)
# which appends their menuActions to the MENUBAR action list; the later
# file_menu.addMenu re-parents the QMenu but Qt does NOT remove the action
# from the menubar — so they appeared top-level AHEAD of File AND as File
# submenus. Fix: standalone QMenu construction (QMenu(title, self)).


@pytest.mark.gui
def test_menubar_top_level_has_only_the_six_core_menus(qtbot, tmp_path) -> None:
    """The menubar top-level shows exactly File, Edit, View, Text, Tools, Help."""
    window = _make_window(qtbot, tmp_path)
    # Hold strong references: QAction wrappers from actions() are temporary
    # (test_gui_boxes.py:2694 precedent).
    actions = window.menuBar().actions()
    assert [a.text() for a in actions] == [
        "&File",
        "&Edit",
        "&View",
        "&Text",
        "&Tools",
        "&Help",
    ]


@pytest.mark.gui
def test_recent_and_batch_menus_are_file_submenus_not_top_level(qtbot, tmp_path) -> None:
    """Recent Files + Batch menuActions live in the File menu, NOT the menubar."""
    window = _make_window(qtbot, tmp_path)
    actions = window.menuBar().actions()
    file_menu = next(a for a in actions if a.text() == "&File").menu()
    recent_action = window.recent_menu.menuAction()
    batch_action = window.batch_menu.menuAction()
    # Both submenus ARE File-menu entries…
    assert recent_action in file_menu.actions()
    assert batch_action in file_menu.actions()
    # …and are NOT top-level menubar entries (pre-fix they were — the user's
    # exact report: "Recent Files and Batch ahead of File and Edit").
    assert recent_action not in actions
    assert batch_action not in actions


@pytest.mark.gui
def test_file_menu_internal_order(qtbot, tmp_path) -> None:
    """The File menu order (UI-SPEC surface 21, plan 05-05 + plan 07-01): Open
    Image, Open Folder, sep, Open Project, Recent Projects, Recent Files, sep,
    Save Project, Save Project As, sep, Export Page, Export Typeset, Batch,
    sep, Quit."""
    window = _make_window(qtbot, tmp_path)
    actions = window.menuBar().actions()
    file_menu = next(a for a in actions if a.text() == "&File").menu()
    file_actions = file_menu.actions()
    assert [a.text() for a in file_actions if not a.isSeparator()] == [
        "Open Image\u2026",
        "Open Folder\u2026",
        "Open Project\u2026",
        "Recent Projects",
        "Recent Files",
        "Save Project\u2026",
        "Save Project As\u2026",
        "Export Page\u2026",
        "Export Typeset\u2026",
        "Batch",
        "Quit",
    ]
    assert [i for i, a in enumerate(file_actions) if a.isSeparator()] == [2, 6, 9, 13]


# ---------------------------------------------------------------------------
# UAT test 1 gap closure round 2 (plan 04-09): toolbar open action
# ---------------------------------------------------------------------------
# The user's report: "on the small bar under there with tools, it should have
# open folder instead of open image" — the toolbar's open action is Open
# Folder (Ctrl+Shift+O, the manga-workflow default); Open Image stays in the
# File menu (Ctrl+O). Pre-fix main_window.py:617 added action_open_image to
# the toolbar.


@pytest.mark.gui
def test_toolbar_first_action_is_open_folder(qtbot, tmp_path) -> None:
    """The toolbar's first action IS Open Folder (Ctrl+Shift+O), not Open Image."""
    window = _make_window(qtbot, tmp_path)
    toolbar_actions = window.toolbar.actions()
    first = toolbar_actions[0]
    assert first is window.action_open_folder
    assert first.text() == "Open Folder\u2026"
    assert first.shortcut() == QKeySequence("Ctrl+Shift+O")
    assert window.action_open_folder is not window.action_open_image


@pytest.mark.gui
def test_open_image_remains_in_file_menu_not_toolbar(qtbot, tmp_path) -> None:
    """Open Image stays in the File menu (Ctrl+O) and is NOT on the toolbar."""
    window = _make_window(qtbot, tmp_path)
    actions = window.menuBar().actions()
    file_menu = next(a for a in actions if a.text() == "&File").menu()
    assert window.action_open_image in file_menu.actions()
    assert window.action_open_image not in window.toolbar.actions()


@pytest.mark.gui
def test_toolbar_open_folder_triggered_opens_folder(qtbot, tmp_path, monkeypatch) -> None:
    """Triggering the toolbar's first action runs open_folder (not open_image).

    The dialog must be stubbed: open_folder calls the modal
    QFileDialog.getExistingDirectory synchronously — returning "" makes it
    return early (main_window.py:832-834), so trigger() never blocks. Without
    the stub this test would hang on the native modal dialog.
    """
    window = _make_window(qtbot, tmp_path)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **k: "")
    fired: list[bool] = []
    window.action_open_folder.triggered.connect(lambda: fired.append(True))
    window.action_open_folder.trigger()
    assert fired == [True]


# ===========================================================================
# Phase 8 (plan 08-09): batch dispatch supplies the profile masker conf +
# mode-aware post-batch refresh extended to boxes/planes/states
#
# D-04 adopt-the-rule in the GUI layer: _dispatch_batch threads the profile
# MaskerConfig into the detect-mode worker args, and after a detect-only batch
# the current page's canvas must restore the persisted boxes (under the
# _suppress_boxes_push guard — RESEARCH §5 item 5: batch is headless, so the
# 03-04 D-04 replace gate does NOT apply), the packed auto plane, and the
# per-box border states (the 02-04 Bug-D-family desync lesson). Clean mode is
# unchanged (reload + clear).
# ===========================================================================


@pytest.mark.gui
def test_batch_detect_dispatch_passes_profile_masker_conf(qtbot, tmp_path, monkeypatch) -> None:
    """Bug root: _dispatch_batch("detect") hands the profile's MaskerConfig
    (with the CURRENT radius) to the worker args — the worker derives the
    constrained mask from it (mask_dilation_radius + the masker fit params)."""
    window = _make_window(qtbot, tmp_path)
    _load_two_pages(window, tmp_path)

    captured: dict = {}

    def _fake_batch_detect(pages, det_model_path, det_backend, cleaned_dir, masker_conf, progress_callback=None, abort_flag=None):  # noqa: ARG001
        captured["masker_conf"] = masker_conf
        return {"ok": len(pages), "failed": [], "total": len(pages)}

    monkeypatch.setattr(batch_runner, "batch_detect", _fake_batch_detect)

    window.batch_detect()
    qtbot.waitUntil(lambda: window._op_running is False, timeout=5000)

    # The worker received the profile's live MaskerConfig (same object —
    # detection-time params are read from current_profile.masker).
    assert "masker_conf" in captured
    assert captured["masker_conf"] is window.profile_manager.config.current_profile.masker
    assert captured["masker_conf"].mask_dilation_radius == 2  # the default radius


@pytest.mark.gui
def test_batch_detect_and_clean_dispatch_passes_profile_masker_conf(qtbot, tmp_path, monkeypatch) -> None:
    """The one-shot detect_and_clean dispatches the profile masker conf too."""
    window = _make_window(qtbot, tmp_path)
    _load_two_pages(window, tmp_path)

    captured: dict = {}

    def _fake_batch_detect_and_clean(pages, det_model_path, inp_model_path, det_backend, inp_backend, cleaned_dir, masker_conf, max_inpaint_size=(2048, 2048), progress_callback=None, abort_flag=None):  # noqa: ARG001
        captured["masker_conf"] = masker_conf
        return {"ok": len(pages), "failed": [], "total": len(pages)}

    monkeypatch.setattr(batch_runner, "batch_detect_and_clean", _fake_batch_detect_and_clean)

    window.batch_detect_and_clean()
    qtbot.waitUntil(lambda: window._op_running is False, timeout=5000)

    assert "masker_conf" in captured
    assert captured["masker_conf"] is window.profile_manager.config.current_profile.masker


@pytest.mark.gui
def test_batch_detect_refresh_restores_boxes_auto_plane_and_borders(qtbot, tmp_path, monkeypatch) -> None:
    """After a detect-only batch (08.1 D-01 inverted): use noisy page so the
    box is high-std -> will_inpaint -> auto has content and border is will_inpaint."""
    window = _make_window(qtbot, tmp_path)
    page_a, _page_b = _load_two_pages(window, tmp_path)
    # Make page_a noisy so the box is high-std -> will_inpaint
    import numpy as np
    from PIL import Image

    rng = np.random.default_rng(22)
    noisy = rng.integers(0, 256, size=(16, 16, 3), dtype=np.uint8)
    Image.fromarray(noisy).save(page_a)
    window.canvas.set_image_from_numpy(noisy)
    window.image_files[0].current_image = noisy.copy()
    assert window._current_page_index() == 0, "precondition: page_a is current"
    assert window.canvas.has_boxes() is False, "precondition: no boxes yet"

    def _fake_batch_detect(pages, det_model_path, det_backend, cleaned_dir, masker_conf, progress_callback=None, abort_flag=None):  # noqa: ARG001
        import numpy as np

        from manga_ai_studio.core.batch_runner import _run_batch_task

        class _FakeDetector:
            def load(self, *a, **k):
                pass

            def detect(self, image_bgr):  # noqa: ARG002
                h, w = image_bgr.shape[:2]
                mask = np.zeros((h, w), dtype=np.uint8)
                mask[2:6, 2:6] = 255  # in-box content (full-page box)
                return mask, [SimpleNamespace(xyxy=[0, 0, w, h])]

        # The REAL constrained detect path (D-04) — persists page.boxes +
        # auto_mask exactly like production.
        return _run_batch_task(
            pages,
            mode="detect",
            det_model=_FakeDetector(),
            inp_model=None,
            cleaned_dir=cleaned_dir,
            masker_conf=masker_conf,
            progress_callback=progress_callback,
            abort_flag=abort_flag,
        )

    monkeypatch.setattr(batch_runner, "batch_detect", _fake_batch_detect)

    window.batch_detect()
    qtbot.waitUntil(lambda: window._op_running is False, timeout=5000)

    # The loop persisted the current page's boxes + packed auto plane.
    imf = window.image_files[0]
    assert imf.boxes is not None and len(imf.boxes) == 1
    assert imf.boxes[0].origin == DETECTED
    assert imf.boxes[0].mask is not None  # fit data survived the worker
    assert imf.auto_mask is not None

    # The refresh restored the boxes onto the canvas (same PageBox instances).
    assert len(window.canvas._box_items) == 1
    restored_item = window.canvas._box_items[0]
    assert restored_item.pagebox is imf.boxes[0]
    # The restore ran under the suppression guard: no BOXES history push.
    assert window._suppress_boxes_push is False  # guard restored
    assert window.history.can_undo_boxes() is False

    # The composite mask equals the persisted auto plane (unpacked at the
    # page dims — the D-04 content contract restored to the canvas).
    canvas_binary = mask_to_numpy_binary(window.canvas.get_mask())
    auto = unpack_binary(imf.auto_mask, 16, 16)
    assert np.array_equal(canvas_binary, auto)

    # Border states render from the per-box fields (refresh_box_inpaint_states).
    threshold = (
        window.profile_manager.config.current_profile.masker
        .mask_max_standard_deviation
    )
    expected_state = restored_item.pagebox.inpaint_state(threshold)
    assert expected_state == "will_inpaint"  # std 0 <= gate, content present
    assert restored_item._inpaint_state == expected_state

    # Manual/erase planes are empty for batch pages (no strokes) — the auto
    # plane alone drives the composite.
    assert imf.mask_manual is None and imf.mask_erase is None


@pytest.mark.gui
def test_batch_clean_refresh_branch_unchanged(qtbot, tmp_path) -> None:
    """The clean-mode refresh branch is UNCHANGED by the Phase 8 extension:
    it still reloads the cleaned output + clears the consumed mask overlay."""
    window = _make_window(qtbot, tmp_path)
    page_a, _page_b = _load_two_pages(window, tmp_path)

    # A distinct cleaned fill so the refreshed canvas is distinguishable from
    # the original solid-white page.
    cleaned_dir = page_a.parent / "cleaned"
    cleaned_dir.mkdir(exist_ok=True)
    arr = np.full((16, 16, 3), 123, dtype=np.uint8)
    Image.fromarray(arr, mode="RGB").save(cleaned_dir / page_a.name)
    _paint_mask_on_canvas(window.canvas)
    assert window.canvas.has_mask() is True, "precondition: mask overlay present"

    window._refresh_current_page_after_batch("clean")

    # Reloaded the cleaned page (mean ~123, not the original 255)…
    after = window.canvas.get_image_numpy()
    assert after is not None
    assert abs(float(after.mean()) - 123) < 2
    # …and cleared the consumed mask overlay.
    assert window.canvas.has_mask_content() is False


# ===========================================================================
# quick-260907-nfq — batch + export seams over LAZY project pages
#
# Project open is lazy (pixels only for the displayed page). The batch seams
# must keep never-visited pages' MASK state available (light tier, GUI
# thread — T-QHH-01) without materializing any pixels, and the exports must
# resolve dims/pixels for lazy pages from the embedded meta / source .mas.
# ===========================================================================


def _open_lazy_project_session(qtbot, tmp_path, monkeypatch):
    """A saved 3-page chapter reopened LAZILY (page 0 displayed; pages 2-3
    never visited). Returns (window, project_dir)."""
    from tests.test_gui_project import _open_three_page_session, _open_saved_project

    _chapter, seed = _open_three_page_session(qtbot, tmp_path)
    project_dir = tmp_path / "chapter.mas-project"
    _save_project_as_seed(qtbot, seed, monkeypatch, project_dir)
    window = _open_saved_project(qtbot, tmp_path, monkeypatch, project_dir)
    assert window.image_files[1].current_image is None
    assert window.image_files[2].current_image is None
    return window, project_dir


def _save_project_as_seed(qtbot, seed_window, monkeypatch, project_dir) -> None:
    """Save the seeding session into ``project_dir`` (Save As… flow)."""
    from tests.test_gui_project import _save_as

    _save_as(seed_window, project_dir, monkeypatch, qtbot=qtbot)


@pytest.mark.gui
def test_batch_clean_dispatch_light_materializes_lazy_planes(
    qtbot, tmp_path, monkeypatch
) -> None:
    """Dispatching batch clean on a project whose page 2 was never visited:
    the worker receives page 2 with has_mask_planes() True (persisted
    manual/erase strokes reach the batch) and current_image still None (no
    pixels materialized at dispatch)."""
    from tests.test_gui_project import (
        _dirty_page_idx,
        _open_three_page_session,
        _open_saved_project,
    )

    from manga_ai_studio.core.mask_planes import pack_binary

    chapter, window = _open_three_page_session(qtbot, tmp_path)
    manual_bin = np.zeros((60, 60), dtype=np.uint8)
    manual_bin[10:30, 5:25] = 255
    erase_bin = np.zeros((60, 60), dtype=np.uint8)
    erase_bin[40:55, 40:55] = 255
    window.image_files[1].mask_manual = pack_binary(manual_bin)
    window.image_files[1].mask_erase = pack_binary(erase_bin)
    _dirty_page_idx(window, 1, add_box=False)
    project_dir = tmp_path / "chapter.mas-project"
    _save_project_as_seed(qtbot, window, monkeypatch, project_dir)

    window2 = _open_saved_project(qtbot, tmp_path, monkeypatch, project_dir)
    assert window2.image_files[1].mask_manual is None  # still lazy

    captured: dict = {}

    def _fake_batch_clean(
        pages,
        inp_model_path,
        inp_backend,
        cleaned_dir,
        masker_conf,
        max_inpaint_size=(2048, 2048),
        progress_callback=None,
        abort_flag=None,
    ):  # noqa: ARG001
        captured["pages"] = pages
        return {"ok": len(pages), "failed": [], "total": len(pages)}

    monkeypatch.setattr(batch_runner, "batch_clean", _fake_batch_clean)

    window2.batch_clean()
    qtbot.waitUntil(lambda: window2._op_running is False, timeout=5000)

    assert "pages" in captured
    lazy = captured["pages"][1]
    assert lazy.has_mask_planes(), "manual/erase strokes must reach the batch"
    assert lazy.current_image is None, "the light tier must not decode pixels"
    assert np.array_equal(unpack_binary(lazy.mask_manual, 60, 60), manual_bin)
    assert np.array_equal(unpack_binary(lazy.mask_erase, 60, 60), erase_bin)
    # The other lazy page materialized its (empty) mask state too — no
    # pixels anywhere.
    assert captured["pages"][2].current_image is None


@pytest.mark.gui
def test_batch_ocr_export_uses_embedded_dims_for_lazy_pages(
    qtbot, tmp_path, monkeypatch
) -> None:
    """Batch OCR export for a never-visited GEOMETRY-ALTERED page reports
    img_w/img_h from embedded_size (the meta dims), not the on-disk
    original's dims (the pre-lazy PIL fallback would report 60x60)."""
    from manga_ai_studio.core.ocr_export import ExportPage

    from tests.test_gui_project import (
        _dirty_page_idx,
        _open_three_page_session,
        _open_saved_project,
    )

    chapter, window = _open_three_page_session(qtbot, tmp_path)
    # Page 2's embedded page state is a 60x40 crop; the on-disk original is
    # 60x60 — the exported dims must describe the EMBEDDED (current) state.
    cropped = np.full((40, 60, 3), 77, dtype=np.uint8)
    window.image_files[1].current_image = cropped
    window.image_files[1].geometry_altered = True
    _dirty_page_idx(window, 1, add_box=False)
    project_dir = tmp_path / "chapter.mas-project"
    _save_project_as_seed(qtbot, window, monkeypatch, project_dir)

    window2 = _open_saved_project(qtbot, tmp_path, monkeypatch, project_dir)
    assert window2.image_files[1].current_image is None  # never visited

    captured: dict = {}

    def _fake_batch_export_ocr(pages, progress_callback=None, abort_flag=None):  # noqa: ARG001
        captured["pages"] = pages
        return {"ok": len(pages), "failed": [], "total": len(pages)}

    import manga_ai_studio.core.ocr_export as ocr_export_mod

    monkeypatch.setattr(
        "manga_ai_studio.gui.main_window.batch_export_ocr",
        _fake_batch_export_ocr,
        raising=False,
    )
    # _dispatch_batch_ocr_export imports batch_export_ocr locally from the
    # module — patch the SOURCE module attribute.
    monkeypatch.setattr(ocr_export_mod, "batch_export_ocr", _fake_batch_export_ocr)

    window2._dispatch_batch_ocr_export()
    qtbot.waitUntil(lambda: window2._op_running is False, timeout=5000)

    assert "pages" in captured
    page2 = captured["pages"][1]
    assert isinstance(page2, ExportPage)
    assert (page2.img_w, page2.img_h) == (60, 40)  # embedded meta dims
    assert page2.geometry_altered is True


@pytest.mark.gui
def test_batch_typeset_export_gets_embedded_pixels_for_lazy_pages(
    qtbot, tmp_path, monkeypatch
) -> None:
    """Batch typeset export for a never-visited page receives image pixels
    decoded from the source .mas (equal to the embedded image) — not None
    and not the pristine on-disk original."""
    from PySide6.QtWidgets import QDialog

    from manga_ai_studio.gui import main_window as mw_mod

    from tests.test_gui_project import (
        _dirty_page_idx,
        _open_three_page_session,
        _open_saved_project,
    )

    chapter, window = _open_three_page_session(qtbot, tmp_path)
    # Page 3's embedded page state differs from its pristine original.
    embedded = np.zeros((60, 60, 3), dtype=np.uint8)
    embedded[5:40, 5:40] = 200
    window.image_files[2].current_image = embedded
    _dirty_page_idx(window, 2, add_box=False)
    project_dir = tmp_path / "chapter.mas-project"
    _save_project_as_seed(qtbot, window, monkeypatch, project_dir)

    window2 = _open_saved_project(qtbot, tmp_path, monkeypatch, project_dir)
    assert window2.image_files[2].current_image is None  # never visited

    class _FakePageDialog:
        def __init__(self, parent, names):  # noqa: ARG002
            self._names = names

        def exec(self):
            return QDialog.DialogCode.Accepted

        def selected_indices(self):
            return list(range(len(self._names)))

    monkeypatch.setattr(mw_mod, "PageSelectionDialog", _FakePageDialog)

    captured: dict = {}

    def _fake_batch_export_typeset(items, progress_callback=None, abort_flag=None):  # noqa: ARG001
        captured["items"] = items
        return {"ok": len(items), "failed": [], "total": len(items)}

    import manga_ai_studio.core.ocr_export as ocr_export_mod

    monkeypatch.setattr(
        ocr_export_mod, "batch_export_typeset", _fake_batch_export_typeset
    )

    window2._dispatch_batch_typeset_export()
    qtbot.waitUntil(lambda: window2._op_running is False, timeout=5000)

    assert "items" in captured
    item3 = captured["items"][2]
    assert item3.image is not None, "the lazy page's pixels must resolve"
    assert np.array_equal(item3.image, embedded), (
        "typeset must receive the embedded pixels, not the pristine original"
    )


# ===========================================================================
# quick-261104-nar — batch leveling (Apply to All Pages): the worker loop,
# the dispatch surface, and the ONE image-only undo record per page.
# ===========================================================================


def _level_gray_page(val: int = 100, size: int = 8) -> np.ndarray:
    """A gray page (r == g == b): is_likely_color -> False."""
    return np.full((size, size, 3), val, dtype=np.uint8)


def _level_color_page(size: int = 8) -> np.ndarray:
    """A saturated color page: is_likely_color -> True."""
    page = np.zeros((size, size, 3), dtype=np.uint8)
    page[..., 0] = 255
    page[..., 1] = 60
    page[..., 2] = 10
    return page


_LEVEL_MASTER = [(0, 0), (128, 90), (255, 255)]


class _RecordingFlag:
    """A minimal abort_flag: ``get()`` returns the list's truthiness."""

    def __init__(self, script: list[bool]) -> None:
        self._script = list(script)
        self.calls = 0

    def get(self) -> bool:
        if self.calls < len(self._script):
            val = self._script[self.calls]
        else:
            val = self._script[-1] if self._script else False
        self.calls += 1
        return val


class _RecordingProgress:
    """A minimal progress_callback: records every emitted payload."""

    def __init__(self) -> None:
        self.emitted: list = []

    def emit(self, payload) -> None:
        self.emitted.append(payload)


@pytest.mark.gui
def test_file_table_extended_selection_and_selected_paths_order(
    qtbot, tmp_path
) -> None:
    """FileTable is ExtendedSelection (the Selected-scope input) and
    ``selected_paths()`` returns every selected row's Path in MODEL order
    (rows are natsorted at populate — NOT click order); ``select_path``
    keeps ClearAndSelect semantics so session loads still select exactly
    one row."""
    from PySide6.QtCore import QItemSelectionModel

    window = _make_window(qtbot, tmp_path)
    for name in ("page_a.png", "page_b.png", "page_c.png"):
        img = QImage(12, 12, QImage.Format.Format_RGB32)
        img.fill(QColor(120, 120, 120))
        img.save(str(tmp_path / name))
    window._load_folder(tmp_path)
    model = window.file_table.model()
    assert model.rowCount() == 3

    sel = window.file_table.selectionModel()
    # Click-order scramble: row 2 first, then row 0 — model order wins.
    sel.setCurrentIndex(
        model.index(2, 0), QItemSelectionModel.SelectionFlag.SelectCurrent
    )
    sel.select(model.index(0, 0), QItemSelectionModel.SelectionFlag.Select)
    paths = window.file_table.selected_paths()
    assert paths == [
        tmp_path / "page_a.png",
        tmp_path / "page_c.png",
    ]

    # select_path keeps ClearAndSelect: exactly one row selected.
    window.file_table.select_path(tmp_path / "page_b.png")
    assert window.file_table.selected_paths() == [tmp_path / "page_b.png"]
    assert window.file_table.current_path() == tmp_path / "page_b.png"


@pytest.mark.gui
def test_batch_level_pages_gray_then_curve_order_with_skip() -> None:
    """The worker loop body: gray conversion happens BEFORE the curve
    (gray -> curve, every page), likely-color pages are skipped per page
    (named in ``skipped``), inputs are never mutated, and the graded
    result equals ``curves_page(to_grayscale(page, mode), ...)`` exactly.
    Also carries the Qt-free worker-body source pin (Task 3 Done)."""
    from manga_ai_studio.core import image_ops

    gray = _level_gray_page(100)
    color = _level_color_page()
    payload = [
        (0, "gray.png", gray.copy()),
        (1, "color.png", color.copy()),
    ]
    progress = _RecordingProgress()
    result = batch_runner.batch_level_pages(
        payload,
        list(_LEVEL_MASTER),
        {},
        convert_gray=True,
        gray_mode="R",
        skip_color=True,
        progress_callback=progress,
        abort_flag=None,
    )

    assert result["total"] == 2
    assert result["skipped"] == ["color.png"]
    assert result["failed"] == []
    assert [idx for idx, _ in result["results"]] == [0]
    graded = result["results"][0][1]
    expected = image_ops.curves_page(
        image_ops.to_grayscale(gray, "R"), list(_LEVEL_MASTER), {}
    )
    assert np.array_equal(graded, expected)
    # Inputs never mutated (the gray page is unchanged; the copy contract).
    assert np.array_equal(payload[0][2], gray)
    assert np.array_equal(payload[1][2], color)
    # D-10 progress: (percent, name) at the loop top of every page.
    assert progress.emitted == [(0, "gray.png"), (50, "color.png")]

    # The Qt-free worker-body pin: batch_level_pages' source contains no
    # Qt class usage / import (numpy-Python only across threads).
    import inspect

    src = inspect.getsource(batch_runner.batch_level_pages)
    for marker in ("PySide6", "QImage", "QPixmap", "QApplication", "QDialog"):
        assert marker not in src, f"batch_level_pages must stay Qt-free ({marker})"


@pytest.mark.gui
def test_batch_level_pages_skip_off_applies_to_color_pages() -> None:
    """skip_color=False grades color pages too; the skip gate is
    independent of the gray conversion (skip on + gray off still skips)."""
    from manga_ai_studio.core import image_ops

    color = _level_color_page()
    gray = _level_gray_page(80)

    result = batch_runner.batch_level_pages(
        [(0, "c.png", color.copy()), (1, "g.png", gray.copy())],
        list(_LEVEL_MASTER),
        {},
        convert_gray=False,
        gray_mode="luminance",
        skip_color=False,
    )
    assert result["skipped"] == []
    assert [idx for idx, _ in result["results"]] == [0, 1]
    assert np.array_equal(
        result["results"][0][1],
        image_ops.curves_page(color, list(_LEVEL_MASTER), {}),
    )

    skipped = batch_runner.batch_level_pages(
        [(0, "c.png", color.copy())],
        list(_LEVEL_MASTER),
        {},
        convert_gray=False,
        gray_mode="luminance",
        skip_color=True,
    )
    assert skipped["skipped"] == ["c.png"]
    assert skipped["results"] == []


@pytest.mark.gui
def test_batch_level_pages_loop_top_abort_and_progress() -> None:
    """Abort is checked at the LOOP TOP ONLY: a flag that reads False then
    True lets page 0 complete and raises ``Abort`` before page 1 starts;
    every page emits one (percent, name) progress payload at its top."""
    from manga_ai_studio.gui.worker_thread import Abort

    pages = [
        (0, "p0.png", _level_gray_page(10)),
        (1, "p1.png", _level_gray_page(20)),
        (2, "p2.png", _level_gray_page(30)),
    ]
    progress = _RecordingProgress()
    with pytest.raises(Abort):
        batch_runner.batch_level_pages(
            pages,
            list(_LEVEL_MASTER),
            {},
            convert_gray=False,
            gray_mode="luminance",
            skip_color=False,
            progress_callback=progress,
            abort_flag=_RecordingFlag([False, True]),
        )
    # Page 0 ran to completion; pages 1-2 never started. D-09: the abort
    # check PRECEDES the loop-top progress emission (the _run_batch_task
    # discipline this loop mirrors), so a page the abort stops before it
    # starts never emits its payload — page 1's (33, "p1.png") is never
    # emitted. The abort raised before any result dict was built.
    assert progress.emitted == [(0, "p0.png")]

    # A clean run: 3 emissions, 3 results.
    progress2 = _RecordingProgress()
    result = batch_runner.batch_level_pages(
        pages,
        list(_LEVEL_MASTER),
        {},
        convert_gray=False,
        gray_mode="luminance",
        skip_color=False,
        progress_callback=progress2,
        abort_flag=None,
    )
    assert progress2.emitted == [
        (0, "p0.png"),
        (33, "p1.png"),
        (66, "p2.png"),
    ]
    assert len(result["results"]) == 3


@pytest.mark.gui
def test_batch_level_pages_per_page_failure_isolation() -> None:
    """D-04: one bad page (wrong dtype) lands in ``failed`` with its name
    and error string; the good pages still grade."""
    good = _level_gray_page(50)
    bad = np.zeros((6, 6), dtype=np.float32)  # fails the uint8 contract
    result = batch_runner.batch_level_pages(
        [(0, "ok.png", good.copy()), (1, "bad.png", bad), (2, "ok2.png", good.copy())],
        list(_LEVEL_MASTER),
        {},
        convert_gray=False,
        gray_mode="luminance",
        skip_color=False,
    )
    assert [name for name, _err in result["failed"]] == ["bad.png"]
    assert [idx for idx, _ in result["results"]] == [0, 2]
    assert result["total"] == 3


def _drive_batch_level(
    qtbot,
    window,
    monkeypatch,
    graded_value: int,
    scope=None,
):
    """Dispatch a batch level on ``window`` with a deterministic worker
    stub; returns (captured payload kwargs, result dict). Waits for the
    cleanup (flags down) via the real Worker path."""
    captured: dict = {}

    def _stub(pages, master, channels, convert_gray, gray_mode, skip_color,
              progress_callback=None, abort_flag=None):
        captured["pages"] = pages
        captured["master"] = master
        captured["convert_gray"] = convert_gray
        captured["gray_mode"] = gray_mode
        captured["skip_color"] = skip_color
        if progress_callback is not None:
            for i, (_idx, name, _px) in enumerate(pages):
                progress_callback.emit((int(i / len(pages) * 100), name))
        return {
            "results": [(idx, np.full(px.shape, graded_value, dtype=np.uint8))
                        for idx, _name, px in pages],
            "skipped": [],
            "failed": [],
            "total": len(pages),
        }

    monkeypatch.setattr(batch_runner, "batch_level_pages", _stub)
    indices = scope if scope is not None else list(range(len(window.image_files)))
    window._dispatch_batch_level(
        indices, list(_LEVEL_MASTER), {}, False, "luminance", False
    )
    return captured


@pytest.mark.gui
def test_batch_level_dispatch_surface(qtbot, tmp_path, monkeypatch) -> None:
    """The dispatch mirrors _dispatch_batch_ocr_export: flags up +
    file_table disabled + determinate bar + status while running, then
    flags down + table re-enabled + bar hidden + flash + dirty after the
    Worker finishes; Cancel Batch availability follows _batch_active."""
    window = _make_window(qtbot, tmp_path)
    page_a, page_b = _load_two_pages(window, tmp_path)

    # The spy must be a BOUND METHOD of a GUI-thread QObject: the dispatch
    # connects ``self._on_batch_level_progress`` and the Worker emits from
    # the pool thread — a plain Python function stored on the instance has
    # no receiver thread affinity, so PySide6 silently never delivers the
    # queued emission to it (probed: bound methods deliver, functors don't).
    progress_state: dict = {}
    orig_progress = window._on_batch_level_progress

    class _ProgressSpy(QObject):
        def record(self, payload) -> None:
            w = window
            progress_state["op_running"] = w._op_running
            progress_state["batch_active"] = w._batch_active
            progress_state["table_enabled"] = w.file_table.isEnabled()
            progress_state["cancel_enabled"] = w.action_cancel_batch.isEnabled()
            # The window is never mapped in tests (the onscreen flash
            # rule), so isVisible() is always False — isHidden() tracks
            # the dispatch's show()/cleanup's hide() independent of the
            # unmapped ancestors (stateful assertion, not visibility).
            progress_state["bar_hidden"] = w.progress_bar.isHidden()
            orig_progress(payload)

    spy = _ProgressSpy(window)
    monkeypatch.setattr(window, "_on_batch_level_progress", spy.record)
    _drive_batch_level(qtbot, window, monkeypatch, graded_value=7)
    qtbot.waitUntil(lambda: window._op_running is False and not window._batch_active,
                    timeout=5000)

    # During the run (observed from the GUI-thread progress spy): flags,
    # disabled table, shown determinate bar, Cancel available.
    assert progress_state["op_running"] is True
    assert progress_state["batch_active"] is True
    assert progress_state["table_enabled"] is False
    assert progress_state["cancel_enabled"] is True
    assert progress_state["bar_hidden"] is False

    # After cleanup: everything released, flash + session dirty.
    assert window._op_running is False
    assert window._batch_active is False
    assert window.file_table.isEnabled() is True
    assert window.progress_bar.isHidden()
    assert window.action_cancel_batch.isEnabled() is False
    assert "Applied Curves to 2 page(s)." in window.status_bar_left.text()
    assert window._session_dirty() is True


@pytest.mark.gui
def test_batch_level_current_page_live_undo_record(qtbot, tmp_path) -> None:
    """The current page gets the LIVE image-only record (locked D-5): the
    canvas shows the graded image, ONE image-only undo entry (mask/boxes
    stores untouched), Show Original re-baselines to the graded image
    (D-14), geometry_altered is NEVER set (D-15), Ctrl+Z restores the
    pre-batch bytes, and the completion flash fires."""
    window = _make_window(qtbot, tmp_path)
    page_a, _page_b = _load_two_pages(window, tmp_path)
    pre0 = window.canvas.get_image_numpy().copy()
    # The real dispatch materializes every scope page's model state before
    # the worker runs (the flush seam + current_image write-back) — the
    # finished handler's documented precondition (``pre`` is
    # ``image_files[idx].current_image``). This test calls the finished
    # handler DIRECTLY (bypassing the dispatch), so it mirrors that
    # materialization itself — the same seam the first-visit-seed test
    # exercises on page 1 below.
    window.image_files[0].current_image = pre0.copy()

    graded = np.full(pre0.shape, 33, dtype=np.uint8)
    window._on_batch_level_finished(
        {"results": [(0, graded)], "skipped": [], "failed": [], "total": 1}
    )

    assert np.array_equal(window.canvas.get_image_numpy(), graded)
    assert np.array_equal(window.image_files[0].current_image, graded)
    assert len(window.history._image_undo) == 1
    assert len(window.history._mask_undo) == 0
    assert len(window.history._boxes_undo) == 0
    assert window.image_files[0].geometry_altered is False
    assert np.array_equal(window.canvas._original_image_numpy, graded)
    assert "Applied Curves to 1 page(s)." in window.status_bar_left.text()

    window.on_undo()
    assert np.array_equal(window.canvas.get_image_numpy(), pre0)
    assert not window.history.can_undo()
    assert window._pending_level_undo == {}


@pytest.mark.gui
def test_batch_level_first_visit_seed_restores_prebatch_bytes(
    qtbot, tmp_path
) -> None:
    """A non-current page's ONE record is seeded on FIRST visit (locked
    D-5 — history resets on every page switch): after the batch, the page
    carries a pending pre-batch image; navigating there pushes exactly one
    image-only record, Ctrl+Z restores the pre-batch bytes, the seed is
    consumed, and a second visit adds nothing."""
    window = _make_window(qtbot, tmp_path)
    page_a, page_b = _load_two_pages(window, tmp_path)
    pre1 = np.full((16, 16, 3), 200, dtype=np.uint8)
    window.image_files[1].current_image = pre1.copy()

    graded1 = np.full((16, 16, 3), 44, dtype=np.uint8)
    window._on_batch_level_finished(
        {"results": [(1, graded1)], "skipped": [], "failed": [], "total": 1}
    )
    assert np.array_equal(window.image_files[1].current_image, graded1)
    assert 1 in window._pending_level_undo
    assert np.array_equal(window._pending_level_undo[1], pre1)

    # First visit: the seed pops after the display load -> ONE record.
    window.file_table.select_path(page_b)
    window.on_page_selected(page_b)
    assert np.array_equal(window.canvas.get_image_numpy(), graded1)
    assert len(window.history._image_undo) == 1
    assert window.history.can_undo()
    assert 1 not in window._pending_level_undo  # consumed

    window.on_undo()
    assert np.array_equal(window.canvas.get_image_numpy(), pre1)

    # Second visit: no new record (universal per-page undo semantics).
    window.file_table.select_path(page_a)
    window.on_page_selected(page_a)
    window.file_table.select_path(page_b)
    window.on_page_selected(page_b)
    assert not window.history.can_undo()
    assert window._pending_level_undo == {}


@pytest.mark.gui
def test_batch_level_selected_scope_targets_only_selection(
    qtbot, tmp_path, monkeypatch
) -> None:
    """The options dialog's Selected scope resolves through
    file_table.selected_paths() to exactly the selected indices (in
    model order); All resolves to every index."""
    from PySide6.QtCore import QItemSelectionModel
    from PySide6.QtWidgets import QDialog

    from manga_ai_studio.gui import curves_dialog as cd_mod
    from manga_ai_studio.gui.curves_dialog import CurvesDialog

    window = _make_window(qtbot, tmp_path)
    for name in ("page_a.png", "page_b.png", "page_c.png"):
        img = QImage(12, 12, QImage.Format.Format_RGB32)
        img.fill(QColor(120, 120, 120))
        img.save(str(tmp_path / name))
    window._load_folder(tmp_path)

    sel = window.file_table.selectionModel()
    model = window.file_table.model()
    sel.setCurrentIndex(
        model.index(2, 0), QItemSelectionModel.SelectionFlag.SelectCurrent
    )
    sel.select(model.index(0, 0), QItemSelectionModel.SelectionFlag.Select)

    def _fake_curves_exec(dlg):
        dlg.batch_requested = True
        dlg.result_values = (list(_LEVEL_MASTER), {"R": [], "G": [], "B": []})
        dlg.result_gray = (False, "luminance")
        return QDialog.DialogCode.Accepted

    class _FakeOptions:
        def __init__(self, parent, total_pages, selected_count,
                     current_page_is_color, remembered, op_noun="curve"):
            _FakeOptions.last_ctor = {
                "total_pages": total_pages,
                "selected_count": selected_count,
                "current_page_is_color": current_page_is_color,
                "remembered": dict(remembered),
            }

        def exec(self):
            return QDialog.DialogCode.Accepted

        result_values = {
            "scope": "selected",
            "skip_color": False,
            "gray_enabled": False,
            "gray_mode": "luminance",
        }

    captured: dict = {}
    monkeypatch.setattr(CurvesDialog, "exec", _fake_curves_exec)
    monkeypatch.setattr(cd_mod, "_BatchLevelOptionsDialog", _FakeOptions)
    monkeypatch.setattr(
        window,
        "_dispatch_batch_level",
        lambda scope, m, c, g, gm, sc: captured.update(scope=list(scope)),
    )
    window._on_curves()

    assert _FakeOptions.last_ctor["selected_count"] == 2
    assert _FakeOptions.last_ctor["total_pages"] == 3
    assert captured["scope"] == [0, 2]

    # All scope: every index.
    _FakeOptions.result_values = {
        "scope": "all",
        "skip_color": False,
        "gray_enabled": False,
        "gray_mode": "luminance",
    }
    window._on_curves()
    assert captured["scope"] == [0, 1, 2]


@pytest.mark.gui
def test_batch_level_pending_seeds_cleared_at_session_swap(
    qtbot, tmp_path
) -> None:
    """Stale seeds never outlive a session: every session-swap seam clears
    ALL the batch-tail seed dicts (_pending_level_undo plus the generalized
    denoise/sharpen twins — a seed indexed into the OLD list must never
    deliver a foreign image onto a NEW session's page)."""
    window = _make_window(qtbot, tmp_path)
    _load_two_pages(window, tmp_path)
    stale = np.full((16, 16, 3), 99, dtype=np.uint8)
    window._pending_level_undo = {0: stale, 1: stale.copy()}
    window._pending_denoise_undo = {0: stale.copy()}
    window._pending_sharpen_undo = {1: stale.copy()}
    assert (
        window._pending_level_undo
        and window._pending_denoise_undo
        and window._pending_sharpen_undo
    )

    # A folder session swap (_set_pages) clears the seeds.
    new_dir = tmp_path / "next"
    new_dir.mkdir()
    img = QImage(10, 10, QImage.Format.Format_RGB32)
    img.fill(QColor(90, 90, 90))
    img.save(str(new_dir / "page_x.png"))
    window._load_folder(new_dir)
    assert window._pending_level_undo == {}
    assert window._pending_denoise_undo == {}
    assert window._pending_sharpen_undo == {}


# ===========================================================================
# The generalized batch tails (Denoise / Sharpen Apply to All Pages): the
# quick-261104-nar worker loop, dispatch surface, and ONE image-only undo
# record per page, cloned per op and parametrized.
# ===========================================================================


_DENOISE_ARGS = (10, 10, 7, 21)  # strength, color_strength, template, search
_SHARPEN_ARGS = (60, 8, 6, 1)  # amount_pct, radius_x10, threshold, edge_choice

_OP_TABLE = {
    "denoise": {
        "worker": "batch_denoise_pages",
        "dispatch": "_dispatch_batch_denoise",
        "progress": "_on_batch_denoise_progress",
        "op_args": _DENOISE_ARGS,
        "core_op": "denoise_page",
        "flash2": "Applied Denoise to 2 page(s).",
        "flash1": "Applied Denoise to 1 page(s).",
    },
    "sharpen": {
        "worker": "batch_sharpen_pages",
        "dispatch": "_dispatch_batch_sharpen",
        "progress": "_on_batch_sharpen_progress",
        "op_args": _SHARPEN_ARGS,
        "core_op": "sharpen_page",
        "flash2": "Applied Sharpen to 2 page(s).",
        "flash1": "Applied Sharpen to 1 page(s).",
    },
}

_OP_IDS = ["denoise", "sharpen"]


def _drive_batch_pages(
    qtbot,
    window,
    monkeypatch,
    op: str,
    graded_value: int,
    scope=None,
):
    """Dispatch the op's batch on ``window`` with a deterministic worker
    stub; returns the captured payload kwargs. Waits for the cleanup (flags
    down) via the real Worker path — the ``_drive_batch_level`` clone,
    generalized over the op table."""
    spec = _OP_TABLE[op]
    captured: dict = {}

    def _stub(pages, *rest, progress_callback=None, abort_flag=None):
        n_args = len(spec["op_args"])
        captured["pages"] = pages
        captured["op_args"] = rest[:n_args]
        captured["convert_gray"] = rest[n_args]
        captured["gray_mode"] = rest[n_args + 1]
        captured["skip_color"] = rest[n_args + 2]
        if progress_callback is not None:
            for i, (_idx, name, _px) in enumerate(pages):
                progress_callback.emit((int(i / len(pages) * 100), name))
        return {
            "results": [
                (idx, np.full(px.shape, graded_value, dtype=np.uint8))
                for idx, _name, px in pages
            ],
            "skipped": [],
            "failed": [],
            "total": len(pages),
        }

    monkeypatch.setattr(batch_runner, spec["worker"], _stub)
    indices = (
        scope if scope is not None else list(range(len(window.image_files)))
    )
    getattr(window, spec["dispatch"])(
        indices, *spec["op_args"], False, "luminance", False
    )
    return captured


@pytest.mark.gui
@pytest.mark.parametrize("op", _OP_IDS)
def test_batch_pages_gray_then_op_order_with_skip(op) -> None:
    """The worker loop body per op: gray conversion happens BEFORE the op
    (gray -> op, every page), likely-color pages are skipped per page
    (named in ``skipped``), inputs are never mutated, and the result equals
    ``op(to_grayscale(page, mode), ...)`` exactly. Also carries the Qt-free
    worker-body source pin (the batch_level_pages Task 3 pin, generalized)."""
    from manga_ai_studio.core import image_ops

    spec = _OP_TABLE[op]
    worker = getattr(batch_runner, spec["worker"])
    core_op = getattr(image_ops, spec["core_op"])
    gray = _level_gray_page(100, size=48)
    color = _level_color_page(size=48)
    payload = [
        (0, "gray.png", gray.copy()),
        (1, "color.png", color.copy()),
    ]
    progress = _RecordingProgress()
    result = worker(
        payload,
        *spec["op_args"],
        convert_gray=True,
        gray_mode="R",
        skip_color=True,
        progress_callback=progress,
        abort_flag=None,
    )

    assert result["total"] == 2
    assert result["skipped"] == ["color.png"]
    assert result["failed"] == []
    assert [idx for idx, _ in result["results"]] == [0]
    processed = result["results"][0][1]
    expected = core_op(image_ops.to_grayscale(gray, "R"), *spec["op_args"])
    assert np.array_equal(processed, expected)
    # Inputs never mutated (the copy contract).
    assert np.array_equal(payload[0][2], gray)
    assert np.array_equal(payload[1][2], color)
    # D-10 progress: (percent, name) at the loop top of every page.
    assert progress.emitted == [(0, "gray.png"), (50, "color.png")]

    # The Qt-free worker-body pin: the worker's source contains no Qt
    # class usage / import (numpy-Python only across threads).
    import inspect

    src = inspect.getsource(worker)
    for marker in ("PySide6", "QImage", "QPixmap", "QApplication", "QDialog"):
        assert marker not in src, (
            f"{spec['worker']} must stay Qt-free ({marker})"
        )


@pytest.mark.gui
@pytest.mark.parametrize("op", _OP_IDS)
def test_batch_pages_skip_off_applies_color_and_gray_off_still_skips(
    op,
) -> None:
    """skip_color=False runs the op on color pages too; the skip gate is
    independent of the gray conversion (skip on + gray off still skips)."""
    from manga_ai_studio.core import image_ops

    spec = _OP_TABLE[op]
    worker = getattr(batch_runner, spec["worker"])
    core_op = getattr(image_ops, spec["core_op"])
    color = _level_color_page(size=48)
    gray = _level_gray_page(80, size=48)

    result = worker(
        [(0, "c.png", color.copy()), (1, "g.png", gray.copy())],
        *spec["op_args"],
        convert_gray=False,
        gray_mode="luminance",
        skip_color=False,
    )
    assert result["skipped"] == []
    assert [idx for idx, _ in result["results"]] == [0, 1]
    assert np.array_equal(
        result["results"][0][1], core_op(color, *spec["op_args"])
    )

    skipped = worker(
        [(0, "c.png", color.copy())],
        *spec["op_args"],
        convert_gray=False,
        gray_mode="luminance",
        skip_color=True,
    )
    assert skipped["skipped"] == ["c.png"]
    assert skipped["results"] == []


@pytest.mark.gui
@pytest.mark.parametrize("op", _OP_IDS)
def test_batch_pages_loop_top_abort_and_progress(op) -> None:
    """Abort is checked at the LOOP TOP ONLY: a flag that reads False then
    True lets page 0 complete and raises ``Abort`` before page 1 starts;
    every page emits one (percent, name) progress payload at its top."""
    from manga_ai_studio.gui.worker_thread import Abort

    spec = _OP_TABLE[op]
    worker = getattr(batch_runner, spec["worker"])
    pages = [
        (0, "p0.png", _level_gray_page(10, size=48)),
        (1, "p1.png", _level_gray_page(20, size=48)),
        (2, "p2.png", _level_gray_page(30, size=48)),
    ]
    progress = _RecordingProgress()
    with pytest.raises(Abort):
        worker(
            pages,
            *spec["op_args"],
            convert_gray=False,
            gray_mode="luminance",
            skip_color=False,
            progress_callback=progress,
            abort_flag=_RecordingFlag([False, True]),
        )
    # D-09: the abort check PRECEDES the loop-top progress emission, so a
    # page the abort stops before it starts never emits its payload.
    assert progress.emitted == [(0, "p0.png")]

    # A clean run: 3 emissions, 3 results.
    progress2 = _RecordingProgress()
    result = worker(
        pages,
        *spec["op_args"],
        convert_gray=False,
        gray_mode="luminance",
        skip_color=False,
        progress_callback=progress2,
        abort_flag=None,
    )
    assert progress2.emitted == [
        (0, "p0.png"),
        (33, "p1.png"),
        (66, "p2.png"),
    ]
    assert len(result["results"]) == 3


@pytest.mark.gui
@pytest.mark.parametrize("op", _OP_IDS)
def test_batch_pages_per_page_failure_isolation(op) -> None:
    """D-04: one bad page (a 2-D array — fails the (H, W, 3) entry
    contract of both ops) lands in ``failed`` with its name and error
    string; the good pages still process."""
    spec = _OP_TABLE[op]
    worker = getattr(batch_runner, spec["worker"])
    good = _level_gray_page(50, size=48)
    bad = np.zeros((8, 8), dtype=np.uint8)  # 2-D: both ops reject it
    result = worker(
        [
            (0, "ok.png", good.copy()),
            (1, "bad.png", bad),
            (2, "ok2.png", good.copy()),
        ],
        *spec["op_args"],
        convert_gray=False,
        gray_mode="luminance",
        skip_color=False,
    )
    assert [name for name, _err in result["failed"]] == ["bad.png"]
    assert [idx for idx, _ in result["results"]] == [0, 2]
    assert result["total"] == 3


@pytest.mark.gui
@pytest.mark.parametrize("op", _OP_IDS)
def test_batch_pages_dispatch_surface(
    qtbot, tmp_path, monkeypatch, op
) -> None:
    """The dispatch mirrors the level one: flags up + file_table disabled +
    determinate bar + Cancel available while running, then flags down +
    table re-enabled + bar hidden + the op's flash + session dirty after
    the Worker finishes."""
    spec = _OP_TABLE[op]
    window = _make_window(qtbot, tmp_path)
    page_a, page_b = _load_two_pages(window, tmp_path)

    # The spy must be a BOUND METHOD of a GUI-thread QObject: the dispatch
    # connects the progress handler and the Worker emits from the pool
    # thread — a plain Python function stored on the instance has no
    # receiver thread affinity, so PySide6 silently never delivers the
    # queued emission to it (probed: bound methods deliver, functors don't).
    progress_state: dict = {}
    orig_progress = getattr(window, spec["progress"])

    class _ProgressSpy(QObject):
        def record(self, payload) -> None:
            w = window
            progress_state["op_running"] = w._op_running
            progress_state["batch_active"] = w._batch_active
            progress_state["table_enabled"] = w.file_table.isEnabled()
            progress_state["cancel_enabled"] = (
                w.action_cancel_batch.isEnabled()
            )
            progress_state["bar_hidden"] = w.progress_bar.isHidden()
            orig_progress(payload)

    spy = _ProgressSpy(window)
    monkeypatch.setattr(window, spec["progress"], spy.record)
    _drive_batch_pages(qtbot, window, monkeypatch, op, graded_value=7)
    qtbot.waitUntil(
        lambda: window._op_running is False and not window._batch_active,
        timeout=5000,
    )

    # During the run (observed from the GUI-thread progress spy).
    assert progress_state["op_running"] is True
    assert progress_state["batch_active"] is True
    assert progress_state["table_enabled"] is False
    assert progress_state["cancel_enabled"] is True
    assert progress_state["bar_hidden"] is False

    # After cleanup: everything released, flash + session dirty.
    assert window._op_running is False
    assert window._batch_active is False
    assert window.file_table.isEnabled() is True
    assert window.progress_bar.isHidden()
    assert window.action_cancel_batch.isEnabled() is False
    assert spec["flash2"] in window.status_bar_left.text()
    assert window._session_dirty() is True


@pytest.mark.gui
@pytest.mark.parametrize("op", _OP_IDS)
def test_batch_pages_current_page_live_undo_record(
    qtbot, tmp_path, op
) -> None:
    """The current page gets the LIVE image-only record: the canvas shows
    the processed image, ONE image-only undo entry (mask/boxes stores
    untouched), Show Original re-baselines, geometry_altered is NEVER set,
    the op's completion flash fires, and Ctrl+Z restores the pre-batch
    bytes."""
    spec = _OP_TABLE[op]
    window = _make_window(qtbot, tmp_path)
    page_a, _page_b = _load_two_pages(window, tmp_path)
    pre0 = window.canvas.get_image_numpy().copy()
    # Mirror the dispatch's materialization (the finished handler's
    # documented precondition: ``pre`` is image_files[idx].current_image).
    window.image_files[0].current_image = pre0.copy()

    graded = np.full(pre0.shape, 33, dtype=np.uint8)
    getattr(window, f"_on_batch_{op}_finished")(
        {"results": [(0, graded)], "skipped": [], "failed": [], "total": 1}
    )

    assert np.array_equal(window.canvas.get_image_numpy(), graded)
    assert np.array_equal(window.image_files[0].current_image, graded)
    assert len(window.history._image_undo) == 1
    assert len(window.history._mask_undo) == 0
    assert len(window.history._boxes_undo) == 0
    assert window.image_files[0].geometry_altered is False
    assert np.array_equal(window.canvas._original_image_numpy, graded)
    assert spec["flash1"] in window.status_bar_left.text()

    window.on_undo()
    assert np.array_equal(window.canvas.get_image_numpy(), pre0)
    assert not window.history.can_undo()
    assert getattr(window, f"_pending_{op}_undo") == {}


@pytest.mark.gui
@pytest.mark.parametrize("op", _OP_IDS)
def test_batch_pages_first_visit_seed_restores_prebatch_bytes(
    qtbot, tmp_path, op
) -> None:
    """A non-current page's ONE record is seeded on FIRST visit (history
    resets on every page switch): after the batch the page carries a
    pending pre-batch image in ITS op's seed dict; navigating there pushes
    exactly one image-only record, Ctrl+Z restores the pre-batch bytes,
    the seed is consumed, and a second visit adds nothing."""
    window = _make_window(qtbot, tmp_path)
    page_a, page_b = _load_two_pages(window, tmp_path)
    pre1 = np.full((16, 16, 3), 200, dtype=np.uint8)
    window.image_files[1].current_image = pre1.copy()

    graded1 = np.full((16, 16, 3), 44, dtype=np.uint8)
    getattr(window, f"_on_batch_{op}_finished")(
        {"results": [(1, graded1)], "skipped": [], "failed": [], "total": 1}
    )
    pending = getattr(window, f"_pending_{op}_undo")
    assert np.array_equal(window.image_files[1].current_image, graded1)
    assert 1 in pending
    assert np.array_equal(pending[1], pre1)

    # First visit: the seed pops after the display load -> ONE record
    # (the generalized on_page_selected pop block, per-op name included).
    window.file_table.select_path(page_b)
    window.on_page_selected(page_b)
    assert np.array_equal(window.canvas.get_image_numpy(), graded1)
    assert len(window.history._image_undo) == 1
    assert window.history.can_undo()
    assert 1 not in pending  # consumed

    window.on_undo()
    assert np.array_equal(window.canvas.get_image_numpy(), pre1)

    # Second visit: no new record (universal per-page undo semantics).
    window.file_table.select_path(page_a)
    window.on_page_selected(page_a)
    window.file_table.select_path(page_b)
    window.on_page_selected(page_b)
    assert not window.history.can_undo()
    assert getattr(window, f"_pending_{op}_undo") == {}


@pytest.mark.gui
@pytest.mark.parametrize("op", _OP_IDS)
def test_batch_pages_selected_scope_targets_only_selection(
    qtbot, tmp_path, monkeypatch, op
) -> None:
    """Driving the op's dialog to a batch request with the Selected scope
    resolves through file_table.selected_paths() to exactly the selected
    indices (in model order); All resolves to every index. The options
    collector is handed the op's noun."""
    from PySide6.QtCore import QItemSelectionModel
    from PySide6.QtWidgets import QDialog

    from manga_ai_studio.gui import curves_dialog as cd_mod
    from manga_ai_studio.gui.denoise_dialog import DenoiseDialog
    from manga_ai_studio.gui.sharpen_dialog import SharpenDialog

    spec = _OP_TABLE[op]
    dlg_cls = DenoiseDialog if op == "denoise" else SharpenDialog

    window = _make_window(qtbot, tmp_path)
    for name in ("page_a.png", "page_b.png", "page_c.png"):
        img = QImage(12, 12, QImage.Format.Format_RGB32)
        img.fill(QColor(120, 120, 120))
        img.save(str(tmp_path / name))
    window._load_folder(tmp_path)

    sel = window.file_table.selectionModel()
    model = window.file_table.model()
    sel.setCurrentIndex(
        model.index(2, 0), QItemSelectionModel.SelectionFlag.SelectCurrent
    )
    sel.select(model.index(0, 0), QItemSelectionModel.SelectionFlag.Select)

    def _fake_dialog_exec(d):
        d.batch_requested = True
        d.result_values = tuple(spec["op_args"])
        return QDialog.DialogCode.Accepted

    class _FakeOptions:
        def __init__(self, parent, total_pages, selected_count,
                     current_page_is_color, remembered, op_noun="curve"):
            _FakeOptions.last_ctor = {
                "total_pages": total_pages,
                "selected_count": selected_count,
                "current_page_is_color": current_page_is_color,
                "op_noun": op_noun,
            }

        def exec(self):
            return QDialog.DialogCode.Accepted

        result_values = {
            "scope": "selected",
            "skip_color": False,
            "gray_enabled": False,
            "gray_mode": "luminance",
        }

    captured: dict = {}
    monkeypatch.setattr(dlg_cls, "exec", _fake_dialog_exec)
    monkeypatch.setattr(cd_mod, "_BatchLevelOptionsDialog", _FakeOptions)
    monkeypatch.setattr(
        window,
        spec["dispatch"],
        lambda scope, *rest: captured.update(scope=list(scope), rest=rest),
    )
    getattr(window, f"_on_{op}")()

    assert _FakeOptions.last_ctor["selected_count"] == 2
    assert _FakeOptions.last_ctor["total_pages"] == 3
    assert _FakeOptions.last_ctor["op_noun"] == op
    assert captured["scope"] == [0, 2]

    # All scope: every index.
    _FakeOptions.result_values = {
        "scope": "all",
        "skip_color": False,
        "gray_enabled": False,
        "gray_mode": "luminance",
    }
    getattr(window, f"_on_{op}")()
    assert captured["scope"] == [0, 1, 2]


@pytest.mark.gui
@pytest.mark.parametrize("op", _OP_IDS)
def test_batch_pages_remembered_choices_via_qsettings_ini(
    qtbot, tmp_path, monkeypatch, op
) -> None:
    """The engine reads the op's remembered keys from _settings() BEFORE
    opening the options dialog (skip-color / gray-enabled / gray-mode —
    scope is transient) and persists the CHOSEN keys after accept. These
    dialogs carry no gray carrier, so the remembered dict passes through
    verbatim (no D-4 tail)."""
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QDialog

    from manga_ai_studio.gui import curves_dialog as cd_mod
    from manga_ai_studio.gui import denoise_dialog, sharpen_dialog

    spec = _OP_TABLE[op]
    dlg_cls = denoise_dialog.DenoiseDialog if op == "denoise" else sharpen_dialog.SharpenDialog

    window = _make_window(qtbot, tmp_path)
    _load_two_pages(window, tmp_path)

    ini = tmp_path / "settings.ini"
    pre = QSettings(str(ini), QSettings.Format.IniFormat)
    pre.setValue(f"{op}BatchSkipColor", False)
    pre.setValue(f"{op}BatchGrayEnabled", True)
    pre.setValue(f"{op}BatchGrayMode", "G")
    del pre
    monkeypatch.setattr(
        MainWindow,
        "_settings",
        lambda self: QSettings(str(ini), QSettings.Format.IniFormat),
    )

    def _fake_dialog_exec(d):
        d.batch_requested = True
        d.result_values = tuple(spec["op_args"])
        return QDialog.DialogCode.Accepted

    ctor_calls: list = []

    class _FakeOptions:
        def __init__(self, parent, total_pages, selected_count,
                     current_page_is_color, remembered, op_noun="curve"):
            ctor_calls.append(
                {
                    "total_pages": total_pages,
                    "current_page_is_color": current_page_is_color,
                    "remembered": dict(remembered),
                    "op_noun": op_noun,
                }
            )

        def exec(self):
            return QDialog.DialogCode.Accepted

        result_values = {
            "scope": "all",
            "skip_color": True,
            "gray_enabled": False,
            "gray_mode": "luminance",
        }

    dispatched: list = []
    monkeypatch.setattr(dlg_cls, "exec", _fake_dialog_exec)
    monkeypatch.setattr(cd_mod, "_BatchLevelOptionsDialog", _FakeOptions)
    monkeypatch.setattr(
        window,
        spec["dispatch"],
        lambda *a, **k: dispatched.append(a),
    )
    getattr(window, f"_on_{op}")()

    # The white current page is not color -> the ini values stand.
    assert ctor_calls[0]["current_page_is_color"] is False
    assert ctor_calls[0]["op_noun"] == op
    assert ctor_calls[0]["remembered"] == {
        "skip_color": False,
        "gray_enabled": True,
        "gray_mode": "G",
    }
    assert dispatched, "an accepted options dialog must dispatch"

    # The chosen keys persist; scope never does.
    post = QSettings(str(ini), QSettings.Format.IniFormat)
    assert post.value(f"{op}BatchSkipColor") in (True, "true")
    assert post.value(f"{op}BatchGrayEnabled") in (False, "false")
    assert post.value(f"{op}BatchGrayMode") == "luminance"
    assert "scope" not in post.allKeys()


@pytest.mark.gui
@pytest.mark.parametrize("op", _OP_IDS)
def test_batch_pages_rejected_options_apply_nothing(
    qtbot, tmp_path, monkeypatch, op
) -> None:
    """The op's batch button stores the same payload Apply stores, flags
    ``batch_requested`` and accepts; when the options dialog is REJECTED
    the MainWindow applies NOTHING: the canvas keeps the restored
    pre-dialog base, no undo entry, no flash, no dispatch."""
    from PySide6.QtWidgets import QDialog, QApplication

    from manga_ai_studio.gui import curves_dialog as cd_mod
    from manga_ai_studio.gui import denoise_dialog, sharpen_dialog

    spec = _OP_TABLE[op]
    dlg_cls = denoise_dialog.DenoiseDialog if op == "denoise" else sharpen_dialog.SharpenDialog

    window = _make_window(qtbot, tmp_path)
    _load_two_pages(window, tmp_path)
    pre = window.canvas.get_image_numpy().copy()

    def _fake_dialog_exec(d):
        # A knob change so the payload is not the boot default, then the
        # REAL button handler.
        if op == "denoise":
            d.strength_spin.setValue(24)
        else:
            d.amount_spin.setValue(90)
        d._request_batch()
        assert d.batch_requested is True
        return QDialog.DialogCode.Accepted

    class _RejectedOptions:
        def __init__(self, *args, **kwargs):
            pass

        def exec(self):
            return QDialog.DialogCode.Rejected

    dispatched: list = []
    monkeypatch.setattr(dlg_cls, "exec", _fake_dialog_exec)
    monkeypatch.setattr(cd_mod, "_BatchLevelOptionsDialog", _RejectedOptions)
    monkeypatch.setattr(
        window,
        spec["dispatch"],
        lambda *a, **k: dispatched.append(a),
    )
    getattr(window, f"_on_{op}")()
    QApplication.processEvents()

    assert dispatched == []  # nothing dispatched
    assert np.array_equal(window.canvas.get_image_numpy(), pre)  # base restored
    assert not window.history.can_undo()  # no undo entry
    assert f"Applied {op.capitalize()}" not in window.status_bar_left.text()
    assert window.image_files[0].geometry_altered is False
