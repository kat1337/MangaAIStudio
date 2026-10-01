# Quick Task 261001-gz8: Brush cannot paint over areas where an autodetected mask was previously erased with the eraser tool - Context

**Gathered:** 2026-10-01
**Status:** Ready for planning (decisions locked by discretion — clarify timed out; flagged for user ratification before executor dispatch)

<domain>
## Task Boundary

After autodetect produces a mask, erasing it with the E tool and then painting
with the B tool over the same area fails: the brush stroke shows during the
drag (live composite feedback) but vanishes on release (stroke-commit
recompose). Fix so manual brush strokes always render/inpaint over previously
erased areas.

Root cause (pinned by orchestrator, verified in tree): the composite formula
at `gui/canvas.py:780` is `composite = (manual_bin | auto_bin) & ~erase_bin` —
the erase ledger subtracts from ALL planes, including fresh manual strokes.
This violates the planes' own documented contract D-01 in
`core/mask_planes.py:6` ("hand strokes always inpaint — the manual plane is
unconditional").

</domain>

<decisions>
## Implementation Decisions

### Fix semantics (user clarify timed out — discretion, ratify before execute)
- **Manual strokes always win (honors D-01).** Composite becomes
  `manual_bin | (auto_bin & ~erase_bin)` — the erase ledger gates ONLY the
  auto/detected plane.
- Erase strokes become destructive on the manual plane: the erase stroke
  dual-writes BOTH (a) a `CompositionMode_Clear` clear on `_mask_manual` and
  (b) the existing red ledger mark on `_mask_erase`. This preserves the
  eraser's ability to remove hand strokes once the ledger no longer
  subtracts from manual.
- Rejected alternative (B, brush clears ledger under stroke): resurrects
  erased DETECTED content under every repaint — wrong surprise semantics.
- Rejected alternative (C, stroke-order replay): heavier history, no
  user-visible payoff over A.

### Undo/history (discretion)
- Keep per-stroke MASK undo, zero snapshot-format change:
  `MaskPlanesSnapshot` already packs manual+erase+auto, so an erase stroke
  that mutates two planes snapshots/restores both atomically.

### Old .mas saves (discretion)
- Accept the semantic change, release-note it; NO migration code. Rationale:
  the only old-save regression is manual pixels that were invisible-under-
  ledger while present in the packed manual plane (erased-over hand strokes);
  they may re-show until re-erased. Edge case, single-user app.

### Regression coverage (discretion)
- Pin all three paint tools (Brush, Rectangle, Lasso) repainting over an
  erased area — they share the dual-write commit path
  (`_dual_write_stroke`, `_end_paint` rect/lasso branches).

### Claude's Discretion
All four above were auto-selected from the recommended options after the
gray-area clarify timed out; the user was unavailable. They follow the
codebase's own documented contract (D-01) and the minimal-change principle.
Re-ask for ratification before dispatching the executor; any user override
amends this file first.

</decisions>

<specifics>
## Specific Ideas

- Live-stroke feedback paints `self._mask` directly (why the stroke visibly
  appears mid-drag), then `_end_paint` calls `recompose_mask()` which applies
  the ledger subtraction (why it vanishes on release). The fix must keep the
  live path and the commit path agreeing.
- Erase entry points that must dual-write manual-clear + ledger mark:
  `_dual_write_stroke` (brush/eraser/Shift+brush), `_end_paint` RECTANGLE and
  LASSO branches (Shift+rect/lasso erase), `_begin_paint` click-dot path.
- Per-plane bin cache invalidation must now drop BOTH plane keys on an erase
  stroke (manual changed too), not just "erase".

</specifics>

<canonical_refs>
## Canonical References

- `core/mask_planes.py` module docstring — D-01/D-02/D-07/D-08 plane
  contracts; the `composite = (manual | auto) & ~erase` original design.
- `gui/canvas.py:737-782` `recompose_mask`; `gui/canvas.py:1908-1928`
  `_active_stroke_plane` / `_dual_write_stroke`; `gui/canvas.py:2182-2222`
  `_end_paint`.
- `.planning/STATE.md` quick-task ledger (suite baseline: 1628 collected).

</canonical_refs>
