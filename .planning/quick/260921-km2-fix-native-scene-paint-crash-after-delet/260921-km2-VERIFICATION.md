---
id: 260921-km2
kind: verification
verified: 2026-09-21
verifier: gsd-verifier (subagent)
commits_under_verification:
  - 54f2c24 feat(quick-260921-km2): prepareGeometryChange contract in set_content + _detach_and_retire choke point (group-move holder hygiene)
  - 9063d68 test(quick-260921-km2): pin removal-seam choke-point routing + styled-box graveyard lifetime contracts
diff_base: ed2a815
interpreter: C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe
status: passed
---

# 260921-km2 VERIFICATION

All five must_haves verified against the codebase and by live execution on the
pinned interpreter. Both full-suite failures were triaged with a baseline
control (same method as 260907-sni): both reproduce at base ed2a815 / are
environmental — neither is a regression of the commits under verification.

## Must-have 1 — Root fix in `TypesetOverlayItem.set_content` — VERIFIED

- `manga_ai_studio/gui/box_item.py`: `set_content` opens with
  `self.prepareGeometryChange()` as the FIRST statement (line 745), placed
  BEFORE the `if not text:` early return (:746) — i.e. before all three
  `_pixmap` mutation sites (empty :749 / unrotated :838 / rotated :965 via
  `_render_rotated`). Read directly in the working tree and in
  `git diff ed2a815..HEAD -- manga_ai_studio/gui/box_item.py` (one comment
  block + one call, nothing else).
- The rotation paths keep their own pre-existing `prepareGeometryChange`
  calls (box_item.py :1575/:1589 post-change) — untouched, as required.
- Diff touches exactly 3 files: box_item.py, canvas.py, tests/test_gui_boxes.py.

## Must-have 2 — `_detach_and_retire` choke point + routing — VERIFIED

- `EditorCanvas._detach_and_retire(self, items)` exists at canvas.py:2681,
  next to the graveyard, body in the plan's load-bearing order:
  1. `item.prepareGeometryChange()` per item guarded by
     `item.scene() is not None` (in-scene only),
  2. `self._scene.removeItem(item)` + `_box_items` membership drop,
  3. strips `_selection_order` / `_primary_box` / `_group_move` /
     `_moving_box` of the removed items,
  4. `self._retire_boxes(items)` (graveyard call; `_retire_boxes` /
     `_release_graveyard` semantics unchanged in the diff).
  (The `_box_items` membership drop folded into step 2 is a documented,
  behavior-preserving delta — see SUMMARY executor note; the former inline
  loops did it at every site, so moving it into the choke point is required
  for parity.)
- ALL 3 removal sites routed (grep + diff verified):
  - group-delete branch → `self._detach_and_retire(selected_items)` (:2420),
  - set_boxes rebuild → `removed = self._box_items; self._box_items = [];
    self._detach_and_retire(removed)` (:2761-2763), with the wholesale
    holder resets and `_flush_pending_nudge()` position preserved after it,
  - `_remove_box` → `self._detach_and_retire([item])` (:3749).
- `_clear_crop_dim` NOT routed: its `removeItem` loop (canvas.py:2341) still
  stands alone (crop dim-overlay QGraphicsRectItems, per plan scope note).
- Remaining `removeItem` sites in production: :2341 (`_clear_crop_dim`) and
  :2710 (inside the choke point) — nothing else.
- Holder strip covers all four holders (read in the method body): the H2 gap
  (group-delete leaving `_group_move`/`_moving_box` populated; set_boxes
  never clearing `_moving_box`) is closed at every removal site.

## Must-have 3 — 8 new tests exist and pass — VERIFIED

- `tests/test_gui_boxes.py` gained exactly 8 `^def test_` functions vs base
  (grep over `git diff ed2a815..HEAD`):
  1. `test_set_content_calls_prepare_geometry_change_before_pixmap_mutation_empty_text`
  2. `test_set_content_calls_prepare_geometry_change_before_pixmap_mutation_rendered`
  3. `test_group_delete_clears_group_move_and_moving_box_holders`
  4. `test_remove_box_clears_group_move_and_moving_box_holders`
  5. `test_box_layer_lifecycle_clean_sweep_no_stale_refs`
  6. `test_group_delete_routes_through_choke_point`
  7. `test_remove_box_routes_through_choke_point`
  8. `test_styled_box_delete_undo_roundtrip_graveyard_contract`
