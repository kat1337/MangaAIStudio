"""GUI tests for the image-op dialogs + rotate apply path (plan 05-06, PROJ-04).

Covers the TRACER rotate end-to-end (Task 1), and the Resize dialog + Show
Original gating (Task 3) against the real ``MainWindow`` (pytest-qt) with
``tmp_path`` fixture pages:

- Rotate: menu action -> ``_apply_geometry_op`` -> canvas transform (image +
  mask + boxes together) -> ONE geometry undo entry -> single Ctrl+Z restores
  all three -> ``geometry_altered`` True -> status flash -> post-op Show
  Original (D-14).
- Resize: dialog contract (current dims / aspect lock / unit toggle / ranges)
  + end-to-end apply (LANCZOS image / NEAREST mask / int-scaled boxes).

The Levels dialog lifecycle tests migrated to the CurvesDialog suite in plan
06-05 (the D-01 supersession) — they live in ``test_gui_curves_dialog.py``.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image as PILImage
from PySide6.QtGui import QFontInfo
from PySide6.QtWidgets import QApplication, QDialog

from manga_ai_studio.config.profile_manager import ProfileManager
from manga_ai_studio.core.box_model import USER, PageBox
from manga_ai_studio.core.mask_editor import (
    mask_to_numpy_binary,
    numpy_binary_to_mask_qimage,
)
from manga_ai_studio.gui.main_window import MainWindow
from manga_ai_studio.gui.resize_dialog import ResizeDialog
from panelcleaner.structures import Box


# ---------------------------------------------------------------- helpers

def _window_with_page(qtbot, tmp_path, size=(60, 40)) -> MainWindow:
    """A MainWindow with one real page open (the canvas shows the page)."""
    folder = tmp_path / "chapter"
    folder.mkdir(parents=True, exist_ok=True)
    w, h = size
    PILImage.new("RGB", (w, h), color=(40, 80, 120)).save(folder / "page_01.png")
    pm = ProfileManager(tmp_path / "config")
    window = MainWindow(pm)
    qtbot.addWidget(window)
    window._load_folder(folder)
    QApplication.processEvents()
    return window


def _seed_mask_and_box(window: MainWindow) -> tuple[np.ndarray, PageBox]:
    """Seed a binary mask + one user box (suppressed — no undo push).

    Returns ``(mask_bin, box)`` so tests can assert the transformed values.
    """
    img = window.canvas.get_image_numpy()
    h, w = img.shape[:2]
    mask_bin = np.zeros((h, w), dtype=np.uint8)
    mask_bin[10:20, 30:50] = 255
    window.canvas.set_mask(numpy_binary_to_mask_qimage(mask_bin))
    box = PageBox(box=Box(30, 10, 50, 20), origin=USER)
    window._suppress_boxes_push = True
    try:
        window.canvas.set_boxes([box], [])
    finally:
        window._suppress_boxes_push = False
    return mask_bin, box


# ===========================================================================
# Task 1 (TRACER) — Rotate end-to-end
# ===========================================================================

@pytest.mark.gui
def test_rotate_90cw_end_to_end(qtbot, tmp_path) -> None:
    """_rotate_page(-1) applies 90° CW with full undo fidelity (plan 05-06).

    The TRACER contract: canvas image dims swap pixel-exact vs np.rot90 of the
    pre image; the mask rotates; the box bbox rotates; ONE geometry undo entry
    (the image/mask/boxes tail stamps match); a single Ctrl+Z restores all
    three; ``geometry_altered`` True; the status flash carries the rotate copy;
    Show Original shows the POST-op image (D-14).
    """
    window = _window_with_page(qtbot, tmp_path)  # 60x40 page -> (40, 60, 3)
    pre = window.canvas.get_image_numpy().copy()
    mask_bin, _box = _seed_mask_and_box(window)
    assert pre.shape[:2] == (40, 60)

    window._rotate_page(-1)
    QApplication.processEvents()

    # Image: dims swapped + pixel-exact vs np.rot90(k=-1) of the pre image.
    now = window.canvas.get_image_numpy()
    assert now.shape[:2] == (60, 40)
    assert np.array_equal(now, np.rot90(pre, k=-1))

    # Mask rotated with the same convention (binary 0/255 preserved).
    assert np.array_equal(
        mask_to_numpy_binary(window.canvas.get_mask()), np.rot90(mask_bin, k=-1)
    )

    # Box bbox rotated: (x,y) -> (h-1-y, x) for CW on the 60x40 page.
    rotated_box = window.canvas.boxes_snapshot()[0].box.as_tuple
    assert rotated_box == (19, 30, 29, 50)

    # ONE geometry undo entry: the three stores share one tail stamp.
    hist = window.history
    stamps = {
        "image": hist._image_undo[-1][0],
        "mask": hist._mask_undo[-1][0],
        "boxes": hist._boxes_undo[-1][0],
    }
    assert stamps["image"] == stamps["mask"] == stamps["boxes"]

    # geometry_altered True + status flash.
    assert window.image_files[0].geometry_altered is True
    assert "Rotated 90\u00b0 CW." in window.status_bar_left.text()

    # Show Original re-baselines to the POST-op image (D-14).
    assert np.array_equal(window.canvas._original_image_numpy, now)
    window.canvas.show_original(True)
    assert np.array_equal(window.canvas.get_image_numpy(), now)

    # ONE Ctrl+Z restores image + mask + boxes together.
    window.on_undo()
    QApplication.processEvents()
    assert np.array_equal(window.canvas.get_image_numpy(), pre)
    assert np.array_equal(
        mask_to_numpy_binary(window.canvas.get_mask()), mask_bin
    )
    assert window.canvas.boxes_snapshot()[0].box.as_tuple == (30, 10, 50, 20)


# ===========================================================================
# Task 3 — Resize dialog contract + end-to-end apply
# ===========================================================================

@pytest.mark.gui
def test_resize_dialog_font_14px(qtbot) -> None:
    """D-12 typography: ResizeDialog's base font renders at 14px Body —
    dialog field values and labels (UI-SPEC typography table row)."""
    dlg = ResizeDialog(current_w=60, current_h=40)
    qtbot.addWidget(dlg)
    assert QFontInfo(dlg.font()).pixelSize() == 14


@pytest.mark.gui
def test_resize_dialog_contract(qtbot) -> None:
    """ResizeDialog opens at the current dims with the full number contract.

    UI-SPEC surface 26: current-dim initialization; aspect lock recomputes
    the other field (rounded, >= 1) and unlocking frees it; % mode applies
    to the current dimension with the label showing resulting px; ranges
    clamp 1..100000 px / 1..1000 percent.
    """
    dlg = ResizeDialog(current_w=60, current_h=40)
    qtbot.addWidget(dlg)

    # Opens at the current dims, aspect lock checked by default.
    assert dlg.width_spin.value() == 60
    assert dlg.height_spin.value() == 40
    assert dlg.aspect_check.isChecked()
    assert dlg.unit_combo.currentIndex() == 0  # pixels default

    # Locked: editing the dominant field recomputes the other (rounded, >=1).
    dlg.width_spin.setValue(30)
    assert dlg.height_spin.value() == 20  # round(30 * 40 / 60)
    assert "Result: 30 \u00d7 20 px" in dlg.result_label.text()

    # Unlocking frees the other field.
    dlg.aspect_check.setChecked(False)
    dlg.height_spin.setValue(40)
    assert dlg.width_spin.value() == 30  # untouched

    # % mode applies to the current dimension; the label shows resulting px.
    dlg.unit_combo.setCurrentIndex(1)  # percent (30px/60 -> 50%, 40px/40 -> 100%)
    assert dlg.width_spin.value() == 50
    assert dlg.height_spin.value() == 100
    assert "Result: 30 \u00d7 40 px" in dlg.result_label.text()
    dlg.width_spin.setValue(50)
    assert "Result: 30 \u00d7 40 px" in dlg.result_label.text()

    # Ranges clamp: 1..100000 px, 1..1000 percent.
    dlg.unit_combo.setCurrentIndex(0)  # back to pixels
    assert dlg.width_spin.maximum() == 100000
    dlg.unit_combo.setCurrentIndex(1)
    assert dlg.width_spin.maximum() == 1000
    assert dlg.width_spin.minimum() == 1


@pytest.mark.gui
def test_resize_apply_end_to_end(qtbot, tmp_path, monkeypatch) -> None:
    """Resize Apply transforms image + mask + boxes with ONE undo entry.

    LANCZOS image / NEAREST mask (binary stays strictly 0/255 — no soft
    alpha drift, D-18/A8), boxes scaled int, ONE geometry entry,
    geometry_altered True (D-22), the resized-dims flash, and the post-resize
    Show Original re-baseline (D-14).
    """
    window = _window_with_page(qtbot, tmp_path)  # 60x40 page
    pre = window.canvas.get_image_numpy().copy()
    mask_bin, _box = _seed_mask_and_box(window)

    def _fake_exec(dlg):
        dlg.result_values = (30, 20)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ResizeDialog, "exec", _fake_exec)
    window._on_resize()
    QApplication.processEvents()

    # Image resized LANCZOS to the collected dims.
    now = window.canvas.get_image_numpy()
    assert now.shape[:2] == (20, 30)
    # Mask resized NEAREST: binary values only (0/255), correct dims.
    mask_now = mask_to_numpy_binary(window.canvas.get_mask())
    assert mask_now.shape[:2] == (20, 30)
    assert set(np.unique(mask_now)).issubset({0, 255})
    # Boxes scaled int: (30,10,50,20) at 0.5x -> (15,5,25,10).
    assert window.canvas.boxes_snapshot()[0].box.as_tuple == (15, 5, 25, 10)

    # ONE geometry entry across the three stores.
    hist = window.history
    assert len(hist._image_undo) == 1
    assert hist._image_undo[-1][0] == hist._mask_undo[-1][0] == hist._boxes_undo[-1][0]
    assert window.image_files[0].geometry_altered is True
    assert "Resized to 30 \u00d7 20." in window.status_bar_left.text()
    # Show Original re-baselines to the post-resize image (D-14).
    assert np.array_equal(window.canvas._original_image_numpy, now)


# ===========================================================================
# quick-260927-gde — the global Denoise tool (_on_denoise handler)
# ===========================================================================


def _fake_denoise_exec(values: tuple):
    """A DenoiseDialog.exec replacement: stores fixed result_values +
    accepts (the ResizeDialog _fake_exec pattern)."""

    def _exec(dlg):
        dlg.result_values = values
        return QDialog.DialogCode.Accepted

    return _exec


@pytest.mark.gui
def test_on_denoise_apply_pushes_one_image_only_entry(
    qtbot, tmp_path, monkeypatch
) -> None:
    """Apply commits ONE image-only geometry-free entry (the _on_curves
    contract): mask/boxes untouched, geometry_altered NOT set, the
    'Denoise applied.' flash, and the post-op D-14 re-baseline."""
    from manga_ai_studio.gui.denoise_dialog import DenoiseDialog

    window = _window_with_page(qtbot, tmp_path)
    pre = window.canvas.get_image_numpy().copy()
    mask_bin, _box = _seed_mask_and_box(window)

    monkeypatch.setattr(
        DenoiseDialog, "exec", _fake_denoise_exec((10, 10, 7, 21))
    )
    window._on_denoise()
    QApplication.processEvents()

    now = window.canvas.get_image_numpy()
    # The page really changed (a flat color page denoises almost to itself,
    # so assert the undo record + flash carry the change instead).
    assert now.shape == pre.shape
    # Geometry-free: mask + boxes untouched.
    assert np.array_equal(mask_to_numpy_binary(window.canvas.get_mask()), mask_bin)
    assert window.canvas.boxes_snapshot()[0].box.as_tuple == (30, 10, 50, 20)
    # ONE image-only entry.
    assert len(window.history._image_undo) == 1
    assert len(window.history._mask_undo) == 0
    assert len(window.history._boxes_undo) == 0
    assert window.image_files[0].geometry_altered is False
    assert "Denoise applied." in window.status_bar_left.text()
    # Show Original re-baselines to the post-op image (D-14).
    assert np.array_equal(window.canvas._original_image_numpy, now)

    # ONE Ctrl+Z restores the pre-dialog image byte-identical.
    window.on_undo()
    QApplication.processEvents()
    assert np.array_equal(window.canvas.get_image_numpy(), pre)
    assert not window.history.can_undo()


@pytest.mark.gui
def test_on_denoise_cancel_restores_base_silently(
    qtbot, tmp_path, monkeypatch
) -> None:
    """Cancel: the pre-dialog pixels are restored capture-suppressed and
    ZERO undo entries exist (no flash either)."""
    from manga_ai_studio.gui.denoise_dialog import DenoiseDialog

    window = _window_with_page(qtbot, tmp_path)
    pre = window.canvas.get_image_numpy().copy()
    # Baseline absent on a fresh folder-load page (the CR-01 state).
    assert window.canvas._original_image_numpy is None

    def _reject_exec(dlg):
        dlg.strength_spin.setValue(20)  # preview would mutate mid-dialog
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(DenoiseDialog, "exec", _reject_exec)
    window._on_denoise()
    QApplication.processEvents()

    assert np.array_equal(window.canvas.get_image_numpy(), pre)
    assert not window.history.can_undo()
    assert "Denoise applied." not in window.status_bar_left.text()
    # Capture-suppressed: the fresh-page baseline is still absent.
    assert window.canvas._original_image_numpy is None


@pytest.mark.gui
def test_on_denoise_gated_without_page_or_during_op(
    qtbot, tmp_path, monkeypatch
) -> None:
    """Early return when no page is open or an async op is running — the
    action AND the handler are both dark (the :2053 gate)."""
    from manga_ai_studio.gui.denoise_dialog import DenoiseDialog

    calls: list = []
    monkeypatch.setattr(
        DenoiseDialog,
        "exec",
        lambda dlg: calls.append(1) or QDialog.DialogCode.Accepted,
    )

    pm = ProfileManager(tmp_path / "cfg-empty")
    window = MainWindow(pm)
    qtbot.addWidget(window)
    assert not window.action_denoise.isEnabled()
    window._on_denoise()
    assert calls == []

    window2 = _window_with_page(qtbot, tmp_path)
    window2._op_running = True
    window2._refresh_action_states()
    assert not window2.action_denoise.isEnabled()
    window2._on_denoise()
    assert calls == []


@pytest.mark.gui
def test_on_denoise_apply_passes_result_values_to_denoise_page(
    qtbot, tmp_path, monkeypatch
) -> None:
    """The D-4 passthrough pin: the transform_fn hands EXACTLY the dialog's
    four result_values to ``core.image_ops.denoise_page`` — full-res apply
    passes the collected parameters through to the core math verbatim."""
    import manga_ai_studio.gui.main_window as mw

    window = _window_with_page(qtbot, tmp_path)
    seen: list[tuple] = []
    real_denoise_page = mw.image_ops.denoise_page

    def _spy_denoise_page(image_rgb, strength, color=None, template=7, search=21):
        seen.append((strength, color, template, search))
        return real_denoise_page(image_rgb, strength, color, template, search)

    monkeypatch.setattr(mw.image_ops, "denoise_page", _spy_denoise_page)
    monkeypatch.setattr(
        __import__(
            "manga_ai_studio.gui.denoise_dialog", fromlist=["DenoiseDialog"]
        ).DenoiseDialog,
        "exec",
        _fake_denoise_exec((13, 9, 5, 15)),
    )
    window._on_denoise()
    QApplication.processEvents()

    assert seen == [(13, 9, 5, 15)], (
        "the dialog's four values must reach denoise_page positionally"
    )


# ===========================================================================
# quick-260927-wl2 — the global Sharpen tool (_on_sharpen handler)
# ===========================================================================


def _fake_sharpen_exec(values: tuple):
    """A SharpenDialog.exec replacement: stores fixed result_values +
    accepts (the DenoiseDialog _fake_exec pattern)."""

    def _exec(dlg):
        dlg.result_values = values
        return QDialog.DialogCode.Accepted

    return _exec


@pytest.mark.gui
def test_on_sharpen_apply_pushes_one_image_only_entry(
    qtbot, tmp_path, monkeypatch
) -> None:
    """Apply commits ONE image-only geometry-free entry (the _on_denoise
    contract): mask/boxes untouched, geometry_altered NOT set, the
    'Sharpen applied.' flash, and the post-op D-14 re-baseline."""
    from manga_ai_studio.gui.sharpen_dialog import SharpenDialog

    window = _window_with_page(qtbot, tmp_path)
    pre = window.canvas.get_image_numpy().copy()
    mask_bin, _box = _seed_mask_and_box(window)

    monkeypatch.setattr(
        SharpenDialog, "exec", _fake_sharpen_exec((60, 8, 6, 1))
    )
    window._on_sharpen()
    QApplication.processEvents()

    now = window.canvas.get_image_numpy()
    assert now.shape == pre.shape
    # Geometry-free: mask + boxes untouched.
    assert np.array_equal(mask_to_numpy_binary(window.canvas.get_mask()), mask_bin)
    assert window.canvas.boxes_snapshot()[0].box.as_tuple == (30, 10, 50, 20)
    # ONE image-only entry.
    assert len(window.history._image_undo) == 1
    assert len(window.history._mask_undo) == 0
    assert len(window.history._boxes_undo) == 0
    assert window.image_files[0].geometry_altered is False
    assert "Sharpen applied." in window.status_bar_left.text()
    # Show Original re-baselines to the post-op image (D-14).
    assert np.array_equal(window.canvas._original_image_numpy, now)

    # ONE Ctrl+Z restores the pre-dialog image byte-identical.
    window.on_undo()
    QApplication.processEvents()
    assert np.array_equal(window.canvas.get_image_numpy(), pre)
    assert not window.history.can_undo()


@pytest.mark.gui
def test_on_sharpen_cancel_restores_base_silently(
    qtbot, tmp_path, monkeypatch
) -> None:
    """Cancel: the pre-dialog pixels are restored capture-suppressed and
    ZERO undo entries exist (no flash either)."""
    from manga_ai_studio.gui.sharpen_dialog import SharpenDialog

    window = _window_with_page(qtbot, tmp_path)
    pre = window.canvas.get_image_numpy().copy()
    # Baseline absent on a fresh folder-load page (the CR-01 state).
    assert window.canvas._original_image_numpy is None

    def _reject_exec(dlg):
        dlg.amount_spin.setValue(150)  # preview would mutate mid-dialog
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(SharpenDialog, "exec", _reject_exec)
    window._on_sharpen()
    QApplication.processEvents()

    assert np.array_equal(window.canvas.get_image_numpy(), pre)
    assert not window.history.can_undo()
    assert "Sharpen applied." not in window.status_bar_left.text()
    # Capture-suppressed: the fresh-page baseline is still absent.
    assert window.canvas._original_image_numpy is None


@pytest.mark.gui
def test_on_sharpen_gated_without_page_or_during_op(
    qtbot, tmp_path, monkeypatch
) -> None:
    """Early return when no page is open or an async op is running — the
    action AND the handler are both dark (the _on_denoise gate clone)."""
    from manga_ai_studio.gui.sharpen_dialog import SharpenDialog

    calls: list = []
    monkeypatch.setattr(
        SharpenDialog,
        "exec",
        lambda dlg: calls.append(1) or QDialog.DialogCode.Accepted,
    )

    pm = ProfileManager(tmp_path / "cfg-empty-sharpen")
    window = MainWindow(pm)
    qtbot.addWidget(window)
    assert not window.action_sharpen.isEnabled()
    window._on_sharpen()
    assert calls == []

    window2 = _window_with_page(qtbot, tmp_path)
    window2._op_running = True
    window2._refresh_action_states()
    assert not window2.action_sharpen.isEnabled()
    window2._on_sharpen()
    assert calls == []


@pytest.mark.gui
def test_on_sharpen_apply_passes_result_values_to_sharpen_page(
    qtbot, tmp_path, monkeypatch
) -> None:
    """The D-2 positional passthrough pin: the transform_fn hands EXACTLY
    the dialog's four result_values to ``core.image_ops.sharpen_page``
    positionally — ``(base, amount_pct, radius_x10, threshold,
    edge_choice)``."""
    import manga_ai_studio.gui.main_window as mw

    window = _window_with_page(qtbot, tmp_path)
    seen: list[tuple] = []
    real_sharpen_page = mw.image_ops.sharpen_page

    def _spy_sharpen_page(image_rgb, amount_pct, radius_x10, threshold, edge_choice):
        seen.append((amount_pct, radius_x10, threshold, edge_choice))
        return real_sharpen_page(
            image_rgb, amount_pct, radius_x10, threshold, edge_choice
        )

    monkeypatch.setattr(mw.image_ops, "sharpen_page", _spy_sharpen_page)
    monkeypatch.setattr(
        __import__(
            "manga_ai_studio.gui.sharpen_dialog", fromlist=["SharpenDialog"]
        ).SharpenDialog,
        "exec",
        _fake_sharpen_exec((90, 12, 4, 1)),
    )
    window._on_sharpen()
    QApplication.processEvents()

    assert seen == [(90, 12, 4, 1)], (
        "the dialog's four values must reach sharpen_page positionally"
    )


@pytest.mark.gui
def test_undo_op_label_knows_denoise_and_sharpen(qtbot, tmp_path) -> None:
    """D-5: ``_undo_op_label``'s known-op tuple carries BOTH 'denoise' and
    'sharpen' — neither op's undo flash falls back to the generic 'edit'
    label ('crop' stays a known op too)."""
    pm = ProfileManager(tmp_path / "cfg-undo-label")
    window = MainWindow(pm)
    qtbot.addWidget(window)
    assert window._undo_op_label("denoise") == "denoise"
    assert window._undo_op_label("sharpen") == "sharpen"
    assert window._undo_op_label("crop") == "crop"
