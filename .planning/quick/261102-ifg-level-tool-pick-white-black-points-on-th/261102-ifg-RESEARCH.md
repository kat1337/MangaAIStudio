# RESEARCH — Levels-style white/black point picker in the Curves dialog

Quick task `261102-ifg`. Builds on `.planning/research/LEVELING-WHITE-BLACK-PICKER.md`
(survey + design fork A+C: in-dialog thumbnail picker + percentile Auto, driving the RGB
master curve). This doc is the canonical-behavior + integration layer for the planner.
All GIMP/darktable claims below were read from source (GitLab GNOME/gimp master,
darktable-org/darktable master `src/iop/levels.c`); Adobe from helpx.

## 1. Canonical exact semantics (primary sources)

**The mapping (GIMP GEGL op, `gimpoperationlevels.c`).** Per channel, in float [0,1]:
`v = (v - low_in)/(high_in - low_in)`; clamp to [0,1]; if `inv_gamma != 1 && v > 0`
then `v = pow(v, 1/gamma)`; rescale to output range; final clamp [0,1]. Two details
worth copying: **pow is skipped at v≤0 so 0 maps to exactly 0**, and everything is
float with a final clamp. Our `levels_lut` (image_ops.py:497) is the uint8 LUT of the
same math (`(v-b)/max(w-b,1)` → clip → `**(1/g)` → `*255` → `np.round`), and
`curve_lut` uses the same `np.round` — see §4 for the byte-equivalence consequence.

**Black/white eyedropper click (GIMP `gimplevelsconfig.c`).** A pick *assigns the
input slider directly*: `low_input[ch] = input_from_color(color)` /
`high_input[ch] = ...`. `input_from_color`: VALUE channel = **max(R,G,B)**;
LUMINANCE = luma; R/G/B = that plane's component. No extra math, no clamping at pick
time (the UI enforces low<high afterwards). Per-channel vs composite: the pickers act
on the *selected* channel by default; "all channels" mode resets VALUE and applies the
pick to R, G and B independently. For B&W manga we already decided: **RGB master only,
one scalar pick** — pick a luminance-like scalar and inject one master point.

