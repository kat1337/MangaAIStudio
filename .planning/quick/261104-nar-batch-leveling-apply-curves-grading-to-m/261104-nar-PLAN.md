---
task: 261104-nar
title: "Batch leveling — Apply to All Pages… in the Curves dialog: scope (all/selected) + skip-color heuristic + grayscale prep (Luminance/R/G/B), worker batch apply, one image-only undo record per page"
mode: quick
validated: false
interpreter: C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe
suite_baseline: 1669  # derived LIVE this session: `pytest --collect-only -q` = 1669. STATE.md:34's row says 1665 (16ed9b3), but HEAD is a70f034 ("updates to leveling flow" — the _LevelPickOverlay/QColorDialog→crosshair rework) plus UNCOMMITTED edits to tests/test_gui_curves_dialog.py; the live count is the planning-time truth. If the sibling amendment commits before execution, re-derive --collect-only and let the newer number win (expected total = that number + 33).
must_haves:
  truths:
    - "Entry is an 'Apply to All Pages…' button INSIDE the Curves dialog (locked D-1): clicking it stores the payload, accept()s with batch_requested=True, and the MainWindow opens an options dialog then runs the batch with progress + Cancel. NO Batch-menu entry. A rejected options dialog applies nothing (canvas already restored to the pre-dialog base)."
    - "Options dialog (module-private in curves_dialog.py, rides _DIALOG_QSS verbatim + added QComboBox/QCheckBox/QRadioButton blocks using ONLY existing palette tokens): scope radio 'All pages (N)' (default) vs 'Selected pages only' (disabled when the file-table selection is empty); 'Skip likely color pages' checkbox default ON; 'Convert to grayscale first' checkbox with mode combo Luminance/R/G/B — default ON iff the current page is color (core heuristic), else the remembered choice (QSettings via MainWindow._settings()). It is a PURE COLLECTOR (result_values dict; reject stores nothing)."
    - "Curves-dialog grayscale coherence (locked D-4): the SAME toggle+mode in the Curves dialog; when on, the working image, the four precomputed histograms, the armed-pick frame, and every preview derive from the ONE-TIME gray-converted base (never per-frame); the detached ORIGINAL base stays the undo/restore source; dropper calls pass the gray mode as a 3rd sampler arg (2-arg when off — existing sampler stubs keep working); Apply stores result_gray=(enabled, mode) ADDITIVELY — result_values keeps its exact 2-tuple shape. preview_callback still appears exactly ONCE in curves_dialog.py (the structural single-driver test must stay green)."
    - "Batch mechanics (locked D-6): batch_level_pages in core/batch_runner.py — numpy-only body, no Qt across threads; per page: optional to_grayscale THEN curves_page (gray→curve order, every page AND preview); skip-color via image_ops.is_likely_color decided per page inside the loop; abort checked at loop top only; per-page failure isolated (D-04); progress_callback.emit((percent, name)) per page (D-10); dispatch mirrors _dispatch_batch_ocr_export (Worker + abort_signal, _op_running/_batch_active, file_table disabled T-02-05, determinate bar, Cancel)."
    - "ONE image-only undo record per batch page (locked D-5): the current page (when in scope) gets the live record through the _apply_geometry_op-family image-only tail (set_image_from_numpy + current_image write-back + push_geometry_state(pre, None, None) + rebaseline_original + geometry_altered NOT set); non-current pages get their pre-batch image retained in a pending-seed dict and ONE image-only record is pushed on FIRST VISIT (on_page_selected, after the display step — the D-11 lazy-seeding precedent), because history is a single HistoryManager reset on every page switch; the dict is cleared at session swap. Any page can then be re-graded individually and Ctrl+Z restores the pre-batch image."
    - "Core purity (locked house law): to_grayscale(page, mode) and is_likely_color(page, threshold) are pure numpy in core/image_ops.py — (H,W,3) uint8 in/out, 8-bit gray stored in the (H,W,3) RGB shape, NEVER 1-bit; inputs never mutated; ValueError on invalid shape/dtype/mode. patch_level gains an additive channel='luminance' param (R/G/B read that plane's median)."
    - "Suite ledger honesty: full suite expected 1702 collected = 1669 live baseline + 33 new; at most the known environmental families (clipboard/COM + viewport ghost) fail, triaged by file-alone isolation runs and byte-identical at a baseline worktree — never weakened."
  artifacts:
    - ".planning/quick/261104-nar-batch-leveling-apply-curves-grading-to-m/261104-nar-PLAN.md"
    - ".planning/quick/261104-nar-batch-leveling-apply-curves-grading-to-m/261104-nar-SUMMARY.md (executor-created)"
    - "manga_ai_studio/core/image_ops.py (to_grayscale + is_likely_color + patch_level channel)"
    - "manga_ai_studio/core/batch_runner.py (batch_level_pages)"
    - "manga_ai_studio/gui/curves_dialog.py (gray toggle + result_gray + Apply-to-All button + _BatchLevelOptionsDialog)"
    - "manga_ai_studio/gui/main_window.py (batch dispatch/progress/finished/cleanup + undo seed + sampler channel)"
    - "manga_ai_studio/gui/file_table.py (ExtendedSelection + selected_paths)"
    - "tests/test_core/test_image_ops.py (+12 items), tests/test_gui_curves_dialog.py (+11 items), tests/test_gui_batch.py (+10 items)"
  key_links:
    - "manga_ai_studio/core/image_ops.py:574-599 (curves_page — the batch apply math, reused verbatim), :607-636 (auto_levels_points), :639-686 (patch_level — channel param lands here)"
    - "manga_ai_studio/core/image_ops.py:602-605 (section break — the new to_grayscale/is_likely_color section slots in after the level-picks section)"
    - "manga_ai_studio/core/batch_runner.py:87-104 (_read_image_bgr — the headless non-ASCII-safe disk-read precedent), :215-226 (loop-top abort + D-10 progress — the discipline batch_level_pages mirrors), :401-404 (D-04 per-page failure isolation)"
    - "manga_ai_studio/gui/worker_thread.py:113-140 (Worker ctor: progress_callback/abort_flag auto-injection as the last two kwargs — the batch_level_pages signature must match)"
    - "manga_ai_studio/gui/curves_dialog.py:545-565 (ctor params — additive only), :583-600 (inline histogram block → refactored _compute_histograms(src), computed ONCE at open D-08 and ONCE per gray toggle), :670-708 (pick row — the gray row goes beside it), :738-748 (button row — Apply-to-All button before Cancel), :950-974 (_arm_pick — work-image gate), :1000 (the sampler call site — 3-arg channel form), :1168-1194 (_preview — the ONLY preview_callback call site; reads _work_image), :1196-1202 (_on_apply — +result_gray; batch path stores + accept)"
    - "manga_ai_studio/gui/main_window.py:1922-2031 (_apply_geometry_op — the image-only tail family the current-page batch apply reuses), :2070-2145 (_on_curves — sampler closure + the batch_requested branch), :2091-2104 (_sample_original_level — channel param), :2865-2866 + 2896-2914 (on_page_selected Step 2 reset_history + Step 3 lazy materialize — the undo seed inserts AFTER the display step), :3088-3089 (_settings() QSettings seam), :8608-8700 (_dispatch_batch_ocr_export — the dispatch template), :8720-8747 (finished copy family), :9143-9277 (batch progress/cancel/cleanup surface)"
    - "manga_ai_studio/gui/file_table.py:69 (SingleSelection → ExtendedSelection), :129-142 (current_path/select_path — selected_paths joins them)"
    - "tests/test_gui_curves_dialog.py:96-102 (_make_dialog), :646-723 (exec-monkeypatch lifecycle patterns), :883-896 (_no_overlay_windows autouse — the onscreen flash rule), :899-938 (_halves_page/_make_pick_dialog/_deliver_pick — reused for gray-pick tests)"
    - "tests/test_gui_batch.py:59-113 (_make_window/_open_page/_load_two_pages — the multi-page MainWindow fixtures)"
    - "tests/test_core/test_image_ops.py:467-510 (core test style)"
    - "tests/test_gui_detection_settings.py:493-495 (QSettings IniFormat monkeypatch precedent for the remembered-choice test)"
    - ".planning/quick/261104-nar-batch-leveling-apply-curves-grading-to-m/261104-nar-CONTEXT.md:18-53 (locked decisions 1-6), :55-75 (hard constraints)"
