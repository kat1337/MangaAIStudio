# Quick Task 260921-km2 — Code Review

**Scope:** commits 54f2c24 + 9063d68 vs base ed2a815 — `box_item.py` (+11), `canvas.py` (+65/−10), `tests/test_gui_boxes.py` (+336, 8 tests).
**Verdict: APPROVE (advisory).** The diff matches the PLAN/RESEARCH intent line for line; the root-cause fix is correctly placed; the choke-point ordering is correct; all findings below are minor/advisory — none block.

## What was verified

- Read the full diff plus surrounding code: `TypesetOverlayItem.set_content` (all three `_pixmap` mutation sites now at :749/:838/:965 — exactly the sites RESEARCH pinned), `boundingRect`, `paint`, both rotation paths (:1575/:1589 keep their own `prepareGeometryChange`), `_retire_boxes`/`_release_graveyard`, `_refresh_primary_box`, all `_group_move`/`_moving_box` read/write sites, and all remaining `removeItem` call sites in `manga_ai_studio/`.
- Ran the 8 new tests on the pinned interpreter (3.14.2): **8 passed in 3.4s**; full `tests/test_gui_boxes.py`: **243 passed in 38.7s**; plan's sibling sweep (paste-freeze / overlay-fixes / sfx-editing / stamp-drop): **127 passed in 10.6s**. No hangs, no native crashes, no new sleeps/waits anywhere in the diff.

## Findings

### F1 (low) — `prepareGeometryChange` while in-scene is called on a fully-rendered item; scene-wide invalidation is inherent, not a bug
The choke point's `item.prepareGeometryChange()` runs on items whose `boundingRect` is (post root-fix) already correct, so Qt marks the old rect dirty and re-indexes — harmless here because `_retire_boxes` immediately schedules the deferred release and the rect is stale-by-one-flush only. Correct as written; noting it so a future refactor doesn't hoist the call after `removeItem` (where it is a documented no-op) or drop the `item.scene() is not None` guard. **No action.**

### F2 (low) — `_remove_box` double-clears `_selection_order`/`_primary_box` (harmless, but worth a sentence)
`_detach_and_retire` strips `_selection_order`/`_primary_box`/`_group_move`/`_moving_box`; the group-delete branch then re-clears `_selection_order`/`_primary_box`, and `set_boxes` re-clears `_selection_order`/`_primary_box`/`_group_move` right after the choke point already did. `_remove_box` also calls `_refresh_primary_box()` after the choke point — at that point `_primary_box` is already `None` (or a survivor whose `isSelected()` Qt has already flipped to `False` via `removeItem`), so the promotion path survives intact: promotion now comes from the `isSelected()` scan of `_box_items` rather than from `_selection_order` (which the choke point just filtered). Traced all three callers — semantics are unchanged pre/post refactor; the redundancy is belt-and-suspenders, not a conflict. **No action** (a one-line comment at the `set_boxes` resets saying "redundant with the choke-point strip, kept for local clarity" would prevent a future reader from 'fixing' either side).

### F3 (low) — `_moving_box` cleared unconditionally-for-retired-items only; a live move interrupted by delete is now safe
The `None if self._moving_box in items else self._moving_box` shape is identity-correct (`BoxItem` uses default `__eq__`/`__hash__`, verified — no identity/eq override anywhere in the module, so `in` checks are CPython identity under the hood at dict/list level semantics that matter here). The one residual risk: a group-delete delivered mid-drag (Delete pressed while `_moving_box` is active). Pre-fix that leaked the retired wrapper into `_moving_box`; post-fix the choke point nulls it, and :1801/:1862 read `_moving_box` only after the null check. The `:2481` guard (`self._moving_box is None`) also now sees the post-strip state. **No action** — this is the H2 fix working as designed; recorded so the ordering (strip BEFORE `_retire_boxes`) is understood as load-bearing for the weakref-alive assertions in the tests.

