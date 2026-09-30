# Quick Task 260929-ur9: Full-resolution live previews — Sharpen full-res live (cached compose); Denoise 1:1 drag-pan loupe (async worker) - Context

**Gathered:** 2026-09-29
**Status:** Ready for planning (benchmarks already measured this session — no research phase)

<domain>
## Task Boundary

Upgrade the live previews of the two edit-category dialogs in
`manga_ai_studio/gui/` so users can actually judge the result:

1. **Sharpen dialog** — preview renders the WHOLE page at FULL resolution,
   live: cached blur+edge-mask makes Amount/Threshold drags ~57 ms and
   Radius/preset changes ~120 ms (measured, this host, 1600×2560). The
   "Preview shown at reduced resolution" note goes away — it is no longer
   true.
2. **Denoise dialog** — the preview pane becomes a **1:1 loupe**: it shows a
   native-resolution crop of the page (region = pane viewport size), the user
   **drags the image around** to move the visible region, renders run on a
   worker thread (never block the GUI), latest-wins coalescing, debounced.
   No whole-page render button (explicitly out of scope).

Measured basis (this session, pinned interpreter, 1600×2560 page):
fastNlMeans 640² crop = 315 ms colored / 133 ms gray; full page = 2920/1474 ms
→ full-page full-res Denoise preview is NOT viable live; crop+loupe is.
sharpen_page full page = 185 ms; cached compose-only = 57 ms; blur+mask
rebuild ≈ 45 ms.

</domain>

<decisions>
## Implementation Decisions

### D-1: Sharpen preview = full-res, live (locked)
- Preview composes the ENTIRE page at native resolution. Cache the
  radius/edge-dependent stage (Gaussian blur + Scharr edge mask) so
  Amount/Threshold changes recompose without recomputing them (~57 ms);
  Radius/preset changes rebuild the cache (~120 ms total).
- The downscaled-preview path and the "reduced resolution" helper note are
  removed for Sharpen. Debounce may tighten (≈100 ms) given the headroom.
- Cache lives dialog-side across renders, validated against the base image
  (shape + id or equivalent); it is a pure memo — core `sharpen_page` math
  unchanged in behavior (byte-identical outputs, cached or not; a test must
  pin this).

### D-2: Denoise preview = 1:1 drag-pan loupe, same layout (locked)
- The preview pane keeps its current place/size in the dialog, but renders a
  NATIVE-RESOLUTION crop of the page (crop dimensions = the pane's viewport
  size in page pixels; letterbox/center if the pane exceeds page bounds).
- Navigation = **drag the image**: mouse press + move pans the visible
  region (clamped to page bounds); each settled position fires one async
  re-render. Initial region = center of the page.
- Renders are asynchronous: QThreadPool worker per job (house law: no Qt
  objects in the worker body — fastNlMeans is numpy/PIL), latest-wins
  coalescing (drop stale jobs), debounced (~300 ms) so a drag settles before
  rendering; the delivered frame reaches `preview_callback` on the GUI
  thread.
- NO whole-page render button (user declined). Whole-page verification stays
  apply-then-Ctrl+Z.
- Helper note updated: e.g. "1:1 — drag to pan" (the "reduced resolution"
  claim is no longer true here either).

### D-3: Unchanged contracts (locked by precedent)
- `preview_callback` signature/consumption unchanged (dialogs still deliver
  composed frames; canvas seam untouched). `result_values` carriers unchanged.
- Both dialogs keep: dark `_DIALOG_QSS` verbatim, theme-contract pins,
  finished-stops-timer, pure-collector discipline (no canvas attr), no
  `exec()` in tests.
- Sharpen keeps its parameter surface and positional splat contract exactly
  (no core-op signature change beyond an optional cache argument if the
  planner chooses dialog-owned caching vs core-optional-cache — either is
  acceptable, pick one and pin it with a byte-identity test).

</decisions>

<specifics>
## Specific Ideas

- Measured table to carry into the plan (medians, pinned interpreter,
  1600×2560 synthetic page, this host): Denoise crop 640² colored 315.2 ms /
  gray 132.7 ms; 800² colored 347.9 ms; full-page colored 2919.9 / gray
  1473.8 ms. sharpen_page full page 185.1 ms; crop 640² 18.8 ms; cached
  compose-only 57.5 ms; blur+mask rebuild 11.6 ms (blur) + Sobel/mask ≈ 34 ms.
- Sharpen cache key = (radius_x10, edge_choice) + base identity; the
  Amount/Threshold-only drag path must skip blur+mask+gate recompute where
  gate depends on threshold — note the gate DOES depend on threshold, so the
  cached stage is blur+mask only; gate+compose (~57 ms) always rerun.
- Denoise loupe pan math: region origin = clamp(center − pane/2) on each
  axis; drag delta moves origin; letterbox when pane dim > page dim.
- Worker: one QThreadPool global instance is fine; job = (gen counter, crop
  origin, params snapshot); on completion only the newest gen delivers.
- Existing anchors: `gui/denoise_dialog.py` (_PREVIEW_LONG_EDGE 800,
  _PREVIEW_DEBOUNCE_MS 300, _downscale, _render_preview_now,
  finished-stops-timer), `gui/sharpen_dialog.py` (same skeleton),
  `gui/worker_thread.py` (Worker conventions), canvas preview seam
  `set_image_from_numpy_preview` (unchanged consumer side).

</specifics>

<canonical_refs>
## Canonical References

- This session's benchmark script + numbers (scratch, ephemeral — numbers
  recorded above in Task Boundary; script itself lives in the Hermes scratch
  dir and may be pruned).
- `.planning/quick/260927-gde-…/260927-gde-RESEARCH.md` §1 (fastNlMeans cost
  model), PLAN/§3 (preview design being superseded), `.planning/STATE.md`
  house decisions.

</canonical_refs>
