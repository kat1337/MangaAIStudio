---
status: complete
quick_id: 261005-jg0
mode: quick
base_sha: c79cc32
commits:
  - "40cfc29 feat(quick-261005-jg0): denoise loupe gains an interactive minimap locator (click/drag recenters via the same debounced async path)"
  - "5716bc0 feat(quick-261005-jg0): denoise loupe zoom-out levels (50%/25%) with slow-render banner + S/M/L pane size presets"
suite: "1644 collected = 1635 baseline + 9 items (4 minimap + 5 zoom/presets); 1643 passed, 1 failed — test_on_denoise_apply_passes_result_values_to_denoise_page, proven pre-existing by the baseline worktree (failing set at c79cc32 was a strict superset: the same test byte-identically + the known clipboard flake)"
interpreter: C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe
---

# Quick Task 261005-jg0 — SUMMARY

Both usability problems with the Denoise dialog's 1:1 loupe are fixed without
touching its locked contracts (latest-wins generation counter, finished-stops-
timer/gen-invalidation, `_DIALOG_QSS` rules, pure-collector discipline,
`result_values` carrier, worker bodies numpy/PIL-only, `.copy()`-detach at
every Qt/thread boundary, no `exec()` in tests).

## Task 1 — Interactive minimap locator (commit 40cfc29)

- New module-private `_Minimap(QLabel)` (`manga_ai_studio/gui/denoise_dialog.py`),
  mirroring the `_LoupePane` reports-never-renders discipline: `set_page`
  builds the STATIC whole-page thumbnail ONCE (fit within
  `_MINIMAP_MAX_W=200` x `_MINIMAP_MAX_H=280`, aspect-preserving, capped at
  1.0 — never upscales; the QImage `.copy()` is the Qt-boundary detach);
  `_rect_for` is pure assertable math (region x stored scale, clamped into
  the thumbnail); `set_region` stores the test-visible region tuple +
  repaints; press/move-while-pressed/release report `on_locate` PAGE coords
  (widget pos / scale); `paintEvent` draws the pixmap + a 2px `#00d4ff`
  outline rect (the existing QSS accent — zero new palette colors). No
  dialog state, no timer, no render logic inside the widget.
- Dialog ctor builds `self.minimap` and inserts its row ABOVE the loupe
  pane; with `page_image=None` the minimap stays page-less and locate
  no-ops (bare-ctor lawful).
- `_minimap_locate(px, py)`: center-on-click — origin = clamp(center −
  crop/2) per axis (the `_pan_by` clamp form) — then `_on_parameter_changed()`,
  the SAME debounce + async latest-wins path as pane dragging; no-op
  without a page; same-origin clicks don't kick a spurious render.
- `_sync_minimap()`: the ONE rect-sync choke point, called from
  `_on_parameter_changed` (guarded on the minimap having a page) — pane
  drag, minimap click/drag, and the construction-time initial call all
  funnel through it, so the rect can never desync from `_crop_region()`.
- 4 new tests (all GREEN): static downscale + rect math + pixmap-identity
  under pan; click recenters + exactly ONE debounced render of the new
  region; drag tracks the rect with zero mid-motion renders and the
  last-position settle; edge clicks clamp with no dead clicks.

## Task 2 — Zoom-out levels + banner + S/M/L presets (commit 5716bc0)

- `_ZOOM_LEVELS = (("100%", 1.0), ("50%", 0.5), ("25%", 0.25))` and
  `_PANE_PRESETS = {"S": (480, 360), "M": (720, 540), "L": (960, 720)}`
  beside the kept `_LOUPE_PANE_W/_H` constants (S = the defaults).
- Instance-dims indirection: `self._loupe_pane_w/_loupe_pane_h` +
  `self._zoom` replace the six former constant-read sites (pane fixed-size
  via `_apply_pane_size`, origin init, `_crop_region`/`_pan_by` via
  `_current_crop_dims()` = pre-clamp `pane/zoom` rounded, letterbox canvas,
  the test-file imports stay on the constants). Zoom and pane size COMPOSE:
  region = (pane_w/zoom, pane_h/zoom) clamped to the page.
- `_on_zoom_changed` / `_on_pane_size_changed`: capture the PRE-change
  region center, mutate dims, `_recenter_origin` (same-center, clamped to
  [0, page − crop], None-guarded), banner visibility = `zoom < 1.0`
  (visible IFF zoomed out; `_zoom_banner` QLabel `objectName("zoom_banner")`,
  hidden at birth), zoom-aware note text (`Preview 1:1 — drag to pan` at
  100% — the shipped copy byte-identical; `Preview 50% — drag to pan`
  otherwise), then `_on_parameter_changed()` — the SAME single-shot
  debounce. Combos are populated + set BEFORE wiring (ctor's established
  order), so the construction-time initial render fires exactly once at
  S/100%.
