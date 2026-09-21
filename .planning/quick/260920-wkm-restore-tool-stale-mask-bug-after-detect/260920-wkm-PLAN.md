---
id: 260920-wkm
kind: quick-bugfix
title: Restore-tool "stale mask" after detect+clean — inpaint finish never consumes per-box fit data, so the next inpaint recomposes the obsolete auto region
branch: main
created: 2026-09-20
interpreter: C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe
must_haves:
  truths:
    - "Root cause class: STALE CACHED MASK NOT CLEARED. `MainWindow._on_inpaint_finished` consumes the canvas mask DISPLAY planes (`canvas.consume_mask_display()` clears `_mask_manual`/`_mask_erase`/`_auto_bin`) but never consumes the per-box fit data (`PageBox.mask` / `.std_dev` / `.fill_color`) carried by the live BoxItems. The 08.1 one-shot worker recomposes its inpaint plane as `(manual | compose_auto_binary(boxes_snapshot)) & ~erase` from that stored fit data — so after a detect+clean inpaint, the ALREADY-INPAINTED box region is silently re-added to the second inpaint's mask, and the fill pass re-bakes the old median color under it. The user's new restore-era stroke then composites on top."
    - "The auto plane (`canvas._auto_bin`) is only a DISPLAY cache; `compose_auto_binary` / `compose_fill_specs` / `compose_fill_binary` (the worker's source of truth) read the STORED per-box masks directly (detection_boxes.py:393/443/479). Clearing planes without invalidating fits leaves the stale region live in every consumer that snapshots boxes."
    - "NOT a wrong-base-image compositing bug (investigated and ruled out): `canvas._set_image_from_numpy(bbox=...)` composites onto the LIVE pixmap read fresh each call (canvas.py:1249-1260, the CR-13 fix), and the Restore tool (canvas.py:1936-2191) stamps baseline pixels into a per-stroke numpy copy without ever touching mask planes. The stale content enters through mask recomposition, not the image base."
    - "The Restore tool is INCIDENTAL to the repro: any manual stroke drawn after a clean-tool inpaint hits the same staleness (the pre-fix second inpaint re-processes the old box region). The fix belongs in the inpaint finish path, not in the restore tool."
    - "Sibling sweep: `inpaint()`'s fill-aware gate (main_window.py:6674) and `_has_pending_fill_work` (main_window.py:6433) read the same live fits, so they close automatically once fits are invalidated; `_on_std_dev_threshold_changed` / radius re-dilate re-derive from `boxes_snapshot()` and will honestly derive EMPTY after the fix; `_on_restore_committed` (main_window.py:2176) consumes no mask by D-14 design and needs no change; `batch_runner.py` (batch clean) composes from `page.boxes` on freshly detected pages in a separate process-pipeline and is unaffected. Page-switch is safe: the D-11 outgoing flush persists the already-consumed canvas planes, and fit invalidation happens on the same live PageBox objects the flush snapshots."
    - "House law honored: pytest only via the pinned interpreter; no Qt native modal loops in tests (strokes are simulated by mutating the manual plane + `_invalidate_plane_bin_cache` + `recompose_mask`, the canvas's own stroke-commit mechanism); pixels crossing boundaries stay `.copy()`-detached; style data only via TextStyle.to_dict/from_dict (not touched here)."
  artifacts:
    - "manga_ai_studio/core/detection_boxes.py — new headless `invalidate_pagebox_fits(boxes)` helper (single invalidation site; returns count consumed)"
    - "manga_ai_studio/gui/main_window.py — `_on_inpaint_finished` calls it on the LIVE pageboxes right after `consume_mask_display()` + refreshes border states"
    - "tests/test_core/test_detection_boxes.py — unit battery for the helper (RED first)"
    - "tests/test_gui/test_inpaint_flow.py — regression battery reproducing the reported stale-mask flow end-to-end (RED first)"
  key_links:
    - "gui/main_window.py:7223 — `self.canvas.consume_mask_display()` (the incomplete consumption; the fix appends fit invalidation here)"
    - "gui/main_window.py:6888-6903 — worker recomposes `inpaint_binary = (manual | auto_bin) & ~erase` from the SNAPSHOT's stored fits (the stale-region re-entry point)"
    - "gui/main_window.py:6949-6966 + 7047 — fill pass bakes `compose_fill_specs` into the page, then `inpaint_patches(page, inpaint_binary, ...)`"
    - "core/detection_boxes.py:393-440 / 443-476 / 479-508 — compose_auto_binary / compose_fill_binary / compose_fill_specs read stored `pb.mask` via `pb._has_auto_mask_content()`"
    - "core/box_model.py:198-229 — `_has_auto_mask_content`: mask None or getbbox None → no contribution (the predicate that goes dark once fits are invalidated)"
    - "gui/canvas.py:863-896 — `consume_mask_display` clears planes + `_auto_bin` ONLY (docstring states the plane scope; fits are out of its reach)"
    - "gui/canvas.py:2912-2931 — `boxes_snapshot()` forwards live `pb.mask.copy()/std_dev/fill_color` into the worker snapshot"
    - "gui/main_window.py:6414-6431 / 6433-6463 — `refresh_box_inpaint_states` + `_has_pending_fill_work` (post-fix they derive gate_skipped/False)"
    - "gui/main_window.py:1707-1713 — `_refresh_action_states` inpaint gate (`has_mask_content or _has_pending_fill_work`) — stays honest post-fix"
    - "tests/test_gui/test_inpaint_flow.py:36-114 — existing helpers (`_make_pb`, `_FakeModel`, `_make_window`, `_open_page_window`) reused by the new tests"
