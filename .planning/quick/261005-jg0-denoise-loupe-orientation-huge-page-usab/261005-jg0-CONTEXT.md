# Quick Task 261005-jg0: Denoise loupe orientation + huge-page usability (interactive minimap, pane zoom levels, resizable pane) - Context

**Gathered:** 2026-10-05
**Status:** Ready for planning (preview-cost numbers already measured this session)

<domain>
## Task Boundary

Usability fixes for the Denoise dialog's 1:1 loupe preview (shipped in
260929-ur9), targeting two user-reported problems:
1. **Disorientation** — the 480×360 keyhole gives no sense of where in the
   page you are.
2. **Huge pages** — pane size is fixed, so a 6000×6000 doujin scan shows only
   ~8% of the width at 1:1; navigation is painful.

Sharpen dialog is NOT in scope (it already shows the whole page live).

</domain>

<decisions>
## Implementation Decisions

### D-1: Interactive in-dialog minimap = THE locator (locked)
- A whole-page thumbnail inside the Denoise dialog (fit within ~200×280,
  aspect-preserving) with a rectangle marking the loupe's current region.
- INTERACTIVE, per user: clicking / dragging on the minimap recenters the
  loupe region there (same clamp + debounce + async render path as pane
  dragging). Minimap rect updates in sync no matter which control moved the
  region (pane drag, minimap click, zoom change).
- The minimap thumbnail is a plain downscale of the (unedited) base page —
  static content; only the rect moves. Cheap to build, no re-render.
- **Canvas locator deliberately EXCLUDED:** the Denoise dialog is modal
  (cloned from Curves, setModal + exec) — while open, the main window cannot
  receive mouse input, so a canvas-based locator is structurally unreachable
  without making the dialog modeless (a major change to the apply/cancel/gate
  flow). Future alternative if wanted: a separate modeless-loupe task.

### D-2: Pane zoom-out levels (locked)
- Zoom control on the pane: 100% (1:1, default) plus zoom-out steps
  (50%, 25%). Zoomed-out modes RENDER MORE PAGE PIXELS: region size =
  pane_size / zoom (e.g. 50% on an S pane renders 960×720 native pixels,
  displayed downscaled 2× to fit the pane).
- A small warning banner appears whenever zoom < 100%: e.g. "Zoomed out —
  larger renders may be slower" (user-approved copy direction), auto-hidden
  at 100%.
- Renders stay async/latest-wins/debounced exactly as shipped; zoom changes
  just change the region size and the display scale of the delivered crop.
- The delivered frame contract changes: frames are (pane_w, pane_h) DISPLAY
  frames (the crop scaled to pane at the current zoom), so the letterbox
  logic and preview_callback consumer keep working unchanged.

### D-3: Resizable pane via size presets (locked)
- Free-drag resize of the pane label is fiddly and untestable in a grid
  layout; instead a Pane-size control cycles/sets presets:
  S 480×360 (default) / M 720×540 / L 960×720. Pane resize recomputes the
  crop region (same center, clamped) and re-renders.
- Zoom and pane size COMPOSE: region = (pane_w / zoom, pane_h / zoom).

### Claude's Discretion
- Widget specifics: zoom as a small combo (100% / 50% / 25%) or −/+ buttons
  with a label; pane size as a combo (S/M/L) — match the dialog's existing
  row style; keep ALL controls in the existing layout column, no redesign.
- Minimap size constant (~200 px wide) and placement (its own row above or
  beside the pane).
- Naming: `_minimap_*`, `_zoom_combo`, `_pane_size_combo`, region math
  helpers — house style.
- Tests: minimap click-to-center, rect-follows-region, zoom multiplies region
  + banner visibility, pane-size preset recomputes region, composed
  zoom×pane interaction; honest rework of any loupe tests whose fixed
  480×360 assumptions shift (existing tests mostly keep working since S is
  the default).

</decisions>

<specifics>
## Specific Ideas

- Render-cost sanity (this session's benchmarks, 1600×2560 page): 1:1 S pane
  renders 480×360 (~130 ms gray / ~315 ms color); 50% on M = 1440×1080
  (~2-4× the 640² crop cost); zoom-out on a 6000² page renders up to
  3840×2880 at 25%/L — multi-second → the warning banner matters; async
  latest-wins already degrades gracefully.
- Minimap math: scale = min(mw/page_w, mh/page_h); rect = region × scale;
  inverse for click→center. Clamp everywhere; center-on-click (not
  corner-on-click).
- Existing seams: `gui/denoise_dialog.py` (_LoupePane, _crop_region, _pan_by,
  _deliver_loupe_frame, _preview_gen, debounce timer, letterbox), worker
  conventions unchanged. The minimap and zoom need NO new threading.
- Keep the pure-collector discipline: minimap/zoom read only the held base
  image; no canvas attr.

</specifics>

<canonical_refs>
## Canonical References

- `.planning/quick/260929-ur9-…/260929-ur9-PLAN.md` — the loupe design this
  task extends (Task 2 section).
- User discussion 261005-jg0: all four fixes combined; interactive clickable
  locator; zoom-out renders more pixels + performance warning banner.
- This session's preview benchmarks (recorded in 260929-ur9 artifacts).

</canonical_refs>