- Display-frame delivery: `_deliver_loupe_frame` allocates the canvas from
  instance dims; at `zoom < 1.0` the worker frame is downscaled GUI-side
  (after the gen check — the worker body is untouched) by
  `cv2.resize(..., interpolation=cv2.INTER_AREA)` to
  `round(fw*zoom) x round(fh*zoom)` (min 1); at `zoom == 1.0` the resize is
  SKIPPED, so the shipped 1:1 path is byte-identical. Frames stay
  `(pane_h, pane_w, 3)` DISPLAY frames — `preview_callback` and the
  (35, 35, 40) letterbox contracts hold unchanged (all pre-existing
  consumers/tests pass unmodified).
- QSS: exactly one added rule `QLabel#zoom_banner { color: #00d4ff; }` —
  the theme test's substring pins are unaffected (still green unmodified).
- 5 new tests (all GREEN): 50% renders the 960x720 pane/zoom region with a
  detached crop and delivers the INTER_AREA-equal (360, 480, 3) display
  frame; banner visible-iff-zoom<100 with defaults pinned; zoom recenters
  same-center clamped + minimap rect syncs from the zoom mover; presets
  resize the pane + recompute same-center clamped + exactly one debounced
  render per change + min(preset, page) clamp; zoom-x-pane compose
  (M+50% → (80, 60, 1440, 1080); L+25% → (0, 0, 1600, 1200), math-only).

## Test-count ledger (+9)

| Bucket | Tests | Status |
|---|---|---|
| Task 1 minimap | 4 (`test_minimap_*`) | GREEN |
| Task 2 zoom/banner/presets | 5 (`test_zoom_out_*`, `test_zoom_banner_*`, `test_zoom_change_*`, `test_pane_size_presets_*`, `test_zoom_and_pane_compose_*`) | GREEN |
| **Total new** | **9** | 1635 + 9 = **1644 collected** ✓ |

## Honest reworks (updates, not additions — exactly 1 + docstrings)

- `test_denoise_preview_note_says_1to1_drag_to_pan`: reworked in place per
  the plan ledger — keeps the default 1:1/300ms/480x360/no-downscale pins
  and gains the zoom-aware surface pins (100/50/25 + S/M/L combos, note
  rewrite at 50%, 1:1 copy restored at 100%).
- Module docstrings updated honestly in the same edits (test file header +
  `denoise_dialog.py` class/module docstrings): the stale "fixed 480x360"
  wording replaced by the display-frame contract + zoom/presets + minimap
  description. No stale fixed-size claims remain.
- The other nine loupe-era tests pass UNCHANGED (the S-default +
  zoom-1.0-resize-short-circuit design keeps every default-path assertion
  byte-identical, including the 1to1-crop and letterbox pixel pins).

## Full-suite verification (pinned interpreter, `-q`)

- HEAD (5716bc0): **1644 collected = 1635 + 9; 1643 passed, 1 failed** in
  213 s — the single failure is
  `tests/test_gui_image_dialogs.py::test_on_denoise_apply_passes_result_values_to_denoise_page`.
- Baseline control (throwaway worktree at c79cc32 + gitignored vendored
  `models/` copied in): **1635 collected; 1633 passed, 2 failed** — the
  SAME denoise-passthrough test (same fingerprint) PLUS the known
  environmental clipboard flake
  (`test_gui_ocr_grab.py::test_canvas_copy_text_requested_wired_to_handler`).
- **Triage: pre-existing, not a regression.** The baseline failing set is a
  strict SUPERSET of the HEAD failing set; nothing weakened, no test
  skipped/loosened. Mechanism: `test_on_denoise_cancel_restores_base_silently`
  (shipped 260929-ur9) sets strength 20 into its dialog then fakes
  `exec()` — the `finished`-signal pin never fires, so the armed debounce
  timer leaks past the test and its async preview render
  `(20, 10, 7, 21)` lands inside whichever test runs next; when that next
  test ALSO monkeypatches the module-level `denoise_page`, the leaked
  frame is visible to its spy (`seen == [(20,10,7,21), (13,9,5,15)]`).
  Pure timing: the two-test sequence passes in isolation on both trees;
  the fingerprint source (strength 20 + faked exec) predates this task.
  A same-commit hardening of that OUT-OF-SCOPE test file would violate the
  task's file contract, so it is reported for a follow-up instead.

## Deviations

- None in scope. One pre-existing flake was triaged (not fixed — outside
  this task's two-file contract; see Full-suite verification). Two
  execution-time corrections, both resolved toward the plan's letter:
  (1) `_recenter_origin` computes the preserved center from the captured
  PRE-change region (the first draft read post-mutation state — caught by
  the plan's same-center assertions before any commit); (2) the
  tiny-page leg of the preset test is a math-only pin (the first draft
  stopped the timer after the preset change and then awaited a render that
  could never fire — a test bug, fixed before commit).