---

<objective>
Stop the second inpaint (the restore-tool workflow: detect+clean → restore strokes → draw a new mask → inpaint) from re-processing the already-inpainted box region. Consume the per-box inpaint fit data at inpaint finish — completing the CR-04 mask consumption — so `compose_auto_binary` / `compose_fill_specs` recompose EMPTY on the next run and the second inpaint's mask is exactly the user's new manual stroke (minus erase). Prove it with a test-first regression battery that reproduces the reported flow.
</objective>

<context>

### Verified repro chain (user's flow mapped to code)

1. **Detect + clean (first inpaint)** — detection fits every box in place (`derive_page_mask_state` writes `pb.mask` / `pb.std_dev` / `pb.fill_color` on the LIVE PageBoxes) and seeds the display auto plane (`main_window.py:6198`). Inpaint (C) extracts `boxes_snapshot = self.canvas.boxes_snapshot()` (main_window.py:6695) + the manual/erase planes, and the worker (main_window.py:6742) recomposes `inpaint_binary = np.where(erase>0, 0, manual | compose_auto_binary(snapshot, threshold, page_size))` (main_window.py:6888-6903), bakes `compose_fill_specs` into the page (6949-6966), and runs `inpaint_patches` (7047). Result lands via `_on_inpaint_finished` (7134): bbox composite onto the live image (7196), current_image write-back (7208), `consume_mask_display()` (7223).
2. **The gap** — `consume_mask_display` (canvas.py:863-896) fills the manual/erase planes transparent and drops `_auto_bin`, but the LIVE BoxItems still carry their fit-time `pb.mask` (box-cropped mode-"1" PIL) + `std_dev` + `fill_color`. Nothing in the finish path clears them.
3. **Restore strokes** — canvas.py:1936-2191 stamps `_original_image_numpy` pixels into a per-stroke numpy copy and commits via `restore_committed` → `_on_restore_committed` (main_window.py:2176). No mask planes are touched (by design) — and none of this invalidates fits either.
4. **New manual mask** — a brush stroke dual-writes into `_mask_manual` and the composite (canvas.py:1963-1970).
5. **Second inpaint — THE BUG** — `boxes_snapshot()` again forwards the intact stale fits (canvas.py:2912-2931); the worker recomposes the OLD box region into `inpaint_binary` from `compose_auto_binary` (detection_boxes.py:421-440) even though every canvas plane is empty; `compose_fill_specs` re-bakes the old median color under LaMa. The result: the obsolete region re-inpainted, the new stroke applied on top — exactly the report. `auto_contrib` (main_window.py:6926) and the `inpaint()` gate (main_window.py:6674) read the same stale fits, which is why the action even re-enables with no visible overlay.

### Fix shape (root cause, not symptom)

Complete the CR-04 consumption: at inpaint finish, AFTER `consume_mask_display()`, null `mask`/`std_dev`/`fill_color` on the LIVE pageboxes via one headless helper, then `refresh_box_inpaint_states()` so the border pens re-derive to `gate_skipped` (grey dash). Every downstream consumer (`compose_*`, `_has_pending_fill_work`, the `inpaint()` gate, threshold/radius re-derives, the D-11 save/page-switch flush) then sees fit-free boxes through the existing `_has_auto_mask_content` predicate (box_model.py:198-229) — no consumer logic changes. In-place mutation of the live PageBoxes follows the `derive_page_mask_state` precedent ("MUTATES the live PageBox list", STATE decisions Phase 08); the canvas planes are already cleared and must NOT be re-cleared (the user may have strokes by then — order matters: invalidation touches ONLY PageBox fields).

### Ruled out (for the executor's benefit)

