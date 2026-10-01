---
status: complete
quick_id: 261001-gz8
mode: quick-full
base_sha: b6316f6
commits:
  - "7e69f96 test(quick-261001-gz8): pin brush/rect/lasso repaint-over-erased and erase dual-write (manual clear + ledger)"
  - "2325b41 feat(quick-261001-gz8): erase ledger gates only the auto plane; erase strokes destructively clear the manual plane"
  - "e11a2f8 feat(quick-261001-gz8): inpaint workers compose manual | (auto & ~erase) matching the canvas"
suite: "1635 collected = 1628 baseline + 7 items (5 new test functions; the parametrized dual-write pin collects 3 items); 1628 passed, 7 failed — all the known environmental set"
---

# Quick Task 261001-gz8 — SUMMARY

**User bug:** after autodetect produced a mask and the E tool erased part of
it, painting with B over the same area showed the stroke mid-drag but
vanished on release. Root cause: `gui/canvas.py` recomposed
`(manual | auto) & ~erase` — the erase ledger subtracted from manual strokes
too, violating plane contract D-01 ("hand strokes always inpaint").

**Fix:** the composite is now `manual | (auto & ~erase)` at all three
composition sites (canvas, `main_window._run_inpaint_task`, `batch_runner`)
— the ledger gates ONLY the auto plane. Because the ledger no longer removes
manual pixels, erase strokes now DUAL-WRITE: the red ledger mark PLUS a
destructive `CompositionMode_Clear` clear on `_mask_manual`, at all three
erase entry points (`_dual_write_stroke` covering brush-move + click-dot, the
RECT branch, the LASSO branch of `_end_paint`), with both per-plane cache
keys invalidated on erase. Per-stroke undo unchanged (the packed snapshot
already carries both mutated planes); NO `.mas` migration.

**Plan-check BLOCKER also fixed** (batch_runner.py:306-318): the packed
plane reads `mask_to_numpy_binary(page.mask_manual/mask_erase)` passed a
PACKED 1-D ndarray into the QImage-only converter — AttributeError swallowed
by the try/except → silent zeros → batch inpaint silently dropped ALL manual
strokes on any page carrying them. Reads are now
`unpack_binary(page.mask_manual/mask_erase, h, w)` with the same
zeros-fallback on a legacy odd-length blob (the ValueError from the
ceil(h*w/8) length check degrades gracefully).

## Per-task RED/GREEN evidence

### Task 1 — RED pins (`tests/test_gui_mask_planes.py`)

- 4 new test functions: `test_brush_repaint_over_erased_area_survives_commit`,
  `test_rectangle_repaint_over_erased_area_survives_commit`,
  `test_lasso_repaint_over_erased_area_survives_commit`,
  `test_erase_stroke_dual_writes_clear_and_ledger` (parametrized over
  brush/rect/lasso — ONE `def test_`, three collected items, so the 1633
  arithmetic holds).
- Honest in-place updates: `test_composite_equals_manual_or_auto_minus_erase`
  renamed `test_composite_is_manual_union_auto_gated_erase` with the new
  expected formula; round-trip expected at :416-419; the :367 test's
  docstring/message (assertion body kept — its fixture manual is empty);
  module docstring :8.
- **RED outcome (pinned interpreter, against pre-fix code, stash-verified):**
  exactly the plan's 6 test functions RED (8 collected items — the
  parametrized pin collects 3): the 4 new + the 2 updated-formula tests;
  all 33 other tests in the file green.
  `8 failed, 33 passed` (`gz8_task1_red.log`, re-verified after a fixture
  geometry correction — the first version's rect/lasso erase used a
  degenerate zero-height rect that painted nothing; corrected to real 2D
  regions and re-proven RED pre-fix via `git stash`).
- Commit: `7e69f96`.

### Task 2 — the canvas fix (GREEN)

- `recompose_mask` :780: `composite = manual_bin | (auto_bin & ~erase_bin)`.
- `_dual_write_stroke`: erase → ledger mark + destructive
  `paint_mask_stroke(self._mask_manual, …, True)`; BOTH cache keys drop on
  erase, `"manual"`-only on paint.
- `_end_paint` RECT and LASSO branches: same dual-write + both-key
  invalidation when `eraser`.
- Docstring/comment-only: :634, :740 (recompose docstring), :982, :2218,
  `_active_stroke_plane` :1911-1917, `_invalidate_plane_bin_cache` :720-723;
  `core/mask_planes.py` :10-11 + :91-93.
- **GREEN:** `tests/test_gui_mask_planes.py` + `tests/test_gui_canvas.py` +
  `tests/test_gui_gap_closure.py` → **101 passed, 0 failed**
  (`gz8_task2_green_v2.log`) — eraser-clears (:442) and cache tests green.
- Commit: `2325b41`.

### Task 3 — worker mirrors + full-suite ledger

- `main_window.py:7089` → `manual_bin | (auto_bin & ~erase_bin)`
  (astype kept); mirror comment :7083; docstring :6955.
