---
task: 261104-nar
title: "Batch leveling — Apply to All Pages… in the Curves dialog (scope + skip-color + grayscale prep, worker batch, one image-only undo record per page)"
status: complete
completed: 2026-11-06
interpreter: C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe
suite_collected: 1702  # live --collect-only -q = 1702 = 1669 (planning-time baseline) + 33 — exact ledger match
suite_full_run: "2 failed, 1700 passed in 502.29s (0:08:22)"
commits:
  - 83dda8d  # Task 1 — core ops (12 items)
  - 343da29  # Task 2 — dialog gray toggle (7 items)
  - c91256c  # Task 3 — Apply to All Pages batch (14 items; this summary's task)
files_changed_task3:
  - manga_ai_studio/core/batch_runner.py
  - manga_ai_studio/gui/curves_dialog.py
  - manga_ai_studio/gui/file_table.py
  - manga_ai_studio/gui/main_window.py
  - tests/test_gui_batch.py
  - tests/test_gui_curves_dialog.py
context_inheritance: >
  This task was resumed from an executor that died mid-Task-3 on a provider
  quota wall. Tasks 1+2 were already committed (83dda8d, 343da29); Task 3's
  six files survived in the working tree. This executor reconciled the
  unfinished Task 3 (4 failing tests in the combined run) and finished it —
  no Task 1/2 work was redone, no Task 3 code rewritten.
---

# Quick Task 261104-nar — Execution Summary

## What was implemented

**Task 1 (83dda8d, predecessor):** core ops in `core/image_ops.py` — pure
numpy `to_grayscale(page, mode)` (luminance 0.299/0.587/0.114 or single
R/G/B plane; 8-bit gray in the (H,W,3) RGB shape), `is_likely_color(page,
threshold)` (mean channel-spread, STRICTLY-above semantics) with module
constant `COLOR_SPREAD_THRESHOLD = 12.0`, and additive `channel` param on
`patch_level` (+12 items).

**Task 2 (343da29, predecessor):** Curves dialog grayscale toggle —
`_compute_histograms(src)` refactor, one-time working-image conversion,
histogram/preview/dropper coherence, `result_gray` carrier (+7 items).

**Task 3 (c91256c, this executor — reconciled the predecessor's uncommitted
working tree):**
- `core/batch_runner.py` — `batch_level_pages(pages, master_points,
  channel_points, convert_gray, gray_mode, skip_color, color_threshold=…,
  progress_callback=None, abort_flag=None)` — numpy-only body (source-scan
  pin green), loop-top abort preceding the D-10 `(percent, name)` progress
  emission, D-04 per-page failure isolation, skip-color via
  `is_likely_color` per page inside the loop, gray→curve order, inputs
  never mutated, fresh result arrays.
- `gui/file_table.py` — `ExtendedSelection` + `selected_paths()` in MODEL
  order; `select_path` keeps ClearAndSelect (session loads still select
  exactly one row).
- `gui/curves_dialog.py` — `apply_all_btn` ("Apply to All Pages…", before
  Cancel, not default) + `_request_batch()` (stores payload + `result_gray`,
  sets `batch_requested`, accepts) + module-private pure-collector
  `_BatchLevelOptionsDialog` (scope radios with counts, Selected gated on
  the selection, skip-color default ON, gray default color-page-dependent
  else remembered, Luminance/R/G/B mode combo) + `_DIALOG_QSS` extended
  with tokens-only QComboBox/QCheckBox/QRadioButton blocks (zero new hex).
- `gui/main_window.py` — `_on_curves` batch branch + `_start_batch_level`
  (is_likely_color on the base, remembered keys via `_settings()`, dialog's
  gray as the freshest remembered choice, scope resolution, rejected options
  dialog applies nothing), `_dispatch_batch_level` (gates → flush seam →
  GUI-thread materialization of every scope page: current_image /
  `_materialize_page_state(want_pixels=True)` / non-ASCII-safe headless disk
  read with current_image write-back → detached `(idx, name, pixels.copy())`
  payload → Worker + progress/result/error/aborted/finished wiring → flags +
  disabled table + determinate bar + Cancel), `_on_batch_level_finished`
  (ONE image-only undo record per page: live record for the current page via
  the `_apply_geometry_op` image-only tail with `rebaseline_original()`,
  `_pending_level_undo[idx] = pre` seed for the rest; `geometry_altered`
  NEVER set), first-visit seed popped in `on_page_selected` AFTER the Step-3
  display load, seeds cleared at all four session-swap seams, sampler
  `channel` param threading `patch_level(base, x, y, channel=…)`.

## Reconciliation decisions (each failing test: impl vs test, and why)

The predecessor's tree was functionally complete; all four failures were
TEST-side bugs (verified by live probes, not assumed). No implementation
code needed changing for the failures.

