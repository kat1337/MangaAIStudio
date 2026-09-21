# Quick Task 260921-km2 — Research: native scene-paint crash after box deletion

**Verdict up front:** not a Qt 6.10.1 regression and not a graveyard regression. The
app violates Qt's `boundingRect` change contract in `TypesetOverlayItem.set_content`
(pixmap mutation without `prepareGeometryChange()`), so the scene's BSP index keeps
stale raw `QGraphicsItem*` leaf entries whose rects no longer cover the item. When a
box is later deleted and the graveyard releases the wrapper, Shiboken frees the C++
item but the stale BSP entry survives — every later BSP consumer (queued paint,
mouse hover / under-mouse discovery) dereferences the dangling pointer. Fix is
code-side, small, and testable without native crashes.

## 1. Root-cause hypotheses (ranked)

**H1 — stale BSP leaf entry from bbox drift without `prepareGeometryChange()` (MOST PROBABLE, explains all 3 crashes).**

- `TypesetOverlayItem.boundingRect` (box_item.py:660-680) derives from `self._pixmap`
  (+ rotation). `set_content` replaces `_pixmap` at **three sites — box_item.py:738
  (empty-text early return), :827 (unrotated), :954 (rotated)** — and calls `update()`
  (:743/:843/:963) but **never `prepareGeometryChange()`**. The two-pass MEASURED
  render (260826-09m) means the bbox can move arbitrarily on any text/style change.
  Qt's contract: *"If the bounding rectangle of the item changes, you must call
  prepareGeometryChange() before the change occurs."*