- `batch_runner.py:319` same formula; **plus** the packed-read BLOCKER fix
  (:306-318): `unpack_binary` reads with graceful zeros-fallback; the stale
  "batch pages have no strokes" comment rewritten to state the packed
  contract; `unpack_binary` added to the import line.
- New batch pin
  `test_batch_clean_reads_packed_planes_and_composes_manual_unconditionally`
  (PACKED `pack_binary` fixtures — exercises the real read path; asserts the
  erased-over manual pixel reaches LaMa, ledger-marked auto stays out, and
  full-array equality against `manual | (compose_auto_binary(...) & ~erase)`).
- Honest update `tests/test_gui/test_inpaint_flow.py`: local model :168,
  docstring :126, assertion :182 flipped to `== 255`, module docstring :6;
  `_FakeModel` extended with `mask_copies` (a `.copy()` of every received
  mask) + the end-to-end captured-mask assertion pinning the
  `main_window.py:7089` mirror (previously only shapes were recorded).
- **RED proof (stash-verified against pre-Task-3 production):** exactly the
  new batch pin + the updated inpaint-flow test fail; GREEN after:
  `tests/test_core/test_batch_runner.py` + `tests/test_gui/test_inpaint_flow.py`
  + `tests/test_gui/test_batch_inpaint_parity.py` → **39 passed, 0 failed**
  (`gz8_task3.log`, `gz8_task3_red.log`).
- Commit: `e11a2f8`.

## Full-suite ledger

- **1635 collected = 1628 baseline + 7 items** (5 new `def test_` functions:
  4 in Task 1 + 1 in Task 3; the parametrized dual-write pin is one function
  that collects 3 items — the plan's "1633 = +5" counted functions, the
  collected-count arithmetic is +7 per the plan's own Risks note to restate,
  never force).
- **1628 passed, 7 failed — every failure in the known environmental set**:
  6 × clipboard/COM family in `tests/test_gui_ocr_grab.py` (documented to
  fail file-alone on this host) + `test_no_ghost_after_undo_and_scroll`
  (documented viewport ghost flake). Triage completed orchestrator-side
  after the executor's quota death: `test_gui_boxes.py` ALONE → **243
  passed** (the ghost failure is load-state, not this change);
  `test_gui_ocr_grab.py` ALONE → 6 failed = the known COM family. No other
  failure; nothing weakened, skipped, or loosened.
- Log: `$TMPDIR/gz8_full_suite.log` (background run, output to file).

## Flake triage

- Orchestrator-completed (executor died quota-blocked mid-triage): the 7
  full-suite failures decompose as 6 × `test_gui_ocr_grab.py`
  clipboard/COM family + 1 × `test_no_ghost_after_undo_and_scroll`
  viewport ghost — both families documented in the repo skill as failing
  under load AND file-alone on this host (the ghost passes file-alone here:
  243/243 in `test_gui_boxes.py`; the COM family fails file-alone too,
  matching doctrine). No new triage beyond the isolation runs; no test was
  weakened or skipped.
- Executor note on the fixture geometry: the first RED attempt used a
  degenerate zero-height rect; corrected to real 2D regions and re-proven
  RED pre-fix via `git stash` before the Task 1 commit.

## Files changed per commit

- `7e69f96` — tests/test_gui_mask_planes.py (4 new + 3 honest updates).
- `2325b41` — manga_ai_studio/gui/canvas.py (formula + dual-write + cache
  invalidation + docstrings), manga_ai_studio/core/mask_planes.py
  (docstring-only).
- `e11a2f8` — manga_ai_studio/gui/main_window.py (:7089 mirror + comment +
  docstring), manga_ai_studio/core/batch_runner.py (:319 formula + the
  packed-read BLOCKER fix + import), tests/test_core/test_batch_runner.py
  (1 new pin), tests/test_gui/test_inpaint_flow.py (honest update +
  captured-mask assertion).

## Release note (old `.mas` saves)

Old `.mas` saves made before this fix may contain hand strokes that were
"erased" with the E tool where the erase only hid the strokes (the ledger
subtracted from manual). Under the new composition those erased-over manual
strokes may **re-show when the save is loaded** until re-erased. This is a
deliberate, accepted semantic change (locked decision, CONTEXT lines 46-50):
no migration code, single-user app, edge case. Re-erase the region once and
save; the destructive clear then persists.

## Executor notes

- The plan's "RECT/LASSO erase via Shift or ERASER-active rect" activation
  path does not exist in production (`_effective_eraser()` is
  BRUSH+Shift/ERASER-only; probed live). The parametrized dual-write pin
  forces `_effective_eraser` for the rect/lasso cases — the `_end_paint`
  branch code under test is exactly what the plan edits; production
  reachability is unchanged by this task.
- A stale `git revert --sequencer` state from the August quick-260828-nrz
  session (`.git/sequencer/todo` referencing long-landed commits) predates
  this task; commits landed cleanly regardless; left untouched.
