---
quick_id: 260920-wkm
date: 2026-09-21
status: complete
commits:
  - f82b167  # test(quick-260920-wkm): consume per-box inpaint fits — invalidate_pagebox_fits helper + unit battery
  - b797eb1  # feat(quick-260920-wkm): inpaint finish consumes per-box fit data — second inpaint no longer re-processes the cleaned region
tests_added: 6
suite_before: ~1550 passing (pre-task baseline per brief; measured post-change collection 1557 = ~1551 prior + 6 new)
suite_after: 1557 collected — 1555 passed, 2 failed (both are known/flaky-env failures, re-verified green per the triage protocol; see Verification)
---

# 260920-wkm — Restore-tool "stale mask" after detect+clean

## What the bug was

After running Detect Text + a clean pass (inpaint C), drawing a new mask stroke (or restore-era stroke) and hitting C again, the second inpaint re-processed the already-inpainted box region: the obsolete auto region re-entered the LaMa mask, the fill pass re-baked the old median color under it, and the user's new stroke just composited on top — with no visible overlay explaining why (the `inpaint()` gate even re-enabled off the stale fits).

## Root cause

`MainWindow._on_inpaint_finished` consumed only the canvas mask DISPLAY planes (`canvas.consume_mask_display()` clears `_mask_manual` / `_mask_erase` / `_auto_bin`) but never consumed the per-box fit data (`PageBox.mask` / `.std_dev` / `.fill_color`) carried by the LIVE BoxItems. The 08.1 one-shot worker recomposes its plane as `(manual | compose_auto_binary(snapshot)) & ~erase` from that stored fit data (the canvas `_auto_bin` is only a display cache; `compose_auto_binary` / `compose_fill_specs` / `compose_fill_binary` read the stored per-box masks directly via `_has_auto_mask_content`). Plane consumption without fit invalidation left the already-inpainted region live in every consumer that snapshots boxes.

## The fix

- `manga_ai_studio/core/detection_boxes.py` — new headless `invalidate_pagebox_fits(boxes) -> int`: nulls `mask` / `std_dev` / `fill_color` on every box IN PLACE (the `derive_page_mask_state` live-mutation precedent), never touching geometry / payload / origin / `inpaint_override`; returns the number of boxes that carried fit data. All compose consumers then derive "no fit data" through the existing single predicate `PageBox._has_auto_mask_content` — zero consumer-logic changes.
- `manga_ai_studio/gui/main_window.py` — `_on_inpaint_finished` calls the new tiny `MainWindow._consume_pagebox_fits()` helper (invalidates fits on the live pageboxes from `canvas._box_items`, then `refresh_box_inpaint_states()` so border pens re-derive to `gate_skipped`) immediately after `consume_mask_display()`. Plus the Task 1 import. Siblings (`inpaint()` gate, `_has_pending_fill_work`, threshold/radius re-derives, D-11 flush) close automatically — no other production code touched; `canvas.py` / `box_model.py` read-only.

## Test coverage (6 new, RED → GREEN per task)

- `tests/test_core/test_detection_boxes.py` (+3): helper clears fit fields and all three compose consumers go dark + `inpaint_state` → `gate_skipped` + count; identity payload/geometry/override preserved and a fit-free neighbor isn't counted; empty list → 0.
- `tests/test_gui/test_inpaint_flow.py` (+3): finish-level consumption (snapshot fits `None`, compose empty, no pending fill work, pen re-derived); end-to-end repro of the reported flow — first inpaint, new simulated stroke (manual-plane mutation + `_invalidate_plane_bin_cache("manual")` + `recompose_mask`, no Qt modal loops), second inpaint has `inpaint_count == 1`, bbox inside the stroke rect, and every LaMa mask pixel inside the stroke rect; over-fix guard — post-finish strokes survive in the manual plane.

## Verification results

- Task 1 RED: 3 failed (ImportError), 16 passed → GREEN: 19 passed; collection 16 → 19 (+3).
- Task 2 RED: 2 stale-region assertions failed pre-fix, 15 passed (the over-fix guard holds by construction pre-fix) → GREEN: 17 passed.
- Sibling sweep (`test_batch_inpaint_parity.py` + `test_gui_gap_closure.py` + `test_gui_mask_planes.py` + `test_inpainting/test_inpaint_gui.py`): 63 passed.
- Full suite (`-q`): **1557 collected — 1555 passed, 2 failed** in 194s. Both failures re-verified per the brief's protocol:
  - `tests/test_gui_ocr_grab.py::test_canvas_copy_text_requested_wired_to_handler` — the KNOWN clipboard COM flake (`OpenClipboard Failed 0x800401d0` in Qt warnings); file alone: 33 passed.
  - `tests/test_gui_boxes.py::test_no_ghost_after_undo_and_scroll` — NOT in the known-flakes list; triaged as unrelated environment flake (see Deviations) rather than worked around.
- `git diff 23a4227..HEAD --name-only` (my commits, `e722f3f..HEAD`): exactly the 4 expected files. New `^def test_` count in the diff: exactly 6. Nothing under `.planning/` committed by me.

## Deviations from the plan

1. **Helper count predicate**: `invalidate_pagebox_fits` counts a box as "carried fit data" iff `pb.mask is not None`. The plan's own unit-test fixture defines the fit-FREE box as `mask=None`, and counting `std_dev`/`fill_color`-only boxes would have counted that fixture's neighbor (return 2, not 1). Consumption semantics are unchanged — for a mask-less box `inpaint_state` is `gate_skipped` regardless of `std_dev` (`box_model.py` short-circuits on `_has_auto_mask_content()` first), so nulling its other fields is observably inert.
2. **Task 2 RED shape**: `test_inpaint_finish_keeps_user_manual_strokes` (the over-fix guard) passed already at RED — it asserts the fix must not re-clear planes, which holds pre-fix by construction. The plan's "3 new tests fail on the stale-region assertions" is satisfied in substance by the other two (the exact pre-fix stale behaviors: live fit in the snapshot, `compose_auto_binary` non-empty).
3. **`test_no_ghost_after_undo_and_scroll` full-suite/file failure**: a viewport-grab sanity assertion (expects stroke-tint green `< 200`, measured 206) that raced under load. Evidence it is unrelated to this task: (a) no execution path — the test never invokes inpaint finish, and my diff executes only inside `_on_inpaint_finished`; (b) full-suite ordering runs `tests/test_gui_boxes.py` BEFORE `tests/test_gui/`, so the new tests had not even executed at failure time; (c) A/B: the file alone passed at pre-task production AND at HEAD on a quiet machine (235/235 both), and passes at HEAD when the machine is idle — machine load is the discriminating variable; (d) the failure content is a borderline render-timing threshold. Reported here per instructions instead of weakening or skipping anything. Net suite arithmetic vs the ~1556 expectation: 1555 passed + 2 re-verified flakes = 1557 collected ≈ baseline (1550–1551) + 6 new.