---

# Quick Task 261104-nar: Batch leveling — Apply to All Pages… (scope + skip-color + grayscale prep)

## Objective

Ship the canonical scanlation leveling workflow (261104-nar-CONTEXT.md): grade ONE
representative page in the Curves dialog, push that curve to many pages in batch,
then fix outliers per page afterwards. Concretely:

1. **Task 1 (core):** pure numpy `to_grayscale(page, mode)` (Luminance
   0.299/0.587/0.114 or single channel R/G/B — the stain-buster; 8-bit gray in
   the (H,W,3) RGB shape, NEVER 1-bit), `is_likely_color(page, threshold)`
   (mean channel-spread heuristic), and an additive `channel` param on
   `patch_level` so gray-mode droppers sample the plane the user is grading.
2. **Task 2 (dialog):** the SAME grayscale toggle+mode inside the Curves
   dialog — one-time working-image conversion, histogram/preview/dropper
   coherence, `result_gray` carrier; `result_values` shape untouched.
3. **Task 3 (batch):** the "Apply to All Pages…" button inside the Curves
   dialog → options dialog (scope all/selected + skip-color + gray prep,
   dark QSS, remembered choices) → Worker-based batch apply with progress +
   Cancel + per-page failure isolation, and ONE image-only undo record per
   batch page (live for the current page, seeded on first visit for the
   rest — history is reset per page switch, so a record pushed for a
   non-current page cannot survive any other way).

## Context (verified anchors — all read at working-tree HEAD this session)

- **Live suite baseline:** `--collect-only -q` = **1669 collected** (2.71 s).
  STATE.md:34's latest row says 1665 (16ed9b3); HEAD is a70f034 plus
  UNCOMMITTED `tests/test_gui_curves_dialog.py` edits — the 1669 live count is
  the planning-time truth. Known environmental families (clipboard/COM in
  test_gui_ocr_grab.py + the viewport ghost) churn with machine state; triage =
  file-alone isolation runs + a baseline worktree control (the gitignored
  vendored `models/` must be copied into any worktree or 3 modules cannot
  collect). Pinned interpreter for ALL pytest (AGENTS.md).
