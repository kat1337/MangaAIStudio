---
id: 260921-km2
status: complete
completed: 2026-09-21
branch: main
interpreter: C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe
commits:
  - 54f2c24 feat(quick-260921-km2): prepareGeometryChange contract in set_content + _detach_and_retire choke point (group-move holder hygiene)
  - 9063d68 test(quick-260921-km2): pin removal-seam choke-point routing + styled-box graveyard lifetime contracts
suite: 1565 collected = 1557 baseline + 8 new; full run 1564 passed / 1 failed (known clipboard COM flake, triaged green in isolation)
---

# 260921-km2 SUMMARY — Native scene-paint crash after deleting a detected box (drawItems UAF)

## What changed per task

### Task 1 — root fix + choke point (commit 54f2c24)

- `manga_ai_studio/gui/box_item.py` — `TypesetOverlayItem.set_content` now opens
  with `self.prepareGeometryChange()` as the FIRST statement, before the
  `if not text:` early return and both render paths. One call covers all three
  `_pixmap` mutation sites (:738 empty / :827 unrotated / :954 rotated via
  `_render_rotated`); comment documents the Qt contract and the crash lineage.
  `preview_rotation`/`clear_preview_rotation` untouched (their existing
  prepareGeometryChange calls are correct and stay).
- `manga_ai_studio/gui/canvas.py` — new `_detach_and_retire(items)` choke point
  next to the graveyard, body in the plan's load-bearing order:
  1. `prepareGeometryChange()` per item WHILE STILL IN the scene (in-scene only;
     after removeItem it is a no-op — ordering is load-bearing),
  2. `removeItem` per item (+ `_box_items` membership dropped here — see note),
  3. strip `_selection_order` / `_primary_box` / `_group_move` / `_moving_box`,
  4. `_retire_boxes(items)` (graveyard semantics byte-identical; a
     `logger.debug(f"box_retire: n=...")` breadcrumb added per the plan's
     optional instrumentation note).
  All three removal sites routed through it: set_boxes rebuild, group-delete
  branch, `_remove_box`. `_clear_crop_dim` deliberately NOT routed (crop
  dim-overlay QGraphicsRectItems, never BoxItems). The graveyard
  (`_retire_boxes`/`_release_graveyard`) and the Shiboken paint guard are
  unchanged.
- `tests/test_gui_boxes.py` — 5 new tests (see below).

**Executor note (plan-text delta, no behavior deviation):** the plan's 4-step
choke-point sketch omits that the former inline loops at the group-delete and
`_remove_box` sites ALSO did `self._box_items.remove(...)` (:2415/:3703
pre-change). Dropping `_box_items` membership therefore moved INTO the choke
point's step 2 — otherwise `box_count()`/hit-testing would see ghost items
after every removal. set_boxes keeps its `removed/self._box_items = []`
handoff, the wholesale holder resets, and the `_flush_pending_nudge()` position.

### Task 2 — routing pins + lifetime contracts (commit 9063d68)

- `tests/test_gui_boxes.py` — 3 new tests only (production diff was already
  complete after Task 1, as the plan anticipated).

## Tests (8 new, all in tests/test_gui_boxes.py, all @pytest.mark.gui)

Task 1 (5):
- `test_set_content_calls_prepare_geometry_change_before_pixmap_mutation_empty_text`
  — THE regression gate (empty-text path): instance-level recorder proves
  prepareGeometryChange fires EXACTLY once, BEFORE `_pixmap` becomes None.
  RED pre-fix (recorder saw 0 calls).
- `test_set_content_calls_prepare_geometry_change_before_pixmap_mutation_rendered`
  — gate for both render paths in one contract (unrotated + rotated
  `TextStyle(rotation_deg=15.0)`): recorder fires before each new `_pixmap`
  install. RED pre-fix on both legs.
- `test_group_delete_clears_group_move_and_moving_box_holders` — H2, real
  Delete key; asserts all four holders clean + weakref alive-until-flush,
  dead-after (RED pre-fix: `_group_move` still held all 3 retired wrappers).
- `test_remove_box_clears_group_move_and_moving_box_holders` — H2, direct
  `_remove_box` call; same four-holder + weakref contracts (RED pre-fix).
