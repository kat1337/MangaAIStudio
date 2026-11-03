---
status: complete
task: 261102-ifg
commits:
  - f7755d2 "feat(quick-261102-ifg): core level-pick math — patch_level median sampler + auto_levels_points percentile helper"
  - a75e274 "feat(quick-261102-ifg): Curves dialog white/black point picker (thumbnail pick surface) + Auto levels"
suite_final: "1667 collected = 1644 baseline + 23 (1665 passed, 2 environmental clipboard failures triaged)"
---

# 261102-ifg SUMMARY — Level tool: pick white/black points on the page + Auto

## What was implemented

### Task 1 — core level-pick math (commit f7755d2)

`manga_ai_studio/core/image_ops.py`, two pure numpy helpers inserted after the
curves block (no other core changes; module stays Qt-free):

- **`auto_levels_points(hist, clip=0.005) -> (b, w)`** — percentile Auto on any
  numeric 256-bin array: `total == 0` returns the identity `(0, 255)` (no
  ZeroDivisionError); otherwise `cdf = np.cumsum(hist.astype(np.float64))` and
  each point is the nearest-bin-above form
  `np.searchsorted(cdf, clip * total)` / `np.searchsorted(cdf, (1 - clip) * total)`
  with the guards `black = min(black, 254)`, `white = min(max(white, black + 1), 255)`
  (white ≥ black+1 always). Docstring documents the 0.5% Adobe default (GIMP's
  0.6% noted) and the CDF form. Never mutates `hist`.
- **`patch_level(page_rgb, x, y, radius=2) -> int`** — the eyedropper statistic:
  the edge-clipped odd square
  `page[max(0,y-r):min(H,y+r+1), max(0,x-r):min(W,x+r+1)]` in FULL-RES pixels,
  luminance with the same 0.299/0.587/0.114 float64 weights as the dialog
  histogram, statistic = **median** (the deliberate deviation from canonical
  GIMP/darktable mean — JPEG-halo/dust robustness, documented in the
  docstring), `int(round(median))` clamped to [0, 255]. Validates (H,W,3)
  uint8 (levels_page message) and 0 ≤ x < W / 0 ≤ y < H with ValueError —
  x = column, y = row.

### Task 2 — Curves dialog pick surface + Pick White/Pick Black/Auto (commit a75e274)

`manga_ai_studio/gui/curves_dialog.py` (zero QSS additions; zero changes to
`_refresh`/`_preview`/`_on_apply` bodies):

- **`_PickSurface(QLabel)`** after `CurveWidget` — the `_Minimap` discipline
  mirrored: `set_page` builds the static thumbnail ONCE
  (`min(180/pw, 240/ph, 1.0)` fit, QImage `.copy()` detach, `setFixedSize`),
  stored `_scale` is the single source for markers + the clamped `_page_pos`
  inverse map, press-only `on_pick(px, py)` in full-res page coords,
  `set_marks` stores page-coord tuples + repaints, `paintEvent` draws the
  pixmap + at most two accent `#00d4ff` markers (black = 6px filled square,
  white = 6px outlined square), `PointingHandCursor`, page-less → paints
  nothing + click no-ops. Holds no dialog state, no timer.
- **Dialog ctor** — pick state (`_pick_mode`, `_picked_black_x`,
  `_picked_white_x`, `_picked_black_pos`, `_picked_white_pos`), the pick row
  between the black/white form and the curve widget:
  `[pick_surface][vbox: "Pick White" / "Pick Black" checkable QToolButtons in
  an exclusive QButtonGroup (none checked at birth) + "Auto" QPushButton
  (disabled when `_histograms["RGB"] is None`)]`; wiring
  `pick_group.buttonClicked → _on_pick_mode_clicked` (text→mode map,
  uncheck disarms) and `auto_btn.clicked → _on_auto`.
- **`_on_pick(px, py)`** — no-op without page/mode; `v = patch_level(...)`;
  refuse-to-invert guard (white v ≤ picked black / black v ≥ picked white →
  RETURN, no injection, no refresh — load-bearing because `_refresh`'s
  endpoint clamp never touches interior points); `_force_rgb_master()` (the
  `_on_channel_clicked` body minus its trailing refresh); `_remove_pick_point`
  drops the previous same-kind pick so a re-pick MOVES the point (interior x
  only — endpoints never removed); `_add_point(v, 0|255)` (last-wins, no
  signal); record picked-x + marker pos; `set_marks`; ONE `_refresh()`.
  Endpoint-x collisions (v==0 / v==255) rewrite endpoint values unchanged —
  benign, documented.
- **`_on_auto()`** — no-op without histogram;
  `auto_levels_points(self._histograms["RGB"], 0.005)` reads the precomputed
  D-08 array (never recomputed/mutated; white ≥ black+1 by construction, no
  refusal path); removes both old pick points, injects `(b,0)` and `(w,255)`,
  records both picked-x, ONE `_refresh()`.
- **Docstrings** — module + `CurvesDialog` class each gained the two-sentence
  honest note (pick surface + Auto ride the single `_refresh` driver;
  median-over-mean deviation).
- **`main_window.py` ZERO changes** — proven: `git diff --stat HEAD~2 HEAD`
  lists exactly 4 files (core, dialog, 2 test files); all 06-05 lifecycle
  tests passed green UNMODIFIED.

## RED evidence (test-first per task)