- **Curves dialog (`gui/curves_dialog.py`, HEAD carries the a70f034 overlay
  rework):** ctor :545-565 (`page_image`/`preview_callback`/
  `original_level_callback`); inline per-channel histogram block :583-600
  (computed ONCE at open from a detached copy — D-08); pick row :670-708;
  `_LevelPickOverlay` :398-489 (fullscreen crosshair, plain `show()`, NEVER
  `exec()`); `_arm_pick` :950-974 (canvas→ORIGINAL while armed);
  `_on_overlay_picked` → sampler call :1000
  (`self._original_level_callback(global_pos.x(), global_pos.y())`);
  `_preview` :1168-1194 — the ONLY `preview_callback` call site (single-driver
  law, structural test); `_on_apply` :1196-1202 (`result_values` 2-tuple).
  `_DIALOG_QSS` :84-125 (the canonical dark chrome).
- **MainWindow (`gui/main_window.py`):** `_apply_geometry_op` :1922-2031 —
  flush seam → pre-capture (.copy()) → transform_fn → write-back
  (`set_image_from_numpy` + `image_files[idx].current_image = new_image.copy()`
  CR-01) → `push_geometry_state` → `rebaseline_original` → flash; curves is
  the `geometry=False` image-only case. `_on_curves` :2070-2145 — base
  .copy() before open, capture-suppressed restores on Cancel AND Apply
  (b376f8a ordering), sampler closure :2091-2104 (`patch_level(base, x, y)`).
  `on_page_selected` :2781-2914 — Step 2 `reset_history()` :2865-2866 (the
  per-page undo reset — THE structural fact driving the seed design), Step 3
  lazy materialize :2896-2901. `_settings()` :3088-3089. Batch template
  `_dispatch_batch_ocr_export` :8608-8700 (flush seam → Worker(partial,
  abort_signal) → flags/file_table.setEnabled(False)/progress bar →
  QThreadPool) + finished/error/cleanup :8720-8771.
- **Undo model:** ONE `HistoryManager(limit=20)` on MainWindow
  (main_window.py:346), replaced fresh on every page switch
  (`reset_history` :4901-4914) — undo records NEVER cross page boundaries.
  Image-only records are `push_geometry_state(pre_image, mask_qimage=None,
  boxes=None)`; `_record_geometry_op_name("curves")` names the flash.
- **FileTable (`gui/file_table.py`):** `SingleSelection` :69 (must become
  ExtendedSelection for the selected-scope); `current_path` :129-134 /
  `select_path` :136-142 (rows carry the Path in UserRole — `selected_paths`
  maps `selectionIndexes()` the same way). No test pins FileTable's selection
  mode (only test_gui_stamps_panel.py:224 pins an unrelated QListWidget).
- **Worker/batch precedent:** `gui/worker_thread.py` Worker :86-174
  (auto-injects `progress_callback` + `abort_flag` as the last two kwargs;
  never `@Slot()` on handlers). `core/batch_runner.py` `_run_batch_task`
  :125-406 — loop-top abort only :219-220, D-10 progress :224-226, D-04
  per-page try/except :401-404; module stays Qt-free at import (lazy imports).
- **Core (`core/image_ops.py`):** `curves_page` :574-599 (A1 master→channel
  composition — reused verbatim by the batch); `auto_levels_points`
  :607-636; `patch_level` :639-686 (median-over-patch, edge-clipped).
- **Test patterns:** `tests/test_gui_curves_dialog.py` — `_make_dialog`
  :96-102, exec-monkeypatch lifecycle :646-723 (`test_curves_apply_pushes_one_entry`
  pins `len(history._image_undo) == 1` + mask/boxes stores 0), the
  `_no_overlay_windows` autouse fixture :883-896 (monkeypatches
  `_LevelPickOverlay.show` to no-op — the suite runs ONSCREEN, never map
  fullscreen/topmost windows for real), `_make_pick_dialog`/`_deliver_pick`
  :907-938. `tests/test_gui_batch.py` — `_make_window`/`_open_page`/
  `_load_two_pages` :59-113. QSettings-ini monkeypatch precedent:
  tests/test_gui_detection_settings.py:493-495.
- **Uncommitted sibling state:** `git status` shows `M
  tests/test_gui_curves_dialog.py` (261102-ifg follow-up) — those hunks
  belong to the sibling amendment; this task's executor stages ONLY its own
  edits (code-only commits, no `.planning/`).

## Design decisions (locked per CONTEXT; implementation shape decided here)