### F4 (low) — `test_group_delete_routes_through_choke_point` spy placement: the group-delete branch emits `boxes_modified` after the spy returns
The spy records `list(items_arg)` (a copy) before delegating, so the post-call `boxes_modified.emit(before)` mutation of the caller's list can't corrupt the recorded expectation. Good defensive shape — but the spy also **passes the caller's original list object** to `original(items_arg)`, so if a future caller mutates `selected_items` between the spy and `_retire_boxes`'s `extend`, the graveyard would hold a mutated view. Not reachable today (single-threaded, no mutation between). **No action.**

### F5 (info) — test `del items, it` idiom relies on the selection loop's leaked loop variable
`test_group_delete_clears_group_move_and_moving_box_holders` does `del items, it` where `it` is the leaked last-iteration binding of the `for it in items: it.setSelected(True)` loop. Correct today (CPython leaks comprehension-free for-loop variables at module scope), but fragile: if the seeding is ever refactored to a comprehension or helper function, the bare `del it` raises `NameError` — a confusing failure mode for a lifetime test. The sibling test (`test_styled_box_delete_undo_roundtrip_graveyard_contract`) avoids this by re-binding `item = items[0]` first. **Suggest** (non-blocking): use a dedicated `_refs = list(items); del _refs` shape in future tests.

### F6 (info) — comment line-number drift already present
The new comments cite `:738/:827/:954` for the `_pixmap` sites; after the insertion of the 11-line comment block itself, the sites are now at :749/:838/:965. The pre-change numbers are what RESEARCH pinned, and the comment block was inserted before them — self-consistent for a reviewer diffing against base, but the drift compounds with every future edit above. **Suggest** (non-blocking): drop line numbers from load-bearing comments at the next touch, or re-pin.

### F7 (info) — routing coverage is complete; `set_boxes`'s `_moving_box` gap is now closed incidentally
Verified: the only remaining `removeItem` in production code is `canvas.py:2341` (`_clear_crop_dim` — crop dim-overlay QGraphicsRectItems, correctly NOT routed, per the plan's scope note) and the choke point itself (:2710). All three box-removal sites route through the choke point. Notable side benefit the PLAN's key_links table flagged and the diff delivers: `set_boxes` never cleared `_moving_box` (its resets covered only `_selection_order`/`_primary_box`/`_group_move`); routing site 1 through the choke point closes that gap without touching the resets. No conflict — the choke point's strip is a no-op for already-clean holders, and `set_boxes` keeps its resets for the "clear everything" semantics.

### F8 (info) — no security surface
No new inputs, no trust boundaries, no serialization, no subprocess/network. The `logger.debug(f"box_retire: n={len(items)}")` breadcrumb logs a count only — no item contents or user text. Consistent with the plan's threat-model note (no ASVS L1 control engaged).

## Suite-safety audit (must not hang / must not natively crash)

- No `time.sleep`, `QTest.qWait`, `QTimer.singleShot` additions in the diff (grep-verified against both commits' test additions).
- No test paints after manual C++ teardown; all teardown-adjacent assertions are lifetime-state only (`weakref` alive/dead, `Shiboken.isValid` over `scene.items()`, `_box_graveyard == []`).
- The `QApplication.processEvents()`-drain pattern matches the established 07-06 weakref pattern; `singleShot(0)` timers resolve within one `processEvents()` — verified live by the full-file run above (38.7s, all green).
- The two contract tests use a sceneless item with an instance-level recorder — pure-Python call-order probe, cannot touch the BSP index.

## Verification commands (pinned interpreter)

```
python -m pytest tests/test_gui_boxes.py -q -k "prepare_geometry_change_before_pixmap_mutation or clears_group_move_and_moving_box_holders or lifecycle_clean_sweep or routes_through_choke_point or roundtrip_graveyard_contract"
  → 8 passed in 3.43s
python -m pytest tests/test_gui_boxes.py -q
  → 243 passed in 38.68s
python -m pytest tests/test_gui_paste_freeze_repro.py tests/test_gui_textbox_overlay_fixes.py tests/test_gui_sfx_editing.py tests/test_gui_stamp_drop.py -q
  → 127 passed in 10.62s
```

## REVIEW COMPLETE