- Wrong-base compositing: `_set_image_from_numpy(bbox=...)` re-reads the live pixmap per call and only swaps the bbox region (canvas.py:1249-1260); `get_image_numpy()` is a detached copy per call (canvas.py:1071-1110). No stale image base exists.
- Restore-tool state: restore keeps no mask state and shares only `brush_size`; its baseline slot (`_original_image_numpy`) affects which pixels a restore stroke PAINTS, never what inpaint MASKS.
- Renderer/pixmap staleness: `QImage(...).copy()` detachment is enforced at every bridge (canvas.py:1284-1290, 2054-2055); the bug reproduces in pure numpy composition, before any QPixmap exists.

</context>

<tasks>

### Task 1 — `invalidate_pagebox_fits` helper + unit battery (test-first)

files:
- manga_ai_studio/core/detection_boxes.py
- tests/test_core/test_detection_boxes.py

action:
1. RED: append to `tests/test_core/test_detection_boxes.py` (reuse the local PageBox construction pattern already in that file — a box-cropped mode-"1" PIL mask sized exactly to the box, `std_dev`, `fill_color`):
   - `test_invalidate_pagebox_fits_clears_fit_fields_and_compose_consumers`: a fit-carrying PageBox (mask content + std_dev 30 > threshold 15 + fill_color) contributes to `compose_auto_binary` / `compose_fill_specs` / `compose_fill_binary` and reports `inpaint_state(15.0) == "will_inpaint"`; after `invalidate_pagebox_fits([pb])`: `pb.mask is None`, `pb.std_dev is None`, `pb.fill_color is None`, all three compose functions return empty/zero, `pb.inpaint_state(15.0) == "gate_skipped"`, and the helper returns `1`.
   - `test_invalidate_pagebox_fits_preserves_identity_payload_and_counts_fit_free`: a second, fit-FREE PageBox (mask None) in the same list is left untouched, the helper returns `1` (not 2), and the box's `box` geometry + `payload.text` + `inpaint_override` are unchanged (invalidation consumes FIT DATA only — never user geometry/text/override).
   - `test_invalidate_pagebox_fits_empty_list_returns_zero`: `invalidate_pagebox_fits([]) == 0` (trivial contract lock).
2. GREEN: add to `detection_boxes.py` (next to the compose siblings, sharing their semantics):
   ```python
   def invalidate_pagebox_fits(boxes: list[PageBox]) -> int:
       """Consume per-box inpaint fit data (quick-260920-wkm).

       Nulls ``mask`` / ``std_dev`` / ``fill_color`` on every box IN PLACE
       (the derive_page_mask_state live-mutation precedent) so the compose_*
       family and PageBox.inpaint_state derive "no fit data" via
       _has_auto_mask_content. Deliberately does NOT touch box geometry,
       payload, origin, or inpaint_override. Returns the number of boxes
       that actually carried fit data.
       """
   ```
   Import in `main_window.py` alongside the existing `compose_auto_binary` import (top of file, ~line 76).

verify:
- RED first: `& "C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe" -m pytest tests/test_core/test_detection_boxes.py -q` — the 3 new tests fail (ImportError/AttributeError on the missing helper counts as RED); pre-existing tests in the file stay green.
- GREEN: same command — all pass (pre-existing tests untouched: expected +3 `^def test_` in this file).
- Full core file count check: `& "C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe" -m pytest tests/test_core/test_detection_boxes.py -q --co -q | tail -1` shows the collected count grew by exactly 3.

done:
- Helper exists with the exact contract above; 3 new unit tests pass; no unrelated test in the file changed or weakened.

Commit: `test(quick-260920-wkm): consume per-box inpaint fits — invalidate_pagebox_fits helper + unit battery`

### Task 2 — Consume fits in `_on_inpaint_finished` + end-to-end stale-mask regression battery (test-first)

files:
- manga_ai_studio/gui/main_window.py
- tests/test_gui/test_inpaint_flow.py