**Gray dropper (for the record — NOT needed here, prior doc decision #4).** GIMP:
`gamma = log(inten)/log(out_light)` where `inten=(input−low)/(high−low)` and
`out_light=lightness/(high−low)`, clamped [0.1, 10], refused when out_light ≈0/≈1.
darktable derives gamma inside its LUT: `in_inv_gamma = 10^((gray−mid)/((hi−lo)/2))`.

**Sample average radius (GIMP `gimppickable.c` / `gimpcoloroptions.c`).** Averaging =
plain arithmetic **mean** over a square of side `2·floor(radius)+1` centered on the
click, **radius in IMAGE (pickable) pixels, not screen pixels** — default radius 3
(7×7 patch; param range 1..300, UI spin 1..10). darktable module pickers likewise
report the **mean** of the live sample. Neither samples a downscaled display buffer —
confirmation for our §2 rule. darktable additionally *refuses* picks that would invert
(black pick > current gray → set to gray−ε; white symmetric).

**Auto Levels — exact numbers.**
- **GIMP** `gimp_levels_config_stretch_channel`: `bias = 0.006` — i.e. **0.6% of pixels
  clipped at each end**; gamma reset to 1.0, outputs reset to defaults; walks the
  cumulative histogram and picks the bin whose cumulative share is *nearest* bias,
  setting `low = (i+1)/(n_bins−1)` (one bin above the sub-bias mass), symmetric from
  the top. Color images: stretches R, G, B **each independently** (VALUE channel
  reset); grayscale: VALUE only.
- **Photoshop** (helpx, "Make quick tonal adjustments"): the Levels/Curves Auto button
  defaults to *Enhance Per Channel Contrast*; the default clip is **0.5% shadows +
  0.5% highlights**, mapping darkest/lightest per channel to 0/255.
- **darktable** `levels.c`: automatic mode is percentile-driven with sliders
  **defaulting to 0% / 50% / 100%** (black/gray/white percentile); computation walks
  the CDF until `n ≥ total·p/100`, `level = bin/(bins−1)`, gray interpolated between
  black and white. Its manual-mode Auto button = first/last histogram bin with
  **count > 1** (implicit single-pixel dust immunity), gray = arithmetic midpoint.

**Recommendation for us:** master-luminance histogram, **0.5% clip each end**
(Adobe's default; GIMP's 0.6% is nearly identical — pick one, document it), gamma/gray
untouched, `white ≥ black+1` guard. Per-channel auto (GIMP/Photoshop) is a color-photo
feature — skip it; driving the master curve is the whole point for B&W pages.

## 2. Thumbnail-pick fidelity rules

- **Map the click, sample the full-res array.** The click lands on a downscaled
  thumbnail whose pixels are `SmoothTransformation`-interpolated — never read patch
  statistics from it. Map widget pos → page coords (`pos / scale`, clamped to page
  bounds — the `_Minimap._page_pos` precedent in denoise_dialog.py:250) and read the
  patch from `CurvesDialog._page_image`, which is already held **at full resolution**.
  GIMP's radius-in-image-pixels rule is the canonical precedent.
- **Patch shape:** odd square, GIMP-style. A fixed 5×5 (radius 2) is plenty at full
  page res; no radius UI needed for v1.
- **Mean vs median:** every canonical tool uses **mean**. But our known failure mode —
  JPEG-haloed edges and dust making the mean drift toward the neighboring tone —
  argues for **median** of the patch's luminance (0.299/0.587/0.114, the *same
  weights* `_histograms['RGB']` uses, so pick values live in the curve's x-space).
  Median is the deliberate deviation; document it in the plan (a test should pin the
  chosen statistic on a fixture where mean and median differ).
- **Debounce: none.** A click-pick is a single event, not a drag — fire the existing
  `_refresh()` once per pick. The Denoise debounce/generation machinery is explicitly
  *not* needed (no async work: a 5×5 median is microseconds on the GUI thread).

## 3. Integration map (exact seams)

- **Picker surface:** reuse the `_Minimap` pattern verbatim (denoise_dialog.py:171):
  static whole-page thumbnail built ONCE from the unedited base at dialog open, stored
  scale as the single source for both a marker rect and the inverse click map, reports
  page coords via callback, holds no dialog state. Here the callback = pick handler.
- **What a pick injects — the one real semantic trap.** The dialog's black/white
  quick-access rows drive the curve **endpoints' y** (output at input 0/255 —
  `_on_black_changed`/`_on_white_changed`); that is NOT an input levels point. A Levels
  pick `b`/`w` is the input map `[(0,0),(b,0),(w,255),(255,255)]`: **insert/update
  interior master points `(b, 0)` and `(w, 255)`** in `_channel_points['RGB']` (reuse
  CurveWidget `_add_point` semantics: existing x updates y, last-wins), keep endpoints
  at (0,0)/(255,255), leave the black/white/gamma rows alone (`_refresh` resyncs
  them), then call `_refresh()` → preview fires through the existing single driver.
  If the current channel isn't RGB, either switch to RGB or force-inject into the RGB
  list regardless (planner choice; forcing RGB matches the "master only" decision).
  Guard: ignore a white pick whose value ≤ the picked black x (and vice versa) —
  darktable's refuse-to-invert precedent; `_refresh`'s endpoint cross-clamp does NOT
  cover interior points.
- **Auto button:** read the already-computed `self._histograms['RGB']` (float64,
  256-bin luminance histogram, built once at open — D-08; never recompute). CDF =
  `np.cumsum`; `black = first bin with cdf ≥ 0.005·total`, `white = first bin with
  cdf ≥ 0.995·total`; enforce `white ≥ black+1`; inject via the same pick handler.
  Put the pure math in a new headless helper (e.g. `image_ops.auto_levels_points(hist,
  clip=0.005) -> (b, w)`) so it's unit-testable without Qt — no other core changes.
