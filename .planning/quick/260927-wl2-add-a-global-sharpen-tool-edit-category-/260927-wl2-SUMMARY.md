---
task: 260927-wl2
title: Add a global sharpen tool (edit-category popup dialog like Denoise/Curves) — edge-masked, thresholded unsharp masking
status: complete
completed: "2026-09-28"
interpreter: C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe
base: 0d7c85d
commits:
  - 1a50208
  - 8c87b31
suite:
  baseline: 1592
  expected: 1614
  collected: 1614
  passed: 1606
  failed: 8
  failures: pre-existing environmental only (triaged byte-identical at baseline worktree 0d7c85d)
---

# Quick Task 260927-wl2 — Summary

## What shipped

### Task 1 — core op `sharpen_page` (commit `1a50208`)

- `manga_ai_studio/core/image_ops.py`: new Sharpen section after the Denoise
  section — `_SHARPEN_EDGE_FLOORS = (120.0, 80.0, 40.0)` (Gentle/Balanced/Strong),
  `_SHARPEN_MASK_SCALE = 160.0`, `_SHARPEN_MASK_SOFTEN_SIGMA = 1.0`, and
  `sharpen_page(image_rgb, amount_pct, radius_x10, threshold, edge_choice)` with
  the POSITIONAL-CONTRACT docstring (`sharpen_page(base, *dialog.result_values)`).
  Manual cv2 compose per RESEARCH §1.1/D-1 (no PIL.UnsharpMask): `G =
  GaussianBlur(I, sigma = radius_x10/10)`, `D = I − G`,
  `M = clip((ScharrMag(G) − floor)/160, 0, 1)` softened σ1.0 (Scharr = `cv2.Sobel
  (ksize=-1)` ×2 + `cv2.magnitude` of the BLURRED image), all-or-nothing gate
  `|D| >= T`, `hp = (amount_pct/100)·M·where(gate, D, 0)`,
  `clip(I + hp, 0, 255).astype(uint8)` — float32 intermediates, CLIP BEFORE CAST.
  Luma-only color path (D-2): D/gate/mask on `Y = 0.299R + 0.587G + 0.114B`, the
  SAME high-pass added to all three channels. Grayscale auto-dispatch reuses
  `_page_is_grayscale` (max channel delta ≤ 1) → single-plane pipeline →
  `np.stack` restack. Entry normalization reuses `_denoise_entry` verbatim
  ((H,W,3) uint8 + ValueError). Identity short-circuits: `amount_pct == 0` (clamped
  at 0) or `radius_x10 <= 0` → `arr.copy()`. Tail (H,W,3) shape-contract raise
  cloned from the denoise m-2 discipline. Input never mutated; explicit top-level
  `import cv2` added (cv2 was already transitively loaded via panelcleaner — core
  stays Qt-free).
- `tests/test_core/test_image_ops.py`: 9 new tests (RED first — all 9 failed with
  `AttributeError: no attribute 'sharpen_page'` before implementation):
  gate-below-threshold byte-identity + T=0 liveness, ink-step local-contrast
  rise, screentone ≤ 2 levels, halo overshoot ≤ a·step+1, grayscale restack
  byte-faithfulness, luma-only chroma-delta preservation, amount/radius-0
  identity (+ `is not` input), clip-before-cast no-wrap, never-mutate +
  bad-shape ValueError. File total 46 passed (37 pre-existing unchanged-green).

### Task 2 — SharpenDialog + wiring + D-5 (commit `8c87b31`)

- `manga_ai_studio/gui/sharpen_dialog.py` (new): `SharpenDialog` cloned from
  `denoise_dialog.py` — title "Sharpen", objectName "sharpen_dialog", `_DIALOG_QSS`
  copied VERBATIM (the f838e9a dark-chrome discipline), same `_PREVIEW_LONG_EDGE
  = 800` / `_PREVIEW_DEBOUNCE_MS = 300`, single-shot QTimer debounce,
  `self.finished.connect(self._preview_timer.stop)` VERBATIM (M-1). The 4
  ratified knobs: `amount_spin` 10..150 dflt 60, `radius_spin` 5..25 dflt 8,
  `threshold_spin` 0..25 dflt 6, `edge_combo` Gentle/Balanced/Strong dflt
  index 1. Tooltips carry the locked copy (Amount = halo rule/Amount-first,
  Radius = halo axis, Threshold = grain guard protecting Denoise's work,
  Edge mask = paper protection); helper label carries the expectation limit
  ("Sharpening steepens existing edges; it cannot recreate geometry erased by
  denoising.") + the reduced-resolution preview note. NO cost warning (the
  deliberate RESEARCH §2 divergence — ~11× cheaper than Denoise). `result_values`
  = pure-int 4-tuple `(amount, radius, threshold, edge_index)`, boot-default
  initialized, updated in `_on_apply`. `_render_preview_now` composes
  `image_ops.sharpen_page(self._preview_base, ...)` on the downscaled base;
  edge-combo `currentIndexChanged` joins the spins' `valueChanged` →
  `_on_parameter_changed`. Pure collector (page unmutated, no canvas attr).