action:
1. RED: append to `tests/test_gui/test_inpaint_flow.py` (reuse `_make_pb`, `_FakeModel`, `_make_window`, `_open_page_window`, `_FakeBoxItem` — extend the fake with a `current_box()` returning `pagebox.box` so `canvas.boxes_snapshot()` works):
   - `test_inpaint_finish_consumes_box_fits` (finish-level): open a page, install one fit-carrying DETECTED box (`std_dev=30`, fill_color, 60x40-sized page → box (5,5)-(20,18), mask sized to the box) via `window.canvas._box_items = [_FakeBoxItem(pb)]`, run `window._run_inpaint_task(...)` with `_FakeModel(fill=77)` and feed the result to `window._on_inpaint_finished(result)`. Assert: `window.canvas.boxes_snapshot()[0].mask is None` and `.std_dev is None` and `.fill_color is None`; `compose_auto_binary(snapshot, 15.0, page_size)` is all-zero; `compose_fill_specs(snapshot, 15.0) == []`; `window._has_pending_fill_work() is False`.
   - `test_second_inpaint_after_clean_targets_new_stroke_only` (THE reported bug, end-to-end): same setup; FIRST inpaint via `_run_inpaint_task` + `_on_inpaint_finished`; then simulate the user's new stroke by mutating the manual plane with QPainter (fillRect white rect at cols 30-40, rows 25-35) + `canvas._invalidate_plane_bin_cache("manual")` + `canvas.recompose_mask()` (the canvas's own stroke-commit mechanism — no Qt modal loops); snapshot again and assert `compose_auto_binary` is empty AND the composed `inpaint_binary` has nonzero pixels ONLY inside the new stroke rect; run the SECOND `_run_inpaint_task` with a fresh `_FakeModel(fill=123)` that records each mask it receives. Assert: `result2["inpaint_count"] == 1` (manual only — pre-fix it is 2 via the stale auto box), `result2["bbox"]` lies inside/at the stroke rect (pre-fix it unions the old box region → RED), and every recorded model mask's nonzero pixels lie ONLY within the stroke rect (pre-fix the old box region is present → RED).
   - `test_inpaint_finish_keeps_user_manual_strokes` (fix-safety guard): after the finish handler ran, draw the new stroke as above and assert `mask_to_numpy_binary(window.canvas._mask_manual)` still has content in the stroke rect (the fit invalidation must never re-clear the planes — consumption order: planes at 7223, fits immediately after).
2. GREEN (production, main_window.py only): in `_on_inpaint_finished`, immediately after `self.canvas.consume_mask_display()` (line 7223), add:
   ```python
   # quick-260920-wkm: complete the CR-04 consumption — the compose_*
   # worker family reads per-box FIT data (mask/std_dev/fill_color), not
   # the canvas planes, so plane consumption alone leaves the already-
   # inpainted box region live for the next inpaint (the stale-mask bug:
   # detect+clean → draw a new mask → inpaint re-processed the old
   # region). Invalidate the fits on the LIVE pageboxes (same objects the
   # D-11 flush and boxes_snapshot read) and re-derive the border pens.
   self._consume_pagebox_fits()
   ```
   with a tiny MainWindow helper next to `refresh_box_inpaint_states` (main_window.py:6414):
   ```python
   def _consume_pagebox_fits(self) -> None:
       invalidated = invalidate_pagebox_fits(
           [it.pagebox for it in self.canvas._box_items]
       )
       if invalidated:
           self.refresh_box_inpaint_states()
   ```
   House law: pixels never cross a signal here (PIL masks are dropped, not moved); the `.copy()` discipline of boxes_snapshot is untouched; no canvas-plane mutation is added.

verify:
- RED first: `& "C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe" -m pytest tests/test_gui/test_inpaint_flow.py -q` — the 3 new tests fail on the stale-region assertions (pre-fix behavior); all pre-existing tests in the file stay green.
- GREEN: same command — all pass (expected +3 `^def test_` in this file).
- Sibling sweep (read-only, must already hold once GREEN): `& "C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe" -m pytest tests/test_gui/test_batch_inpaint_parity.py tests/test_gui_gap_closure.py tests/test_gui_mask_planes.py tests/test_inpainting/test_inpaint_gui.py -q` — batch parity + consume/planes/restore-adjacent guards all green (batch_runner composes from fresh `page.boxes` per file and is unaffected; `_on_restore_committed` consumes no mask by D-14 design).
- Full suite: `& "C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe" -m pytest -q` — expected ~1556 passing (baseline ~1550 + 6 new: 3 from Task 1 + 3 from Task 2); zero failures in previously passing tests; no unrelated test modified or weakened (git diff shows only the 4 files listed across both tasks).

done:
- The reported flow is covered by a passing end-to-end regression: second inpaint's mask is exactly the new manual stroke; the old box region is never re-filled or re-inpainted.
- `_on_inpaint_finished` completes the CR-04 consumption (planes + fits + pen refresh); restore and fill paths unchanged; batch parity tests green.

Commit: `feat(quick-260920-wkm): inpaint finish consumes per-box fit data — second inpaint no longer re-processes the cleaned region`

</tasks>

Notes for the executor:
- Docs artifacts (PLAN/SUMMARY/STATE) are NOT committed by you — the orchestrator owns the docs commit.
- The executor runs on `main` directly; no worktrees, no branching.
- If `_FakeBoxItem` needs `current_box()`, add it to the existing fake in the test file (test-only; never modify `BoxItem` for tests).
- Keep the production diff minimal: Task 2 touches `main_window.py` only (+ the Task 1 import line); `canvas.py` and `box_model.py` are read-only references this time.