**Undo-per-batch-page under reset-on-switch history (the load-bearing
design):** `reset_history()` fires on every page switch, so N records pushed
in a loop would leave only the last page undoable — violating locked D-5.
Honest compliant shape: the worker computes graded pages; the finished
handler writes each page's model state (`image_files[idx].current_image =
graded.copy()`, the CR-01 write-back) and:

- current page (if in scope): the `_apply_geometry_op` image-only tail —
  `canvas.set_image_from_numpy(graded)`, `current_image` write-back,
  `_record_geometry_op_name("curves")`,
  `history.push_geometry_state(pre, mask_qimage=None, boxes=None)`,
  `canvas.rebaseline_original()`; `geometry_altered` NOT set (D-15);
- non-current pages: `self._pending_level_undo[idx] = pre.copy()` (detached
  pre-batch image); on FIRST visit, `on_page_selected` (after the Step-3
  display load) pops the seed and pushes the same ONE image-only record, so
  Ctrl+Z restores the pre-batch image and the page can be re-graded
  individually. The seed dict is cleared at session swap (the `_set_pages`/
  session-build seams) — stale seeds must never outlive a session. Second
  visit adds nothing (consistent with the app's universal per-page undo
  semantics — same as single-page Curves after switching away). Precedent:
  the D-11 lazy per-page state seeding at first navigation.

**Pixel sources at dispatch (lazy projects must not lose embedded edits):**
the flush seam (`_snapshot_current_page`) runs first; then each scope page's
pixels materialize ON the GUI thread — `imf.current_image` when present,
else `_materialize_page_state(imf, idx, want_pixels=True)` for lazy project
pages (grading `page.path` directly would grade the PRISTINE original and
silently discard the .mas edits), else a headless disk read for never-visited
folder pages (the `batch_runner._read_image_bgr` + `cvtColor` precedent).
Only after materialization are `(idx, name, pixels.copy())` tuples handed to
the worker (Pitfall 2 detach at the thread boundary).

**Options dialog:** module-private `_BatchLevelOptionsDialog(QDialog)` in
curves_dialog.py (rides `_DIALOG_QSS` literally — zero QSS duplication;
Curves is the canonical chrome). Ctor takes `(parent, total_pages,
selected_count, current_page_is_color, remembered)` where `remembered` is
read by the MainWindow from `_settings()` (keys `curvesBatchSkipColor`,
`curvesBatchGrayEnabled`, `curvesBatchGrayMode` — scope is transient, never
persisted). Gray default: ON when `current_page_is_color` (computed with
core `is_likely_color` on the current page before the dialog opens),
remembered choice otherwise. Pure collector (the LoadTranslationsDialog
precedent): OK stores `result_values = {"scope": "all"|"selected",
"skip_color": bool, "gray_enabled": bool, "gray_mode": "luminance"|"R"|"G"|"B"}`
and accepts; Cancel/reject stores nothing. No timers, no exec() in tests.

**Curves-dialog entry:** `apply_all_btn = QPushButton("Apply to All Pages…")`
in the button row :738-748 (before Cancel; not default — Apply keeps
`setDefault`). `_request_batch()` stores `result_values` + `result_gray`,
sets `self.batch_requested = True`, `accept()`s. `_on_curves` after accept:
if `dialog.batch_requested` → restore base capture-suppressed (both existing
paths already do this — the batch re-grades the current page from its
materialized pre-state) → open options dialog → rejected: return (nothing
applied); accepted: persist remembered keys, resolve scope, dispatch.
Normal Apply path untouched (its lifecycle tests must stay green
unmodified).

**Gray toggle (Task 2):** row with `QCheckBox("Convert to grayscale first")`
+ `QComboBox` (Luminance/R/G/B) beside the pick row; `self._work_image` is
the single preview source (equals `_page_image` when off). Toggling/mode
change = ONE `to_grayscale(_page_image.copy(), mode)` conversion + ONE
`_compute_histograms(gray)` recompute (the ctor's inline block :583-600
refactored into a method, unchanged at open) + ONE `_refresh()` (the
single-driver law — no second preview_callback site). `_preview` :1183-1193
reads `_work_image` for BOTH branches (armed frame = gray base when on, so
picks aim at what they sample). Droppers: gray ON →
`original_level_callback(gx, gy, mode)`; OFF → the 2-arg form (existing
sampler stubs keep working); the closure forwards to
`patch_level(base, x, y, channel=mode)`. `result_gray = (enabled, mode)`
set in `_on_apply` beside `result_values` (shape untouched). Batch payload
carries `result_gray` so what the user graded is exactly what the batch
applies (locked D-4 tail).

**Worker loop (`batch_level_pages(pages, master_points, channel_points,
convert_gray, gray_mode, skip_color, color_threshold=12.0,
progress_callback=None, abort_flag=None) -> dict`)** in batch_runner.py
(last two kwargs = the Worker auto-injection contract): per page — loop-top
abort check, D-10 progress, try/except isolation; `is_likely_color(page,
color_threshold)` → skip (record name in `skipped`); `to_grayscale` when
`convert_gray`; `curves_page(out, master_points, channel_points)`. Returns
`{"results": [(idx, ndarray)], "skipped": [names], "failed":
[(name, err)], "total": n}`. Threshold default 12.0 (gray scans with ±5
noise stay under; saturated covers sit well above) as a module constant
`COLOR_SPREAD_THRESHOLD` — tunable, tested at the boundary.

**QSS extension:** `_DIALOG_QSS` gains `QComboBox`, `QCheckBox`,
`QRadioButton` blocks built ONLY from existing tokens
(#2d2d33/#3a3a42/#e8e8ea/#00d4ff) — zero new hex values; existing substring
pins unaffected (added rules only); one new theme-contract assertion rides
the options-dialog defaults test.

<threat_model>
ASVS Level 1, block threshold high. Code-internal desktop GUI + core numpy
change; no network, no external input beyond already-loaded page pixels, no
persistence format change (undo seeds are in-memory MainWindow state, never
serialized). Worker bodies touch only numpy/detached arrays (no Qt across
threads). The disk-read fallback reuses the non-ASCII-safe np.fromfile path.
Batch writes go through the existing current_image model slot and the
existing save path — no new file outputs. Threat model N/A beyond existing
boundaries.
</threat_model>

## Test ledger (precise)

- **Task 1 — 10 new test functions in `tests/test_core/test_image_ops.py`
  = 12 collected items** (one parametrized ×3): luminance exact weights;
  single-channel modes (param R/G/B); output shape/dtype + all-planes-equal
  + input-never-mutated; invalid shape/dtype/mode ValueError ×1; gray pages
  (flat + ±5 noise) → not color; saturated color page → color; threshold
  param boundary (mean spread at/below → False, above → True); invalid page
  ValueError; `patch_level` channel param reads the plane median; invalid
  channel raises.
- **Task 2 — 7 new test functions in `tests/test_gui_curves_dialog.py`
  = 7 items:** toggle converts working image + recomputes all four
  histograms once (base untouched); exactly one preview_callback fire per
  toggle (single-driver law); mode combo re-converts once each; dropper
  passes the mode as 3rd arg when on / 2-arg when off; armed preview sends
  the GRAY base when on; Apply stores `result_gray` AND keeps
  `result_values`' 2-tuple shape; defaults (off, disabled without a page,
  bare `CurvesDialog()` stays constructible).
- **Task 3 — 14 new test functions = 14 items:** 4 in
  `tests/test_gui_curves_dialog.py` (options defaults/scope-gating/QSS
  theme contract; pure collector OK vs Cancel; remembered choices via the
  QSettings-ini monkeypatch; Apply-to-All closes with batch_requested and
  NO single-page apply/flash when the options dialog is rejected) and 10 in
  `tests/test_gui_batch.py` (FileTable ExtendedSelection + selected_paths
  order; gray→curve order with skip; skip-off applies to color pages;
  loop-top abort + (percent, name) progress; per-page failure isolation;
  dispatch surface — flags/enablement/progress/Cancel/flash/dirty; current
  page gets the live image-only record incl. rebaseline + no
  geometry_altered; first-visit seed → one Ctrl+Z restores pre-batch bytes
  and the seed is consumed; selected scope targets only the selection;
  pending seeds cleared at session swap).
- **Total: 33 new items. Expected full suite: 1702 collected = 1669 + 33.**
- **Honest updates, not additions:** curves_dialog.py module + class
  docstrings gain the gray-prep/batch sentences (no stale claims);
  main_window `_on_curves` docstring gains the batch branch. The 10
  pre-existing 261102-ifg pick tests, the Curves lifecycle tests
  (:646-723), and every default-path Curves assertion stay passing
  UNMODIFIED (gray is OFF by default; `result_values` shape unchanged; the
  2-arg sampler contract holds when gray is off).

## Ordering constraints

- STRICT order: Task 1 (core) → Task 2 (dialog consumes `to_grayscale` +
  `patch_level(channel)`) → Task 3 (batch consumes Task 1 ops + Task 2's
  `result_gray`/`batch_requested` + the QSS template).
- Test-first within each task: write tests, run RED, implement, run GREEN.
  One code-only commit per task (`feat(quick-261104-nar): …`, tests in the
  same commit); commits on main, worktrees OFF; NO `.planning/` files and
  NONE of the uncommitted sibling `tests/test_gui_curves_dialog.py` hunks in
  any commit (stage only this task's edits).
- The full suite runs once at Task 3 close (ledger row: 1702 = 1669 + 33,
  environmental failures triaged by isolation, nothing weakened).

---

## Task 1 — Core ops: to_grayscale + is_likely_color + patch_level(channel)

**Files**
- `C:/Src/Manga AI Studio/manga_ai_studio/core/image_ops.py` (modify)
- `C:/Src/Manga AI Studio/tests/test_core/test_image_ops.py` (modify — 10 new functions / 12 items)

**Action**
1. New section after the level-picks section (after :686, before the Denoise
   section header :689): `to_grayscale(page_rgb, mode="luminance")` —
   validates (H,W,3) uint8 (the `levels_page` ValueError message) and
   `mode in ("luminance", "R", "G", "B")` (ValueError otherwise);
   luminance = the dialog's exact float64 weights
   `0.299*R + 0.587*G + 0.114*B` (same as the histogram block
   curves_dialog.py:588-592 — pick values and gray pixels must live in one
   value-space), single-channel modes take that plane; result =
   `np.round(...).clip(0,255).astype(np.uint8)` broadcast to all three
   planes of a FRESH (H,W,3) array (8-bit gray in the RGB shape — NEVER
   1-bit, locked D-3); input never mutated (pure function).
2. `is_likely_color(page_rgb, threshold=12.0)` in the same section +
   module constant `COLOR_SPREAD_THRESHOLD = 12.0`: validates the page;
   `spread = page.max(axis=2).astype(np.float64) -
   page.min(axis=2).astype(np.float64)`; returns `float(spread.mean()) >
   threshold` (STRICTLY above — a page exactly at the threshold is not
   color). Pure, vectorized, no subsampling (a 35MP page is milliseconds).
3. `patch_level` :639-686: additive keyword `channel: str = "luminance"` —
   `"R"/"G"/"B"` take the median of that PLANE instead of the weighted
   luminance (same edge-clipped patch, same `int(round(...))` clamp);
   invalid channel raises ValueError (fail loudly — programming error).
   Default path byte-identical (existing 261102-ifg core tests unchanged).

**Verify** (pinned interpreter, RED → GREEN)
```
"C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe" -m pytest tests/test_core/test_image_ops.py -q
```
**Done:** 12 new items GREEN; all pre-existing items in the file green;
`to_grayscale`/`is_likely_color` importable with zero new module deps
(numpy only); commit
`feat(quick-261104-nar): core leveling batch ops — to_grayscale (luminance/R/G/B), is_likely_color channel-spread heuristic, patch_level channel samples (+12 tests)`.

---

## Task 2 — Curves dialog grayscale toggle (working-image + histogram + preview + dropper coherence)

**Files**
- `C:/Src/Manga AI Studio/manga_ai_studio/gui/curves_dialog.py` (modify)
- `C:/Src/Manga AI Studio/tests/test_gui_curves_dialog.py` (modify — 7 new; ONLY this task's hunks staged)

**Action**
1. Refactor the ctor histogram block :583-600 into
   `_compute_histograms(src) -> dict[str, np.ndarray | None]` (verbatim
   math; called once at open — D-08 unchanged). Add state:
   `self._gray_enabled = False`, `self._gray_mode = "luminance"`,
   `self._work_image = page_image` (None-safe).
2. Gray row beside the pick row (:670-708 style): `self.gray_check =
   QCheckBox("Convert to grayscale first")` + `self.gray_mode_combo`
   (items "Luminance", "R", "G", "B"; maps to "luminance"/"R"/"G"/"B");
   combo enabled iff the checkbox is checked AND a page exists; checkbox
   disabled without a page. Rides existing QSS (QCheckBox rule lands with
   Task 3's QSS extension — until then the native indicator is acceptable;
   Task 3 adds the tokens-only rule).
3. `_on_gray_toggled` / `_on_gray_mode_changed`: set state →
   `_work_image = image_ops.to_grayscale(self._page_image.copy(),
   self._gray_mode)` when on (else `_page_image`) →
   `self._histograms = self._compute_histograms(self._work_image.copy())`
   (all four hists become the gray plane's — R=G=B after conversion) →
   `self.curve_widget._histogram =
   self._histograms[self._current_channel]` → ONE `self._refresh()`. No
   conversion anywhere else — `_preview` is per-frame math only.
4. `_preview` :1183-1193: both branches read `self._work_image` (armed
   frame = `self._work_image.copy()`). `_arm_pick` gate :961 stays
   `_page_image is None` (work exists iff base exists).
5. Dropper channel: in `_on_overlay_picked` :1000 — gray ON →
   `self._original_level_callback(gx, gy, self._gray_mode)`; OFF → the
   existing 2-arg call (existing sampler stubs unaffected).
6. `_on_apply` :1196-1202: additionally
   `self.result_gray = (self._gray_enabled, self._gray_mode)`;
   `result_values` untouched. Initialize `self.result_gray = (False,
   "luminance")` + `self.batch_requested = False` in the ctor (Task 3
   consumes them; setting the attribute now keeps Task 2 self-contained).
7. Tests (RED first; reuse `_make_dialog`/`_make_pick_dialog`/
   `_deliver_pick`; gray page fixtures via r==g==b gradients where
   luminance == value): the 7 ledger tests — one-time conversion +
   histogram recompute (compare against `_compute_histograms` output +
   `to_grayscale`), single-preview-fire counts via a wrapping callback,
   per-mode re-conversion, 3-arg vs 2-arg sampler calls (record args in the
   stub), armed-frame gray coherence, `result_gray` + `result_values`
   2-tuple shape, defaults + bare-dialog inertness. Assert state, never
   visibility; no exec(); the `_no_overlay_windows` autouse fixture
   already covers the overlay.

**Verify** (pinned interpreter, RED → GREEN)
```
"C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe" -m pytest tests/test_gui_curves_dialog.py -q
```
**Done:** 7 new tests GREEN; every pre-existing test in the file green
UNMODIFIED (default path byte-identical: gray off, `_work_image is
_page_image`); `preview_callback` still exactly one call site in
curves_dialog.py (structural test green); commit
`feat(quick-261104-nar): Curves dialog grayscale prep toggle — one-time working-image conversion, histogram/preview/dropper coherence, result_gray carrier (+7 tests)`.

---

## Task 3 — Apply to All Pages…: options dialog + worker batch + one undo record per page

**Files**
- `C:/Src/Manga AI Studio/manga_ai_studio/gui/curves_dialog.py` (modify — options dialog + entry button + QSS)
- `C:/Src/Manga AI Studio/manga_ai_studio/gui/main_window.py` (modify — dispatch/handlers + seed seam + sampler channel)
- `C:/Src/Manga AI Studio/manga_ai_studio/gui/file_table.py` (modify — ExtendedSelection + selected_paths)
- `C:/Src/Manga AI Studio/manga_ai_studio/core/batch_runner.py` (modify — batch_level_pages)
- `C:/Src/Manga AI Studio/tests/test_gui_curves_dialog.py` (modify — 4 new)
- `C:/Src/Manga AI Studio/tests/test_gui_batch.py` (modify — 10 new)

**Action**
1. **Core loop:** `batch_level_pages` in batch_runner.py per Design
   decisions (signature with the last two kwargs = Worker auto-injection;
   numpy-only body; loop-top abort; D-10 `(percent, name)` progress; D-04
   isolation returning `{"results", "skipped", "failed", "total"}`;
   skip-color via `image_ops.is_likely_color` with
   `COLOR_SPREAD_THRESHOLD`; gray→curve order). Inputs never mutated;
   results are fresh arrays.
2. **FileTable:** :69 → `ExtendedSelection`; add `selected_paths() ->
   list[Path]` mapping `self.selectedIndexes()` through UserRole in MODEL
   order (rows are natsorted at populate). `select_path` keeps
   ClearAndSelect semantics (setCurrentIndex default) — session loads still
   land on exactly one row. Ctrl+click accumulates; `clicked` still emits
   per row so navigation follows the click (acceptable v1 UX: navigate +
   accumulate).
3. **Options dialog + QSS:** `_BatchLevelOptionsDialog` in curves_dialog.py
   per Design decisions (scope radios with counts, Selected disabled at
   `selected_count == 0`, skip-color default ON, gray default
   color-page-dependent else remembered, mode combo, pure-collector
   `result_values` dict, OK/Cancel). Extend `_DIALOG_QSS` with tokens-only
   QComboBox/QCheckBox/QRadioButton blocks (zero new hex). Set
   `objectName("curves_batch_options")`; setModal(True); no exec() in
   tests (monkeypatch).
4. **Entry button:** `apply_all_btn` in the button row :738-748 +
   `_request_batch()` (store result_values + result_gray, set
   `batch_requested = True`, `accept()`).
5. **MainWindow sampler channel:** `_sample_original_level(gx, gy,
   channel="luminance")` :2091-2104 →
   `image_ops.patch_level(base, x, y, channel=channel)`.
6. **`_on_curves` batch branch** :2114-2145: on Accepted AND
   `dialog.batch_requested` — restore base capture-suppressed (existing
   pattern) → compute `current_page_is_color =
   image_ops.is_likely_color(base)` → read remembered keys via
   `_settings()` → options dialog (rejected: return — nothing applied) →
   persist remembered keys → resolve scope pages (All: every
   `image_files` index; Selected: `file_table.selected_paths()` matched to
   indices) → `_dispatch_batch_level(scope_indices, master, channels,
   gray_enabled, gray_mode, skip_color)`. Normal Apply path untouched.
7. **Dispatch** `_dispatch_batch_level` (mirrors :8608-8700): gates
   (`_op_running`/`_batch_active`/non-empty scope) → `_snapshot_current_page()`
   flush → materialize scope pixels (current_image, else
   `_materialize_page_state(want_pixels=True)`, else headless disk read
   via the `_read_image_bgr`+cvtColor precedent — set `current_image` so
   the pre-state is authoritative) → payload tuples `(idx, name,
   pixels.copy())` → `Worker(partial(batch_level_pages, payload, master,
   channels, convert_gray, gray_mode, skip_color),
   abort_signal=self.batch_abort_requested)` → progress/result/error/
   aborted/finished wiring → `_op_running = _batch_active = True`,
   `_batch_level_total = len(payload)`, `_batch_cancelled = False`,
   `file_table.setEnabled(False)`, determinate bar, status
   "Leveling pages… 0/N" → QThreadPool start. Cleanup handler
   (idempotent, mirrors :8750-8771): flags down, file_table re-enabled,
   bar hidden.
8. **Finished handler** `_on_batch_level_finished(result)`: for each
   `(idx, out)` — `pre = self.image_files[idx].current_image` (assert
   not None; `.copy()` detach) → `self.image_files[idx].current_image =
   out.copy()` → current page:
   `canvas.set_image_from_numpy(out)` + `_record_geometry_op_name("curves")`
   + `history.push_geometry_state(pre, mask_qimage=None, boxes=None)` +
   `canvas.rebaseline_original()`; else
   `self._pending_level_undo[idx] = pre`. `_set_session_dirty()`;
   `_refresh_action_states()`; flash the OCR-export copy family:
   "Applied Curves to {ok} page(s)." + " {len(skipped)} color page(s)
   skipped." when skipped + " {len(failed)} page(s) failed — see the log."
   when failed. `geometry_altered` NEVER set (D-15).
9. **Seed seam:** in `on_page_selected`, after the Step-3 image load (post
   :2914 display): `pre = self._pending_level_undo.pop(idx, None)` → if
   present: `_record_geometry_op_name("curves")` +
   `history.push_geometry_state(pre, mask_qimage=None, boxes=None)` +
   `_update_undo_redo_actions()`. Clear `_pending_level_undo` at the
   session-swap seams (wherever `image_files` is rebuilt: `_set_pages` +
   the project/folder session-build paths :2640/:2698/:4324/:4374).
10. **Tests** (RED first): the 14 ledger tests. Exec-monkeypatch patterns
    for both dialogs; options-exec monkeypatched to Accepted with a
    crafted `result_values`; dispatch tests monkeypatch
    `batch_runner.batch_level_pages` with a deterministic stub (real
    Worker path via qtbot.waitUntil on the cleanup state) OR call
    `_on_batch_level_finished` directly for the apply/undo assertions;
    headless loop tests call `batch_level_pages` directly on synthetic
    arrays; FileTable selection via the model's selection API; the
    remembered-choices test monkeypatches `_settings` to a tmp ini
    (test_gui_detection_settings.py:493-495 precedent). Assert state, not
    visibility; no fullscreen windows mapped (the options dialog is a
    normal modal QDialog — never shown in tests); timers: none added
    (the finished law needs no new cleanup).

**Verify** (pinned interpreter, RED → GREEN, then the FULL suite)
```
"C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe" -m pytest tests/test_gui_batch.py tests/test_gui_curves_dialog.py tests/test_core/test_image_ops.py tests/test_gui_file_table.py -q
"C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe" -m pytest -q
```
**Done:** 14 new tests GREEN; full suite collects **1702 = 1669 + 33**
with at most the known environmental families (clipboard/COM + viewport
ghost — byte-identical at a baseline worktree, triaged by isolation runs,
nothing weakened); `preview_callback` still one call site; worker body
Qt-free (a source-scan pin asserts batch_level_pages imports no Qt);
commit
`feat(quick-261104-nar): Apply to All Pages — scope/skip-color/grayscale options dialog + worker batch apply with one image-only undo record per page (+14 tests)`.

## Risks

- **Onscreen-suite flash rule:** the suite runs onscreen — the
  `_LevelPickOverlay` tests never map the fullscreen overlay
  (`_no_overlay_windows` autouse, monkeypatched `show()`); the new tests
  add NO windows beyond never-shown modal QDialogs (assert state, never
  visibility; no native modal loops — every exec() is monkeypatched).
- **Single-preview-driver law:** `preview_callback` appears EXACTLY ONCE
  in curves_dialog.py; the gray toggle must funnel through `_refresh()`
  (Task 2 test counts fires). The structural test stays green.
- **Worker-body purity:** `batch_level_pages` touches numpy/Python only;
  no Qt objects, no canvas reads across threads; `.copy()` detach at the
  dispatch boundary (Pitfall 2); abort only at loop top (D-09).
- **Undo honesty under reset-on-switch history:** records for non-current
  pages CANNOT be pushed eagerly (reset_history wipes them); the
  first-visit seed is the honest delivery of locked D-5. A page visited a
  second time has no record (universal app semantics). If the executor
  finds the seed ordering fights the Step-3 lazy materialize, push the
  seed AFTER the canvas load only — never before `reset_history`.
- **Lazy-project memory:** batch leveling materializes every scope page's
  pixels (pre + graded + seed ≈ 3 arrays/page) — the 260907-nfq lazy-open
  tradeoff deliberately re-paid for batch grading; huge 35MP×N projects
  should use the Selected scope in chunks (documented; page-at-a-time
  worker chaining is a recorded future alternative, not v1).
- **Materialization correctness:** grading a lazy page from `page.path`
  would silently drop its .mas edits — the dispatch MUST materialize via
  `_materialize_page_state` before the worker runs (pinned by the
  model-writes test using `current_image` as the pre-state).
- **FileTable selection-mode change:** no test pins FileTable's mode today
  (verified); `select_path` keeps ClearAndSelect so session loads still
  select exactly one row. Watch for stray QSS/selection interactions in
  the full suite; the multi-select test pins the new contract.
- **Sibling amendment in-flight:** HEAD (a70f034) + uncommitted
  `tests/test_gui_curves_dialog.py` edits belong to 261102-ifg's flow;
  the executor stages ONLY its own hunks (no `.planning/`, no sibling
  hunks) and re-derives the baseline if a newer sibling commit lands
  (expected total = newer baseline + 33).
- **Threshold calibration:** `COLOR_SPREAD_THRESHOLD = 12.0` is untested
  against real scans until UAT; it is a named constant with boundary tests
  and can be tuned without touching call sites. Log the skipped-page names
  in the completion copy so a mis-set threshold is visible immediately.

## PLANNING COMPLETE
Plan: C:\Src\Manga AI Studio\.planning\quick\261104-nar-batch-leveling-apply-curves-grading-to-m\261104-nar-PLAN.md