- `test_box_layer_lifecycle_clean_sweep_no_stale_refs` — styled DETECTED box,
  overlay render, post-insertion style-commit re-render, real Delete,
  processEvents: graveyard `== []`, `box_count() == 0`, every scene wrapper
  `Shiboken.isValid`. GREEN pre-fix by design (documented in docstring); no
  paint after manual C++ teardown anywhere.

Task 2 (3):
- `test_group_delete_routes_through_choke_point` — site 2 pin: spy fires
  exactly once with exactly the 2 selected items; wrappers graveyard-held
  immediately after.
- `test_remove_box_routes_through_choke_point` — site 3 pin (Delete key → one
  call, `[item]`, graveyard membership) + site 1 pin (set_boxes rebuild → one
  call).
- `test_styled_box_delete_undo_roundtrip_graveyard_contract` —
  render → post-insertion style-commit re-render (the bbox-drift
  precondition) → real Delete → weakref ALIVE through the flush, DEAD +
  graveyard drained after processEvents → ONE undo restores the box with
  committed style (`#ff0000`) and recognized text (スタイル) intact.

## Verification evidence

- RED (pre-production, plan verify step): 2 gate tests + 2 H2 tests failed
  (gates: recorder saw 0 calls; H2: `_group_move` still held retired
  wrappers); lifecycle sweep PASSED pre-fix exactly as the plan documents.
- Contract specificity (plan verify step): scratch worktree at HEAD with ONLY
  the box_item.py line reverted → both gate tests fail again (0 calls);
  choke point alone does not satisfy them. Worktree removed afterwards.
- File run: tests/test_gui_boxes.py 240 passed (235 → 240, +5 then +3);
  `grep -c '^def test_'` grew by exactly 8.
- Sibling sweep: test_gui_paste_freeze_repro.py + test_gui_textbox_overlay_fixes.py
  + test_gui_sfx_editing.py + test_gui_stamp_drop.py = 127 passed.
- Suite safety audit: `git diff` scan shows NO new QTimer/singleShot/
  time.sleep/QTest.qWait in production code or tests; no test paints after
  manual C++ teardown; no native modal loops (no QDrag.exec / native dialogs).

## Full-suite result

`pytest -q` (pinned interpreter): **1565 collected = 1557 baseline + 8 new;
1564 passed, 1 failed** in 332 s.

- Failure: `tests/test_gui_ocr_grab.py::test_box_text_copy_handler_empty_rules`
  with `Unable to obtain clipboard` / `Retrying to obtain clipboard` Qt
  warnings — the known clipboard COM (OpenClipboard contention) flake
  category from the standing ledger rule.
- Triage per ledger rule (file re-run at post-change HEAD): the file run
  failed on a DIFFERENT clipboard test of the same file
  (`test_canvas_copy_text_requested_wired_to_handler`, OleSetClipboard COM
  error 0x800401d0 OpenClipboard Failed) — the run-to-run victim rotation is
  the contention signature. The single test passes in isolation (1 passed,
  1.51 s) and passed inside the full-suite run itself. Control experiment:
  the same file run at BASELINE ed2a815 (no production changes) fails WORSE —
  2 failures including the same `test_canvas_copy_text_requested_wired_to_handler`.
  Standalone Qt clipboard write probe + paste-freeze tests pass → machine-wide
  clipboard healthy; the file's own in-process clipboard churn is the
  contention source. Conclusion: pre-existing environmental flake, NOT a
  regression. Nothing weakened, skipped, or loosened. (Same baseline-control
  method as 260907-sni's flake triage.)

## Deviations / notes for the orchestrator

- No production or test behavior deviates from the PLAN. The only textual
  deltas: (a) `_box_items` membership drop folded into the choke point (see
  Task 1 note), (b) test file run had one mid-work fix — the two gate tests
  originally had no `qtbot` fixture and hard-aborted the process (Qt touched
  without a QApplication); they now take `qtbot` like every other Qt-touching
  test in the file. Caught at first RED run.
- Test-side H2 initial failures (wrappers not dying post-flush) were fixed by
  following the 07-06 pattern exactly: drop ALL local refs (`del items, it`)
  before `processEvents()` — production was correct.
- Docs artifacts (PLAN/SUMMARY/STATE) NOT committed — orchestrator owns them.
- Repo left clean: only the pre-existing untracked files
  (.planning/ui-reviews/, AGENTS.md, start.bat); no stray logs or worktrees.