- `manga_ai_studio/gui/main_window.py`: `action_sharpen = QAction("Sharpen…")`
  created beside `action_denoise` (state holder, NO menu entry — D-09),
  `triggered → _on_sharpen`, starts disabled; added to the
  `page_open and not _op_running` enablement loop; `_on_sharpen` clones
  `_on_denoise` exactly (gate, lazy import, `.copy()` base, capture-suppressed
  preview callback, Cancel silent restore, base-restore-before-apply,
  `sharpen_page(base, amount_pct, radius_x10, threshold, edge_choice)` in
  `transform_fn`, `_apply_geometry_op("sharpen", geometry=False, …,
  flash="Sharpen applied.")`); `_build_edit_section` passes
  `self.action_sharpen` as EditSection's 8th action; D-5: `_undo_op_label`
  known-op tuple is now `("rotate", "crop", "curves", "resize", "denoise",
  "sharpen")`.
- `manga_ai_studio/gui/side_panel.py`: EditSection gains required
  `sharpen_action` ctor param with the same None-guard raise pattern (comment
  updated 7th→"7th and 8th"), appended to `actions` — the grid's `i//2, i%2`
  lays out 4 rows × 2 cols automatically.

## Test-count ledger (+22: 9 core + 13 dialog/wiring)

- Task 1: 9 new test functions in `tests/test_core/test_image_ops.py`.
- Task 2: 13 new — 6 in new `tests/test_gui_sharpen_dialog.py` (theme pin,
  defaults surface, apply→result_values, debounce+downscale, pure collector,
  finished-stops-timer), 4 `_on_sharpen` handler tests + 1 D-5 pin in
  `tests/test_gui_image_dialogs.py`, 2 Edit-section mirrors in
  `tests/test_gui_edit_section.py` (default-action identity, click→`_on_sharpen`).
- Expected 1614 = 1592 + 22; **actual full-suite run: 1614 collected, 1606
  passed, 8 failed (all environmental, see triage below)** — confirmed twice at
  final HEAD `8c87b31`.

## Honest updates (UPDATES, not additions — count still 3, now asserting 8)

1. `test_edit_body_is_two_column_grid_of_eight_text_buttons` (renamed from
   `…_six…`): `== 7` → `== 8`; honest docstring (EIGHT; Sharpen… joins as the
   8th button).
2. `test_buttons_default_action_identity`: `window.action_sharpen` appended to
   `expected` (identity list now 8).
