# CONTEXT — 261104-nar: Batch leveling (locked user decisions + research)

Ratified by Stella on 2026-11-02 after inline research (sources: scanlation
guides — Forever-More, DP Scanlations, ghiblike/KickTheKitty, Bakkin,
daburuwosagase, Censored Vagina's guide; see the conversation and
`.planning/research/LEVELING-WHITE-BLACK-PICKER.md`). These decisions are
LOCKED — the plan implements them, it does not reopen them.

## The workflow being built (canonical scanlation practice, layered)

One chapter-wide baseline graded on a representative page, pushed to many
pages in batch ("use them for the entire chapter" — Forever-More), then
per-page corrections only where pages deviate (ink coverage varies per page;
gutter/shadow pages, spreads, color inserts are the usual outliers).

## Locked decisions

1. **Entry point: an "Apply to All Pages…" button INSIDE the Curves dialog**
   (after grading the current page) → an options dialog → run with progress.
   Grade here, push everywhere. No separate Batch-menu entry in v1.
2. **Scope control: selected-pages scope + auto-skip-color checkbox.**
   - Scope = "All pages (N)" or "Selected pages only" (the file table's
     current multi-selection).
   - "Skip likely color pages" checkbox, default ON: auto-detect color pages
     (covers/inserts) via a cheap channel-spread heuristic (e.g. mean of
     max(R,G,B)−min(R,G,B) per page above a threshold → skip). The heuristic
     and its threshold live in core image_ops as a pure, tested helper.
3. **Grayscale prep: "Convert to grayscale first" checkbox with mode
   Luminance (0.299/0.587/0.114) or single channel R / G / B** (the
   stain-buster: extracting one channel before grayscaling removes
   coffee/heat stains on recycled paper — daburuwosagase, "applicable to
   whole batches").
   - Default: ON when the current page is color (scanner set to color),
     remembered choice otherwise.
   - Applied per page BEFORE the curve (gray → curve, in that order, for
     every batch page AND the preview — see 4).
   - NEVER 1-bit conversion ("will damage the detail" — daburuwosagase).
     Grayscale = 8-bit gray stored in the app's (H,W,3) RGB shape.
4. **Preview/pick coherence:** the Curves dialog gets the SAME grayscale
   toggle+mode; when on, the dialog's working image, histogram, dropper
   samples, and preview all derive from the gray-converted page (one-time
   conversion when toggled, not per-frame), while the detached ORIGINAL
   base stays the undo/restore source. What the user grades is exactly
   what the batch applies.
5. **Per-page corrections after batch:** each batch page gets ONE
   image-only undo record via the same apply path family as the current
   Curves apply (`_apply_geometry_op`-style, geometry=False), so any page
   can be re-graded individually afterwards and Ctrl+Z restores it.
6. **Batch mechanics:** reuse the app's batch/worker precedents
   (`core/batch_runner.py`, the Worker/QThreadPool pattern) — numpy/PIL
   only in worker bodies, no Qt objects across threads, progress +
   cancel, one undo record per completed page. The curve payload is the
   dialog's `result_values` master/channel point lists (+ gray mode).

## Hard constraints (house law — bake into the plan)

- Pinned interpreter for ALL pytest: `C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe`.
- Core math (gray conversion, color-page heuristic) = pure numpy in
  `core/image_ops.py`; GUI owns interaction only.
- Dialog law: the new options dialog rides the dark `_DIALOG_QSS` template
  (Curves is the canonical chrome); theme-contract test if any QSS added.
- No native modal loops in tests; no QTimer left armed on dialog finished.
- **The suite runs ONSCREEN** (no offscreen platform in this repo): tests
  must NOT map fullscreen/topmost windows for real — see the
  `_no_overlay_windows` autouse-fixture precedent in
  tests/test_gui_curves_dialog.py (monkeypatch show() to no-op; assert
  state, not visibility).
- Suite ledger honesty: expected growth in COLLECTED items; final full
  suite = live baseline + growth; known noise families triaged by
  file-alone re-runs, never weakened. Live baseline at planning time
  (the 261102-ifg overlay amendment is landing in parallel — derive the
  baseline from STATE.md's latest row or live --collect-only, and let a
  newer number win).
- Commits: `feat(quick-261104-nar): …` on main, code-only per task;
  no `.planning/` in executor commits.

## Key seams (start here; verify at HEAD — the tree also carries the
uncommitted 261102-ifg overlay amendment: `_LevelPickOverlay`,
`original_level_callback`, `canvas.page_pixel_at_global`)

- `manga_ai_studio/gui/curves_dialog.py` — CurvesDialog ctor/state, the
  pick row, `_preview` (single-driver law: preview_callback appears
  exactly ONCE — the structural test enforces it), `result_values`.
- `manga_ai_studio/gui/main_window.py` `_on_curves` (~line 2070) — the
  apply path, `_apply_geometry_op`, `_sample_original_level` closure; the
  file-table selection API for "selected pages" scope.
- `manga_ai_studio/core/batch_runner.py` + `gui/worker_thread.py` — the
  batch/worker precedent.
- `manga_ai_studio/core/image_ops.py` — `curve_lut`/`curves_page`,
  `auto_levels_points`, `patch_level`; where `to_grayscale(page, mode)`
  and `is_likely_color(page)` belong.
- Tests: `tests/test_gui_curves_dialog.py` (dialog patterns, exec/accept
  monkeypatch), `tests/test_core/test_image_ops.py` (pure op tests),
  `tests/test_gui_batch.py` (batch patterns).