1. **`test_batch_level_pages_loop_top_abort_and_progress` — TEST fixed.**
   The test expected page 1's `(33, "p1.png")` progress payload to be
   emitted before the abort raise. The locked D-09 discipline
   `batch_level_pages` mirrors (`_run_batch_task` ~:215-226) checks the
   abort flag FIRST at the loop top, then emits progress — so a page the
   abort stops before it starts never emits. The test's own docstring
   ("raises Abort before page 1 starts") and its comment ("pages 1-2 never
   started") contradicted its expected list. Expectation corrected to
   `[(0, "p0.png")]`.

2. **`test_batch_level_dispatch_surface` (KeyError: 'op_running') — TEST
   fixed (instrumentation pattern).** The spy was a plain Python function
   monkeypatched onto the instance; the dispatch connects
   `self._on_batch_level_progress` and the Worker emits from the pool
   thread. Probed live with a scratch harness: a plain-function receiver
   attached to a worker-thread signal silently NEVER receives the queued
   emission in this PySide6 (no receiver thread affinity), while a bound
   method of a GUI-thread QObject delivers — which is why the predecessor
   observed "the spy never fired but cleanup did". The spy is now a bound
   method (`record`) of a small `_ProgressSpy(QObject)` living on the GUI
   thread. Additionally `progress_bar.isVisible()` is structurally False
   in this file (the window is never mapped — the onscreen-suite rule), so
   the bar assertion uses `isHidden()` (tracks the dispatch's
   `show()`/cleanup's `hide()` independent of unmapped ancestors). The
   probe confirmed the mid-run surface state: flags up, table disabled,
   bar shown, Cancel available.

3. **`test_batch_level_current_page_live_undo_record` ("page 0 has no
   pre-state; skipping") — TEST fixed (fixture precondition).** The
   finished handler reads `pre = image_files[idx].current_image` (the
   dispatch's documented "assert not None" precondition). The real
   dispatch materializes every scope page's model state (flush seam /
   lazy materialize / disk-read write-back) BEFORE the worker runs —
   verified `_snapshot_current_page` (main_window ~:3405-3407) writes
   `current_image` from the canvas. The test calls the finished handler
   DIRECTLY, bypassing that materialization, on a lazy page whose
   `current_image` is None (freshly loaded folder pages keep the model
   light — confirmed by probe). The test now mirrors the dispatch's
   materialization itself (`window.image_files[0].current_image =
   pre0.copy()`), the exact seam the sibling first-visit-seed test already
   exercises on page 1. Handler behavior unchanged (its skip-and-log is
   the D-04-flavored robustness, never hit in the real flow).

4. **`test_batch_detect_restores_current_page_mask_on_canvas` (pre-existing,
   failed only in the predecessor's combined run) — environmental,
   NOT a regression.** Triaged as instructed: passed test-alone (first
   action this session), passed file-alone (35/35 batch file run), and
   passed inside the final full suite. The Task-3 diff touches
   `on_page_selected`'s tail (the seed pop, popped AFTER the display load;
   `incoming_idx` verified to be defined at the Step-3 head, so the pop
   targets the incoming page) but the dispatch/seed code cannot affect
   batch-detect; combined with the three green runs, this is the
   documented viewport-under-load family (churning membership).

Nothing was weakened or skipped: the three fixes make the tests test what
the plan's ledger says they test (loop-top abort ordering, the observable
dispatch surface, the live-undo record under the dispatch's real
materialization contract).

## Per-task pytest results (pinned interpreter)

| Scope | Result |
|---|---|
| tests/test_core/test_image_ops.py (Task 1) | green (committed with 83dda8d) |
| tests/test_gui_curves_dialog.py (Tasks 2+3) | green — file run 63 passed (with test_gui_file_table.py) |
| tests/test_gui_batch.py (Task 3) | green — file run 35 passed |
| tests/test_gui_file_table.py | green (no new tests; file_table.py changes covered by the batch tests, as the plan notes) |
| Full suite | 1702 collected; **1700 passed, 2 failed** in 8:22 — both environmental, both green in isolation |

## Full-suite ledger reconciliation

Live `pytest --collect-only -q` = **1702 = 1669 + 33** — the plan's expected
number holds exactly (baseline 1669 was derived live at planning time; no
sibling amendment landed in between). Growth: Task 1 +12, Task 2 +7, Task 3
+14 = +33.

## Triage performed (full-run environmental families)

- `test_gui_denoise_dialog.py::test_denoise_loupe_frame_is_1to1_pane_sized_crop`
  — denoise loupe under load (documented family since 6941176). Test-alone:
  PASS. File-alone: 22/22 PASS.
- `test_gui_ocr_grab.py::test_grab_history_click_recopies_older_entry`
  — clipboard/COM churn (`OleSetClipboard … COM error 0x800401d0:
  OpenClipboard Failed` in the captured Qt warnings). Test-alone: PASS.
  A separate file-alone re-run failed with a DIFFERENT pair
  (`…recopies_older_entry` + `…wired_to_handler`), and `test_alone` of
  `test_box_text_copy_handler_empty_rules` (a third member) passed —
  membership churns run-to-run exactly as the plan documents; every
  observed member passes in isolation.
- `test_batch_detect_restores_current_page_mask_on_canvas` (from the
  predecessor's combined run) — see reconciliation decision 4: green in
  test-alone, file-alone, and the final full run.

Structural laws verified post-reconciliation: `preview_callback` appears
exactly once in curves_dialog.py (call site :1372; the structural test is
green); `batch_level_pages` imports nothing Qt in its body (only the lazy
`worker_thread.Abort`); the Qt-free source-scan pin test is green;
`geometry_altered` never set by leveling (pinned by the live-undo test).

## Commits

- `83dda8d` — Task 1: core leveling batch ops (+12 tests)
- `343da29` — Task 2: Curves dialog grayscale prep toggle (+7 tests)
- `c91256c` — Task 3: Apply to All Pages — options dialog + worker batch +
  one image-only undo record per page (+14 tests) — 6 files, +1462/-5
  (includes this session's three test reconciliations)

Code-only commits; no `.planning/` files committed; this SUMMARY is left
uncommitted per the plan.