3. `test_all_eight_buttons_start_disabled_then_follow_gating` (renamed from
   `…_six…`): `== 7` → `== 8`; the `_op_running` gating probe moved to the
   sharpen button (Denoise still covered by the loop's all-buttons enable leg).
- Stale docstring/name renames (the same honest rename the Denoise task did):
  module docstring SIX/six → EIGHT/eight (:6/:13), `_edit_buttons` docstring
  (:67), "exactly six" section comment (:74), plus the two `def` names at
  :102/:354 (the plan's Context lists those lines among the "stale 'six'
  docstrings/names"). `tests/test_gui_detection_settings.py` "seven" hits
  (:221/:344, fit params) NOT touched.

## Suite numbers + environmental triage

- In-place baseline run at pre-task base 0d7c85d (single run, full-suite
  order): 1592 collected, 1590 passed, 2 failed — `test_ocr_grab_copies_
  recognized_text_to_clipboard` + `test_no_ghost_after_undo_and_scroll`.
- Post-task full suite at 8c87b31 (two runs, byte-identical results): **1614
  collected, 1606 passed, 8 failed** — the known-family set:
  `test_gui_boxes.py::test_no_ghost_after_undo_and_scroll` +
  7 `test_gui_ocr_grab.py` tests (`overlay_drag_paints_only_the_selection_
  border`, `grab_finished_copies_to_clipboard_and_history`,
  `grab_history_click_recopies_older_entry`, `grab_dispatch_skipped_while_op_
  running`, `box_text_copy_handler_copies_and_flashes_status`,
  `box_text_copy_handler_empty_rules`, `canvas_copy_text_requested_wired_to_
  handler`) — the clipboard/COM family + the viewport pixel ghost.
- Triage (the brief's protocol, membership churned 2 → 8 between runs):
  throwaway git worktree at 0d7c85d (after copying the gitignored
  `panelcleaner/comic_text_detector/models/` in — without it the worktree
  can't even collect 3 modules): **8 failed, 1584 passed, 1592 collected** —
  the failing set is byte-IDENTICAL to the post-task run. Superset-of-known at
  baseline ⇒ all 8 pre-existing environmental; **zero regressions from this
  task; nothing weakened or skipped**. Worktree removed + `git worktree prune`
  clean.

## Verification trail

- Task 1 RED (9 × AttributeError) → implementation → GREEN (46 passed in
  tests/test_core/test_image_ops.py, pinned interpreter).
- Task 2 RED (ModuleNotFoundError on `manga_ai_studio.gui.sharpen_dialog` + 10
  failures: 4 handler + 1 D-5 pin + 3 honest-update pins + 2 mirror
  AttributeError) → implementation → GREEN (34 passed across the three Task-2
  files); `test_gui_edit_section.py` re-verified after each docstring amend
  (15 passed).
- Full suite via pinned interpreter at final HEAD: 1614 / 1606 passed / 8
  environmental (above).
- Final diff-scope check `git diff --name-only 0d7c85d..HEAD`: exactly the 8
  plan files; working tree clean except pre-existing untracked `.planning/
  ui-reviews/`, `AGENTS.md`, `start.bat`. No `.planning/` files in either
  commit; both `feat(quick-260927-wl2)` commits on main.

## Deviations

- **Plan's `rows == {0, 1, 2, 3, 4}` expectation corrected to `{0, 1, 2, 3}`**
  (test_gui_edit_section.py): the plan prescribes the `i // 2, i % 2` grid AND
  the 8-button actions list, but 8 buttons at `i//2` fill rows {0, 1, 2, 3}
  exactly (4 full rows × 2 cols) — a 5th row would require a 9th button. The
  plan's layout was implemented verbatim; the honest test asserts the
  arithmetic truth with an explanatory comment.
- **Grain-gate fixture amplitude raised within the plan's own escape clause**:
  the plan's ±2-level suggestion (`rng.integers(208..213)`) has a dead liveness
  leg (0 changed pixels even at threshold 0 — gate-irrelevant, the mask itself
  is sub-visible there). Per the plan's "raise grain amplitude within the
  byte-identical constraint" clause, the fixture uses `integers(205, 216)`
  (±5 levels, seed 12345) — empirically validated against the REAL pipeline:
  byte-identical at defaults (60, 8, 6, Balanced) and 55 px changed at T=0.
  (Probe-methodology note: the first sweep ran a different numpy draw dtype
  than the fixture, briefly suggesting a different range; all fixture choices
  were re-validated against `sharpen_page` itself before pinning.)
- **Honest renames extended to the two `def` names** (`…six…` → `…eight…`) —
  the plan's Context lists :102/:354 among the stale "docstrings/names"; the
  count-discipline precedent (names unchanged) held for the Denoise task only
  because its count word ("six") no longer matched even before that task;
  test count unchanged either way.
- **D-5 pin placed in `tests/test_gui_image_dialogs.py`** — the plan's
  designated fallback: no existing `_undo_op_label` test coverage exists
  (searched tests/; only a comment reference in test_gui_curves_dialog.py:728).
- **Two full-suite runs at Task 2** (initial commit + post-docstring-amend
  confirmation) returned byte-identical results; the recorded numbers are the
  final-HEAD run. No other deviations from the plan: all anchors existed as
  pinned, the positional contract (`sharpen_page(base, *dialog.result_values)`)
  is exactly as specified, and both commits used the mandated messages verbatim.
