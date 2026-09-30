---
task: 260929-ur9
title: "Full-resolution live previews — Sharpen full-page live (cached blur+mask compose); Denoise 1:1 drag-pan loupe (async worker)"
status: complete
completed: "2026-09-29"
interpreter: C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe
base: 549a9e6
commits:
  - 277d604
  - 3769334
suite:
  baseline_collected_at_277d604: 1621
  plan_expected: 1627
  collected: 1628
  passed: 1626
  failed: 2
  failures: pre-existing environmental only (known clipboard/COM family + viewport pixel ghost; membership churn vs the baseline worktree at 277d604 — all three observed failures pass in isolation)
---

# Quick Task 260929-ur9 — Summary

## What shipped

### Task 1 — Sharpen: full-page full-res live preview + core stage cache (commit `277d604`, prior executor; summarized from the plan + commit)

- `manga_ai_studio/core/image_ops.py`: `sharpen_page` grew ONE keyword-only
  `stage_cache: dict | None = None`. `_sharpen_plane` memoizes the
  radius/edge-dependent stages `(g, m)` under
  `(radius_x10, edge_choice, plane_f32.shape)` — computed on miss by the
  EXISTING expressions, reused verbatim on hit; `d`/gate/compose always
  recompute (gate depends on threshold). The identity short-circuit
  (`amount_pct == 0 or radius_x10 <= 0 → arr.copy()`) stays ahead of all
  cache logic. Cached vs uncached output is byte-identical STRUCTURALLY
  (same code, deterministic cv2 stages); positional splat contract
  unchanged.
- `manga_ai_studio/gui/sharpen_dialog.py`: `_PREVIEW_LONG_EDGE` deleted,
  debounce tightened 300 → 100 ms; the base is held at FULL resolution;
  `_render_preview_now` stays synchronous on the GUI thread and passes
  `stage_cache=self._stage_cache` (one cache per base, dialog-owned); the
  "reduced resolution" `preview_note` is gone (helper geometry label
  stays).
- Tests: 6 new functions — 2 core (byte-identity cold/warm, parametrized
  grayscale + colored; stage `is`-reuse/rebuild/short-circuit) + 4 dialog
  (full-res frame byte-identical to a direct core call; dialog cache
  reuse/rebuild; note removed; debounce == 100) + 2 honest reworks
  (`test_sharpen_dialog_preview_is_debounced_full_page` — the
  `long_edge <= 800` assertion inverted to `frame.shape == page.shape`;
  `test_sharpen_dialog_finished_stops_debounce_timer` — docstring
  honesty, assertions unchanged, sharpen renders stay synchronous).

### Task 2 — Denoise: 1:1 drag-pan loupe with async latest-wins rendering (commit `3769334`)