- Qt 6.10 index internals (verified from qtbase 6.10 source): the BSP index inserts
  items under `sceneEffectiveBoundingRect()`; `prepareGeometryChange` is the ONLY hook
  that re-syncs it (`prepareBoundingRectChange` → index `removeItem` + move to
  unindexed). `QGraphicsSceneBspTree::removeItem(item, rect)` purges only the leaves
  under the **current** rect. If the bbox drifted silently, the rect passed at removal
  ≠ the rect recorded at insert → the leaf entry is **not removed** and the pointer
  never lands in `removedItems` (so `purgeRemovedItems()` can't clean it either).
- Deletion matters because that is the only moment the C++ object is freed. Wrapper
  release (`_release_graveyard`, canvas.py:2659-2679) is exactly that moment:
  `held=5 → crash 12 ms later` (09-11) and `held=10 → crash 27 s later` (09-21) show
  the release timing is irrelevant — a *persistent* dangling pointer, not a flush
  race. The graveyard is firing correctly; it cannot see the Qt-side index state.
- Consumption paths match the three signatures exactly:
  - 09-21 / 09-11: identical AV `+0x3C22B3` in `drawItems+0x43F` → Qt 6.10
    `QGraphicsScenePrivate::drawItems` first calls
    `index->estimateTopLevelItems(exposedSceneRect)` → `purgeRemovedItems()` +
    `bsp.items(rect)` → stale leaf → `drawSubtreeRecursive` derefs the freed item
    (read at small offsets 0x90/0x98 = freed/zeroed block + field offset).
  - 09-18 SIGABRT inside `canvas.py:1820` = `super().mouseMoveEvent` → native
    mouse/hover dispatch runs `items(point)` through the same BSP → stale entry →
    virtual call on a freed (or mid-`~BoxItem` base-vtable) object → pure-virtual
    abort. The Python frame is just the captured caller.
- Session correlation supports it: crash sessions are exactly the heavy
  re-render sessions (09-11 = gradient/pattern fills quick task day; 09-18 = stamp
  library day — stamp/paste create styled boxes whose first post-insert
  `set_content` re-render drifts the bbox; repeated `graveyard_release held=6..11`
  rebuilds accumulate stale entries).

**H2 — Python-side holder dangling (`_group_move`/`_moving_box` after group delete).**
Group delete (canvas.py:2411-2427) clears `_selection_order`/`_primary_box` but NOT
`_group_move`/`_moving_box` (only `set_boxes` clears them, :2723). A later
mouseMove/release iterating retired wrappers raises Python `RuntimeError`, not a
native AV. Not the crash — but a real latent bug; include in hardening.

**H3 — upstream Qt 6.10.1 `drawItems` defect. REJECTED as primary.** 6.10.2 release
notes contain zero graphicsview fixes; 6.10.3 contains only QTBUG-67819 (touch-event
propagation, unrelated). The crash reproduces the long-documented removeItem/BSP
stale-pointer pattern reported for years (qt-forum topic 71316,
stackoverflow.com/questions/38458830, QTBUG-18021-era reports — same
drawItems/BSP stacks). See §4.

**H4 — 07-06 flush-race regression (pending UpdateRequest paints freed overlay).**
REJECTED: that window is closed by the graveyard + `Shiboken.isValid` paint guard,
the breadcrumbs prove correct retirement, and the AV offsets sit in index traversal,
not Python overlay paint.

**H5 — Python holders (selection order, primary box, inline editor).** REJECTED for
native crashes: stale Python wrappers raise, they don't AV; all are cleared/committed
at the removal sites (ke1 guard at canvas.py:3013-3032).

## 2. Fix + hardening design

**Root fix (load-bearing):** in `TypesetOverlayItem.set_content`
(box_item.py:711), call `self.prepareGeometryChange()` **first**, before any state
mutation — one call at function top covers all three `_pixmap` mutation sites
(738 empty / 827 unrotated / 954 rotated via `_render_rotated`). No-op when the item
has no scene yet (constructor-time), so creation paths are unaffected. The class is
then closed-form: `boundingRect` depends only on `_pixmap` (only `set_content`
mutates it) and `rotation()` (both rotation paths already call
`prepareGeometryChange` at box_item.py:1564/:1578).

**Invariant to document:** *any mutation that can change `boundingRect()` must be
preceded by `prepareGeometryChange()` on the same item.* A silent-bbox-drift audit of
the box layer finds `set_content` as the only uncovered site (`setRect` on
QGraphicsRectItem is Qt-handled; handles/badge are `ItemIgnoresTransformations`
children outside the BSP; repositioning is setPos-only by the RC-1 rule).

**Hardening of the removal seam (safe by construction):**
- Add one canvas choke point, e.g. `_detach_and_retire(items)`, and route **all
  three removal sites** through it: `set_boxes` rebuild (canvas.py:2715-2719),
  group-delete branch (2411-2427), `_remove_box` (3696-3704). Body, in order:
  1. `item.prepareGeometryChange()` **while still in the scene** (forces
     `prepareBoundingRectChange` re-entry under the rect Qt actually recorded — a
     belt-and-suspenders re-sync for any future drift; no-op after removal, so
     ordering matters);
  2. `self._scene.removeItem(item)`;
  3. strip canvas holders that reference the removed items (`_selection_order`,
     `_primary_box`, and now also `_group_move`/`_moving_box` — closes H2);
  4. `self._retire_boxes(items)` (existing graveyard, unchanged semantics).
- Keep the existing `Shiboken.isValid` guard in `TypesetOverlayItem.paint` (:691) as
  defense-in-depth. Note honestly: `BoxItem`/children paint natively in C++ — Python
  guards cannot protect a freed C++ vtable, so prevention (the root fix) is the only
  real defense.
- Do NOT switch the scene to `NoIndex` (perf regression + masks, doesn't fix); do NOT
  touch graveyard timing (locked decision: no timing mitigations).

**Light instrumentation:** breadcrumbs already exist (`delete_key`,
`graveyard_release`). Optionally log `len(items)` at retire with item count only —
no per-frame tracing.

## 3. Test strategy (no native crashes in the suite)

1. **Mechanism contract (RED-GREEN, the regression gate):** a test subclass of
   `TypesetOverlayItem` records `prepareGeometryChange` calls; assert `set_content`
   invokes it BEFORE `_pixmap` changes — for the empty-text path AND the render path.
   Deterministic, pure Python, fails on current code.
2. **Graveyard lifetime contract across ALL removal sites:** extend the 07-06
   weakref pattern (alive immediately after removal, dead after `processEvents`,
   graveyard drained) to cover group-delete and a stamp/paste-created styled box
   (create → restyle → delete → undo), pinning that every site routes through the
   choke point. These tests could NOT catch this crash (wrapper lifetime was always
   correct) — keep them, but rely on test 1 for this defect.
3. **Holder-hygiene invariant:** populate `_group_move`/`_moving_box`, delete the
   moved boxes, assert the holders no longer reference retired wrappers (state
   assertions, no event-loop interaction).
4. **Clean-lifecycle sweep:** seed → style-commit → delete → `processEvents` →
   assert `canvas._box_graveyard == []` and every `canvas._scene.items()` wrapper is
   `Shiboken.isValid`. (Never probe by painting after manual teardown — that is the
   forbidden deliberate-crash shape.)
5. Full existing suite must stay green; no sleeps/timing assertions; no test drops
   scene refs mid-flight (the known bare-scene GC UAF from deferred-items.md stays
   out of scope).

## 4. Qt upstream verdict

**Not an upstream regression; upgrade out of scope.** The mechanism is Qt's
documented, years-old contract: `boundingRect` changes without
`prepareGeometryChange()` leave the BSP index stale (same crash signature reported in
qt-forum topic 71316 / QTBUG-18021 lineage and SO 38458830, across Qt 5–6).
Checked 6.10.2 and 6.10.3 release notes (qt/qtreleasenotes): **zero graphicsview
fixes** (6.10.3's only graphicsview item is QTBUG-67819, touch propagation).
PySide6 6.10.1 stays; the code-side fix above is required and sufficient.
Qt source refs (6.10 branch): `QGraphicsSceneBspTree::removeItem` (rect-based leaf
removal, `qgraphicsscene_bsp.cpp`), `QGraphicsSceneBspTreeIndexPrivate::removeItem`
/ `purgeRemovedItems` / `prepareBoundingRectChange`
(`qgraphicsscenebsptreeindex.cpp`), `removeItemHelper`
(`qgraphicsscene.cpp:548`), `QGraphicsItem::prepareGeometryChange`
(`qgraphicsitem.cpp:7460`).

## 5. Risks / gotchas for the planner

- Ordering is load-bearing: `prepareGeometryChange` only re-syncs the index while the
  item is still in a scene; after `removeItem` it's a no-op.
- Do not double-guard BoxItem rect paths (`setRect` already handles its own
  prepareGeometryChange internally) — only the choke point call is additive.
- `set_content` is hot on style commits but cold per-mousemove (RC-1 discipline):
  `prepareGeometryChange` marks dirty + schedules an index timer; acceptable, and it
  already happens on every legitimate geometry change elsewhere.
- The overlay's rotation paths (:1564/:1578) must keep their existing
  `prepareGeometryChange` calls — the fix at `set_content` top does not cover
  `preview_rotation`/`clear_preview_rotation`.
- Expect BOTH AV signatures and the SIGABRT to disappear together (same dangling
  pointer, three consumers). A future crash at a *different* offset means a new
  defect — read `mas-*.dmp`, don't assume recurrence.
- Graveyard weakref tests will keep passing with this bug present — do not treat
  them as the regression gate for this fix; test 1 (prepareGeometryChange contract) is.
- `create_stamp_box`/`_paste_boxes` clones render their first overlay inside
  `BoxItem.__init__` (pre-addItem, so no drift yet); any post-insertion re-render
  now goes through the fixed `set_content` — no extra work needed there.
- Optional future follow-up (out of scope): report the rect-based
  `bsp.removeItem` fragility upstream; and consider a `RuntimeError` guard audit on
  `_group_move` consumers once H2 is fixed.

## RESEARCH COMPLETE