- **Task 1 RED**: `"python.exe" -m pytest tests/test_core/test_image_ops.py -q`
  → `6 failed, 57 passed`, every failure
  `AttributeError: module 'manga_ai_studio.core.image_ops' has no attribute
  'patch_level'` (auto tests: same for `auto_levels_points`) — the right
  reason. The 8-case LUT battery passed immediately against the pre-existing
  `curve_lut`/`levels_lut` (it pins existing behavior — a regression pin, by
  design).
- **Task 2 RED**: `-m pytest tests/test_gui_curves_dialog.py -q` →
  `9 failed, 34 passed`, every failure `AttributeError: 'CurvesDialog' object
  has no attribute 'pick_surface'` / `'pick_black_btn'` / `'pick_white_btn'` /
  `'auto_btn'` — the right reason.

## Per-task pytest results (pinned interpreter)

- Task 1 GREEN: `"C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe"
  -m pytest tests/test_core/test_image_ops.py -q` → **63 passed** =
  49 pre-existing + 14 new (7 functions: 4 auto + 2 patch + the 8-case
  parametrized battery).
- Task 2 GREEN: `-m pytest tests/test_gui_curves_dialog.py -q` →
  **43 passed** = 34 pre-existing + 9 new.
- Full suite: `-m pytest -q` at repo root → **2 failed, 1665 passed in
  473.32s** = **1667 collected**.

## Suite ledger reconciliation

- Live baseline this session (pre-work, at HEAD 2055248):
  `pytest --collect-only -q` → **1644 collected** (matches STATE.md's latest
  row 261005-jg0 = 1644).
- Growth: +14 core items + 9 GUI items = **+23**, all new, nothing skipped or
  weakened. Final: **1667 = 1644 + 23 exactly** ✓.

## Triage (full-suite failures)

- Full run failures: `tests/test_gui_ocr_grab.py::test_grab_history_click_recopies_older_entry`
  and `tests/test_gui_ocr_grab.py::test_box_text_copy_handler_empty_rules` —
  both in the KNOWN clipboard/COM environmental family; the run log shows
  repeated `QtWarningMsg: Unable to obtain clipboard` / `Retrying to obtain
  clipboard` (the OS clipboard was locked by another process during the run).
- File-alone re-run (`pytest tests/test_gui_ocr_grab.py -q`): `2 failed,
  31 passed` with **churned membership** — alone it failed
  `test_grab_history_click_recopies_older_entry` +
  `test_canvas_copy_text_requested_wired_to_handler` (the latter had PASSED in
  the full run; `test_box_text_copy_handler_empty_rules` flipped the other
  way). Membership churn is the documented signature of this family
  (STATE.md: "membership churns with machine state").
- Both full-run failures then run **individually: 2 passed** — environmental
  confirmed, not a regression (this quick task touches image_ops.py +
  curves_dialog.py only; the OCR-grab clipboard tests share no code path with
  them). Fingerprint matches the known family, so no baseline-worktree control
  was needed per the plan's triage law.
- The known denoise order-dependent flake
  (`test_on_denoise_apply_passes_result_values_to_denoise_page`) did NOT fail
  this run.

## Files changed

- `manga_ai_studio/core/image_ops.py` (+82 — the two helpers)
- `tests/test_core/test_image_ops.py` (+192 — 7 test functions / 14 items)
- `manga_ai_studio/gui/curves_dialog.py` (+296/−2 — _PickSurface, ctor state
  + pick row + wiring, _on_pick_mode_clicked/_force_rgb_master/
  _remove_pick_point/_on_pick/_on_auto, docstrings)
- `tests/test_gui_curves_dialog.py` (+291/−1 — 9 tests + 3 helpers + header
  line + auto_levels_points import)

No `.planning/` files, AGENTS.md, start.bat, or ui-reviews staged in either
commit; the broken untracked `pancleaner` symlink untouched; main_window.py
untouched.

## Amendment (same day) — pick interaction replaced after user UX report

The shipped thumbnail pick surface was "almost impossible to use" (user
report) — picking precise paper/ink spots on a ~180px whole-page thumbnail
doesn't work. Replacement (commit 16ed9b3):

- Pick White / Pick Black now open the app's STANDARD color picker — the
  inspector seam verbatim (``QColorDialog.getColor`` with
  ``ShowAlphaChannel | DontUseNativeDialog``): the non-native Qt dialog
  carries the built-in screen eyedropper, which hides the picker and
  samples any pixel on screen — the user picks off the full-size page on
  the canvas behind the modal Curves dialog (the canvas shows the live
  preview).
- The accepted color converts to a luminance scalar (0.299/0.587/0.114,
  the histogram's x-space; pure red → 76) and rides the UNCHANGED
  injection path (refuse-to-invert, RGB-master forcing, re-pick moves the
  point, ONE `_refresh` per pick). Cancel (invalid color) is a no-op.
- The `_PickSurface` thumbnail class and the dead `patch_level` helper
  are removed (a single-pixel screen sample is the canonical
  Photoshop/GIMP dropper behavior; the median patch statistic has no
  caller); a small "B: … W: …" helper readout replaces the markers; Auto
  unchanged; `main_window.py` still untouched.
- Tests: the 9 GUI tests reworked IN PLACE to a `QColorDialog.getColor`
  monkeypatch (option pins per the inspector test pattern, the
  luminance-conversion pin red→76, the cancel no-op, buttons disabled
  without a page); the 2 `patch_level` core tests removed.
- Suite: **1665 collected = 1667 − 2**; full run **1665 passed, 0
  failed** (175.9 s).