- Live run (pinned interpreter 3.14.2): `pytest tests/test_gui_boxes.py -k
  "prepare_geometry_change_before_pixmap_mutation or
  clears_group_move_and_moving_box_holders or lifecycle_clean_sweep or
  routes_through_choke_point or roundtrip_graveyard_contract"` →
  **8 passed, 235 deselected in 3.21s**.
- Contract specificity (plan verify step, reproduced): scratch worktree at
  9063d68 with ONLY box_item.py reverted to ed2a815 → both gate tests FAIL
  (2 failed in 1.73s); the choke point alone does not satisfy them. The gate
  asserts call-ORDER, not mere invocation: the instance-level recorder
  captures `item._pixmap` at each `prepareGeometryChange` call and the
  assertions require the recorded `_pixmap` to be the PRE-mutation value
  (`calls[0] is not None` on the empty-text path). Worktrees removed
  afterwards; repo left clean.

## Must-have 4 — Suite ledger: 1565 collected, re-run live — VERIFIED (2 environmental failures triaged to base)

- Full suite re-run by this verifier on the pinned interpreter:
  `pytest -q` → **1565 collected: 1563 passed, 2 failed in 188s**.
  Collected count matches the ledger exactly (1557 baseline + 8 new).
- Failure 1: `tests/test_gui_ocr_grab.py::test_canvas_copy_text_requested_wired_to_handler`
  — `OleSetClipboard ... COM error 0x800401d0 OpenClipboard Failed` — the
  KNOWN clipboard COM flake category from the standing ledger rule.
  Triage: file-alone re-run → `33 passed in 3.99s` (green in isolation).
  Isolation pass = environmental flake per the ledger rule.
- Failure 2: `tests/test_gui_boxes.py::test_no_ghost_after_undo_and_scroll`
  — pre-existing test (present at base ed2a815, not touched by this diff).
  Fails on the pixel SANITY assertion "stroke should be visible"
  (`green()=206`, QColor 0.937/0.808/0.698) — a viewport-grab pixel probe.
  Triage with a baseline control worktree at **ed2a815 (no production
  changes)**: the test FAILS IDENTICALLY at base (same assertion, byte-identical
  pixel values 0.937255/0.807843/0.698039). It fails deterministically at
  HEAD (4/4 runs incl. 3 isolated runs, 0.6-1.9s) AND at base → a
  machine/display-state environmental failure (viewport pixel-grab), NOT a
  regression of 54f2c24/9063d68. It is this ledger's "load-sensitive
  viewport test" category; today it is machine-state-sensitive rather than
  load-sensitive (fails alone, passed inside the full-suite run), which is
  the same environmental class, and the baseline control is conclusive:
  the commits under verification cannot have caused a failure that exists
  at their diff base. A new test paired with it in the same run passes.
  → No gap attributable to this task; flagged for a future housekeeping pass
  (the test's DWM/display-scaling sensitivity predates this task).

## Must-have 5 — Constraint audit — VERIFIED

- **No timing constructs**: `git diff ed2a815..HEAD` scanned for
  `QTimer` / `singleShot` / `time.sleep` / `qWait` / `.wait(` — zero
  additions in production code or tests (grep exit 1 = no match).
- **No test can hang or crash natively**: the 2 gate tests are sceneless
  instance-level recorders (pure-Python call-order probes, cannot touch the
  BSP index); the lifetime tests assert state only (`weakref` alive/dead,
  `_box_graveyard == []`, `Shiboken.isValid` over `scene.items()`) with the
  established 07-06 `processEvents()` drain pattern; no paint after manual
  C++ teardown anywhere in the 8 new tests. Observed: every new-test run
  completed in ≤ 3.3s, no hangs.
- **PySide6 not upgraded**: pinned interpreter reports PySide6 6.10.1
  (unchanged); no dependency files in the diff.
- **main_window.py untouched**: diff touches exactly box_item.py, canvas.py,
  tests/test_gui_boxes.py.
- Repo hygiene: worktrees used for triage were removed; `git status` shows
  only the pre-existing untracked files plus this task's uncommitted docs.

## Verdict

**PASSED.** The root fix, choke point, routing, holder strip, and test
battery all match the PLAN's must_haves against the actual code; the full
suite re-run confirms the 1565 ledger with both failures proven
environmental/pre-existing via isolation runs and an ed2a815 baseline
control. No timing mitigations, no scope creep, no native-crash-capable
tests.

## VERIFICATION COMPLETE