- **main_window `_on_curves`: ZERO changes.** `result_values` already carries the
  master point list; the apply path already runs `curves_page`; the live preview and
  Cancel/Apply restore paths are untouched. The whole feature is dialog-local
  (+ the optional pure helper) — the modal constraint from the survey holds.
- **Levels-near-equivalence — CORRECTED by orchestrator verification (this run):**
  the researcher's draft claimed byte-identity between
  `curve_lut([(0,0),(b,0),(w,255),(255,255)])` and `levels_lut(b, w, 1.0)`. A full
  32,640-pair battery (every 0 ≤ b < w ≤ 255, pinned interpreter) disproves it:
  31,296 pairs byte-equal, 1,344 pairs (4.1%) differ by exactly ±1 at half-boundary
  inputs (e.g. b=0,w=100,v=50: curve 127, levels 128). Mechanism: both round via
  `np.round`, but `levels_lut` computes `(v−b)/(w−b)·255`, landing on exact .5
  halves (banker's rounds up to even), while `curve_lut` runs `np.interp`, whose
  slope accumulation yields x.499… and rounds down. Consequence: the pick path is
  NOT byte-identical to levels — but it IS the same `curve_lut` every other curve
  edit in this dialog already uses, so the user-visible behavior is consistent.
  Pin correctness against `curve_lut`'s own math; never assert `levels_lut`
  equality (±1 tolerance at most, or drop the cross-check).

## 4. Pitfalls + the test shapes verification should use

**Pitfalls.**
- Over-leveling: mitigated by the live full-page preview + the D-08 histogram behind
  the grid (pick conservative, watch screentones). A Photoshop-style Alt-drag clipping
  preview is a *later* nicety — out of scope, don't spec it now.
- Theme QSS contract: any new buttons must ride the existing `_DIALOG_QSS` (QPushButton
  / QToolButton blocks, accent `#00d4ff`, helper_label for small text) — zero new hex
  except reusing `#00d4ff` for pick markers on the thumbnail (the minimap rect
  precedent). The 260927-gde theme-contract test pattern applies.
- Qt boundary: the patch read is synchronous GUI-thread numpy off `_page_image` — no
  worker, no QImage conversion, no `.copy()` needed for a pure read.
- Bare `python` never runs tests — pinned interpreter per AGENTS.md
  (`C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe -m pytest`).

**Test shapes.**
1. **Pick-path LUT battery** (core, parametrized over a (b,w) grid incl. b=0/w=255/
   adjacent b,w=b+1): pin `curve_lut([(0,0),(b,0),(w,255),(255,255)])` against its
   own contract — 0 for v ≤ b, 255 for v ≥ w, np.interp+round between, endpoints
   intact. Do NOT assert byte-equality with `levels_lut` (measured ±1 at half
   boundaries on 4.1% of pairs — §3 correction); a cross-check, if kept at all,
   bounds max |Δ| ≤ 1.
2. **Patch sampling math** (headless, on the dialog or extracted helper): synthetic
  full-res page with a known patch (e.g. 5×5 of 200s inside 240s halo) where median ≠
  mean — pins the statistic; click→page coord map at a fabricated scale (the
  `_Minimap` test style); edge-clipped patches stay valid (click at page corner).
3. **Percentile auto** (core helper): synthetic histogram (bulk mass + dust at 0/255)
  → exact (b,w); flat/degenerate histogram; `white ≥ black+1` guard; clip fraction
  honored.
4. **Dialog GUI (pytest-qt)**: pick black then white on a fixture → master list holds
  (b,0),(w,255) with endpoints intact, preview_callback fired per pick; inverted pick
  refused; Auto injects from `_histograms['RGB']`; Apply stores `result_values`;
  Cancel path unchanged. Existing Curves tests must stay green untouched (proof
  `_on_curves` needed no changes).
5. Ledger: count new tests + honest reworks per STATE.md suite rules.

## RESEARCH COMPLETE
C:/Src/Manga AI Studio/.planning/quick/261102-ifg-level-tool-pick-white-black-points-on-th/261102-ifg-RESEARCH.md