- `manga_ai_studio/gui/denoise_dialog.py`:
  - Constants: `_LOUPE_PANE_W = 480`, `_LOUPE_PANE_H = 360` added;
    `_PREVIEW_DEBOUNCE_MS = 300` kept; `_PREVIEW_LONG_EDGE` deleted
    (with `_downscale`).
  - Module-private `_LoupePane(QLabel)`: fixed 480x360
    (`setFixedSize` — deterministic in headless tests, no layout
    dependence), OpenHand/ClosedHand cursors, mousePress anchors
    `(pos, origin0)`, mouseMove reports cumulative `(dx, dy)` to the
    dialog, mouseRelease ends. `set_frame` converts via
    `QImage(..., Format_RGB888).copy() → setPixmap` — the `.copy()` is
    the Qt-boundary detach. NO render logic in the pane.
  - `_crop_region() → (x, y, cw, ch)`: crop = `(min(pane_w, page_w),
    min(pane_h, page_h))` — 1:1, never scaled; origin clamped to
    `[0, page − crop]`. Initial origin = page center
    (`((page_w − crop_w)//2, (page_h − crop_h)//2)`; `(0, 0)` without a
    page; a bare `DenoiseDialog()` stays constructible).
  - `_pan_by(dx, dy)`: origin moves OPPOSITE the drag delta, clamped to
    the page bounds, then restarts the SAME single-shot 300 ms debounce
    timer — renders happen only on settle, never mid-drag. (A pan that
    hits an edge and does not move the origin does not re-arm the
    timer — no redundant renders at the clamp.)
  - Module-level `_denoise_crop(crop, strength, color_strength,
    template_window, search_window)` — the worker task fn, numpy/PIL
    only (the T-01-07 worker-body law); delegates to
    `image_ops.denoise_page` (returns a NEW array, never mutates).
  - `_render_preview_now` is the async kicker: same None-guards; bumps
    `self._preview_gen` on the GUI thread; crops
    `base[y:y+ch, x:x+cw].copy()` (detached for the thread boundary);
    `Worker(_denoise_crop, crop, s, cs, tw, sw, no_progress_callback=True)`
    on `QThreadPool.globalInstance()`; `result.connect(lambda frame,
    gen=gen: self._deliver_loupe_frame(frame, gen))`; `error.connect`
    drops silently (a failed preview must never crash the dialog);
    `finished.connect(... _live_workers.discard(worker))` and the worker
    is kept referenced in `self._live_workers`. Delivery threading was
    verified empirically before implementation: `WorkerSignals` lives on
    the main thread, so pool-thread emissions queue to the GUI thread
    even for lambda connections (probe with the repo's own `Worker`).
  - `_deliver_loupe_frame(frame, gen)`: `gen != self._preview_gen` →
    drop (latest-wins — exactly ONE frame, the newest generation's, ever
    delivers); letterboxes the crop into a (360, 480, 3) uint8 canvas
    padded (35, 35, 40) — the `#232328` dialog chrome — centered; then
    `loupe_pane.set_frame(canvas)` AND `preview_callback(canvas)` — ONE
    frame, both consumers, GUI thread.
  - M-1 extended to async: `finished` keeps the verbatim
    `self._preview_timer.stop` connect AND adds
    `self._invalidate_pending_renders` (bumps `_preview_gen`) so late
    workers after accept/reject/close deliver nothing.
  - `preview_note` text → `"Preview 1:1 — drag to pan"`.
- Tests (`tests/test_gui_denoise_dialog.py`): 7 new + 3 honest in-place
  reworks (file 6 → 13 test functions; all monkeypatch
  `manga_ai_studio.core.image_ops.denoise_page` with a deterministic
  recording/identity/sleeping stub where the math is not under test —
  the debounced-timing rework alone runs the REAL op):
  1. `test_denoise_loupe_initial_region_is_page_center` — 1200x1600 →
     origin (560, 420); `_crop_region` == (560, 420, 480, 360).
  2. `test_denoise_loupe_frame_is_1to1_pane_sized_crop` — frame ==
     (360, 480, 3) and pixel-equal to the stub of EXACTLY
     `base[y:y+360, x:x+480]`; the worker crop is `.base is None`
     detached; the four D-4 defaults reach the math.
  3. `test_denoise_loupe_drag_pans_region_and_clamps_to_bounds` — a REAL
     QTest press/move/release +40 px drag pans origin_x 560 → 520,
     restarts the debounce, renders nothing mid-motion; over-drags clamp
     to 0 and page − crop via direct `_pan_by` assertions.
  4. `test_denoise_loupe_rapid_pans_deliver_only_the_latest_render` —
     three overlapping ~150 ms renders (region changes between) deliver
     EXACTLY ONE frame, matching the LAST region; `_preview_gen == 3`.
  5. `test_denoise_dialog_stays_responsive_during_a_render` — a 20 ms
     probe QTimer accumulates ≥ 8 ticks across `qtbot.wait(250)` while a
     ~400 ms render is in flight and NO frame has arrived (the loop
     never starved); delivery then lands via the loop.
  6. `test_denoise_loupe_letterboxes_when_pane_exceeds_page` — 240x320
     page → frame (360, 480, 3), interior == the denoised full page at
     offset (80, 60), pad ring + four corners == (35, 35, 40).
  7. `test_denoise_preview_note_says_1to1_drag_to_pan` — note text
     contains "1:1" + "drag", no "reduc"; debounce still 300; pane fixed
     480x360 from birth; `_PREVIEW_LONG_EDGE`/`_downscale` gone.
  Reworks (5 across the task, edited in place, 0 deletions):
  1. `test_denoise_dialog_preview_is_debounced_and_downscaled` →
     `test_denoise_dialog_preview_is_debounced_1to1` (renamed; the dims
     assertion inverts to the pane-size 1:1 crop; waits moved to
     `qtbot.waitUntil` — async delivery; real op).
  2. `test_denoise_dialog_is_pure_collector` (frame now awaited via
     `qtbot.waitUntil` after the direct `_render_preview_now()` kick;
     same purity contract).
  3. `test_denoise_dialog_finished_stops_debounce_timer` (+ armed
     pending render + in-flight worker → close → zero frames after the
     worker would have finished — gen invalidation pinned).
  4. `test_sharpen_dialog_preview_is_debounced_and_downscaled` →
     `..._debounced_full_page` (Task 1).
  5. `test_sharpen_dialog_finished_stops_debounce_timer` (Task 1,
     docstring honesty).
  Stale "downscaled preview" module docstrings updated in both test
  files and both dialog modules (Task 1 covered the sharpen pair; Task 2
  the denoise pair).

## Suite numbers + environmental triage

- Full suite at HEAD `3769334` (pinned interpreter, single full run):
  **1628 collected, 1626 passed, 2 failed** —
  `tests/test_gui_boxes.py::test_no_ghost_after_undo_and_scroll` (the
  known viewport pixel ghost) and
  `tests/test_gui_ocr_grab.py::test_box_text_copy_handler_empty_rules`
  (the known clipboard/COM family — `OleSetClipboard: OpenClipboard
  Failed` in the captured Qt warnings; that exact test is a documented
  family member in the 260927-wl2 summary).
- Triage per the brief's protocol: throwaway git worktree at base
  `277d604` (after copying the gitignored
  `panelcleaner/comic_text_detector/models/` in — without it 3 test
  modules cannot even collect, same as the 260927-wl2 triage):
  **1621 collected, 1620 passed, 1 failed** —
  `test_run_ocr_selected_dispatches_worker_not_inline`, a DIFFERENT
  member of the churn-prone async/COM families (failing-set churn is the
  documented environmental signature). Isolation controls: the two HEAD
  failures BOTH pass in isolation at HEAD; the baseline failure passes
  in isolation in the worktree. Baseline ran pristine `277d604` code, so
  its flake is independent of this task's diff by construction.
  Superset/churn + isolation-green ⇒ all failures pre-existing
  environmental; **zero regressions from this task; nothing weakened or
  skipped**. Worktree removed + `git worktree prune` clean.
- Ledger: +13 test functions total (6 sharpen + 7 denoise). Collected
  arithmetic: 1628 = 1621 (at `277d604`) + 7 — see Deviations: Task 1's
  parametrized byte-identity battery collects 2, so its "6 tests" collect
  as 7 and the plan's 1620/1627 predictions are each one low. In the
  plan's own ledger terms: 1614 collected pre-task + 13 functions
  (+1 parametrization) = 1628.

## Verification trail

- Task 2 RED: the new battery against the old module fails collection
  (`ImportError: cannot import name '_LOUPE_PANE_H'`) — the plan's
  sanctioned RED form.
- Task 2 GREEN: `tests/test_gui_denoise_dialog.py` 13 passed, three
  consecutive runs (flake check after one order-dependent failure during
  bring-up was fixed — see Deviations). Neighbor files
  (`test_gui_image_dialogs.py`, `test_gui_edit_section.py`,
  `test_gui_curves_dialog.py`): 62 passed.
- Full suite via the pinned interpreter at final HEAD: 1628 / 1626
  passed / 2 environmental (above).
- Commit hygiene: exactly ONE Task-2 commit `3769334`;
  `git diff --name-only 277d604..3769334` = exactly
  `manga_ai_studio/gui/denoise_dialog.py` +
  `tests/test_gui_denoise_dialog.py`; no `.planning/` files staged;
  working tree clean except the pre-existing untracked `.planning/
  ui-reviews/`, `AGENTS.md`, `start.bat`; the broken untracked
  `pancleaner` symlink was never touched.

## Deviations

- **Suite collects 1628, not the plan's predicted 1627** (and the
  Task-1-era baseline was 1621, not 1620): Task 1's
  `test_sharpen_page_stage_cache_output_is_byte_identical_cold_and_warm`
  is parametrized (grayscale + colored), so its 1 test function collects
  as 2. The plan's +13-functions ledger is accurate; only the collected
  -count arithmetic missed the parametrization. Measured and recorded
  rather than forced.
- **Order-dependent bring-up failure fixed in the test (not weakened)**:
  the first GREEN run had `test_denoise_loupe_rapid_pans_deliver_only_
  the_latest_render` fail only when run after
  `test_denoise_dialog_stays_responsive_during_a_render` (which leaves
  `QThreadPool.globalInstance()` saturated with a sleeping 400 ms
  worker). Fix: wait for the FIRST frame (`qtbot.waitUntil`) before
  counting delivered frames instead of asserting on a fixed deadline;
  a fixed 400 ms settle window still proves no stale generation ever
  delivers. All 13 pass in three consecutive full-file runs.
- **Minor structural liberties inside the plan's locked design** (same
  behavior, noted for honesty): (a) the pane→dialog pan channel is one
  `_on_pan_message(*msg)` dual-mode callable (`("origin",)` anchor
  query + `(dx, dy)` apply) rather than two separate callables; (b) a
  pan that hits a clamp edge and does not move the origin skips the
  timer restart (prevents a redundant render at the bound); (c) the
  letterbox composer's else-branch (frame ≥ pane) defensively crops via
  `ascontiguousarray` — unreachable through `_render_preview_now` since
  crop = min(pane, page), but keeps `_deliver_loupe_frame` total.
