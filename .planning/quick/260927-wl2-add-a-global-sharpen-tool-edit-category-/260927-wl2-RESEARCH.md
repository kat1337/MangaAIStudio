# Research: Add a global sharpen tool — edge-masked, thresholded unsharp masking (quick 260927-wl2)

**Researched:** 2026-09-27 · Sources: the live repo tree at HEAD `f838e9a` (repo HEAD `30066bf` is
the wl2 CONTEXT commit — docs-only diff on top of `f838e9a`, `git diff --stat` verified: only
`.planning/STATE.md` + this task's CONTEXT.md changed; all code citations below are exact at the
pinned HEAD), ImageMagick 6.9.13-12 `magick/effect.c` (fetched raw source), measured PIL 12.0.0 /
cv2 4.13.0 / numpy 2.3.5 behaviour on the pinned interpreter (AGENTS.md:13,
`C:\Users\Stella\.pyenv\pyenv-win\versions\3.14.2\python.exe`), and the sibling
`260927-gde` RESEARCH/CONTEXT. Every code claim cites file:line; every numeric claim is measured
or quoted. Decisions follow `260927-wl2-CONTEXT.md`: D-1 locks the algorithm class, D-3 locks
placement, D-2 is answered in §3.

## 0. Inventory notes (read first)

- The vendored package is **`panelcleaner/`**, not `pancleaner/` (the root `pancleaner` entry is
  the known broken untracked symlink — never touched). All primitives cited below are
  `panelcleaner/image_ops.py`.
- The pinned interpreter already ships **cv2 4.13.0, PIL 12.0.0, numpy 2.3.5** (measured import +
  version print). Sharpening needs **no new dependency**: `cv2.GaussianBlur`/`cv2.Sobel`,
  `PIL.ImageFilter`, numpy only. scipy is present but unnecessary.
- Denoise precedent for measurement framing: fastNlMeans measured **572–2975 ms** full-page on
  this host (`260927-gde-RESEARCH.md:73-81`); sharpening is ~10–30× cheaper (§2).

## 1. Algorithm numerics (D-1: edge-masked, thresholded USM)

### 1.1 Formulation

```
G  = GaussianBlur(I, sigma)                 # cv2.GaussianBlur, (0,0) kernel, sigma in px
D  = I - G                                  # high-pass (float32)
M  = clip((ScharrMag(G) - floor) / scale, 0, 1)   # edge mask, softened by small blur
gate = |D| >= T                             # threshold gate, per pixel
sharp = clip(I + a * M * (gate ? D : 0), 0, 255)  # a = amount/100, uint8 out
```

This is the D-1 formula verbatim (`260927-wl2-CONTEXT.md:24-26`): threshold kills faint residual
paper texture (protects Denoise's work), the edge mask confines amplification to coherent ink
edges, and the composition is a plain USM otherwise.

### 1.2 Threshold semantics: ImageMagick vs PIL (measured, not folklore)

- **ImageMagick** `-unsharp WxH{+amount}{+threshold}`: `UnsharpMaskImageChannel` in
  `magick/effect.c` (ImageMagick 6.9.13-12, fetched source, UnsharpMaskImage section) computes
  `quantum_threshold = QuantumRange * threshold` and per pixel:
  `if fabs(2*diff) < quantum_threshold → pixel UNCHANGED, else pixel += diff*gain`. So IM's
  threshold is a **fraction of channel range**, and the comparison is
  `|diff| >= threshold/2` in 0..255 terms (the factor 2). IM's doc line calls it "the threshold
  in pixels needed to apply the difference gain". The CONTEXT baseline
  `-unsharp 0x0.8+0.6+0.025` (`260927-wl2-CONTEXT.md:92`) therefore ≈ σ=0.8, a=0.6,
  T = 0.025·255/2 ≈ **6.4 levels** — i.e. "threshold 4–10 levels" in D-1
  (`260927-wl2-CONTEXT.md:36-37`) is exactly this knob. Note IM gates the whole pixel: below
  threshold the high-pass contribution is dropped entirely (not shrunk).
- **PIL** `ImageFilter.UnsharpMask(radius, percent, threshold)`: `threshold` is an **integer
  level count** (min 0), `percent` is the amount (0..500), and `radius` behaves as the Gaussian
  **sigma** (measured: PIL `UnsharpMask(radius=0.8, percent=100, threshold=0)` vs a manual
  `cv2.GaussianBlur` compose with sigma=0.8 differ by ≤1.05 grey levels on a step edge, vs 13.75
  for sigma=0.44 — radius≈sigma, not radius=kernel diameter). Empirical probes on step/ramp
  images (this host): a step of d=3 levels with T=5 (and T=3, T=4) leaves the image **byte
  unchanged**; d=3 with T=0 sharpens; d=40 with T=5 sharpens; a 0→255 linear ramp with T=32 is
  **unchanged** everywhere. Conclusion: **PIL does threshold the DIFFERENCE magnitude** (the
  high-pass residual, per local contrast), not the gradient of the original — a smooth ramp has
  bounded residual and is left alone. That matches the D-1 intent.
- **Decision:** implement the manual cv2 compose (formula above), NOT `PIL.UnsharpMask` — the
  edge mask must multiply the high-pass term, which PIL's three-knob filter cannot express.
  PIL stays in the dialog for downscaling (`gui/denoise_dialog.py:203-217` precedent). Our
  threshold uses IM's all-or-nothing pixel gate (drop D where |D| < T) at integer levels
  (PIL-style units, no ÷2 factor), which is the mapping D-1 asks research to pin.

### 1.3 Edge-mask construction — options and recommendation

Candidates evaluated for line-art scans (numpy/cv2/PIL only, uint8 in, float32 intermediate):

1. **`|I − G_sigma(I)|` magnitude above a floor** — cheapest (reuses the already-computed
   high-pass), but it is exactly the signal the threshold already gates; as a *mask* it is
   speckle-prone: isolated grain near the threshold floor gets a mask≈small-nonzero AND passes
   the gate only marginally — the two mechanisms collapse into one and the "coherent edge"
   requirement (D-1, `260927-wl2-CONTEXT.md:31-34`) is lost.
2. **Sobel/Scharr gradient magnitude of the BLURRED image, floored, normalized, softened** —
   recommended. Scharr (`cv2.Sobel(ksize=-1)` = Scharr 3×3) has rotation-symmetric 3×3
   response; magnitude = `cv2.magnitude(sx, sy)`; normalize with a fixed floor/scale, soften
   with a σ≈1.0 Gaussian (the `fade_mask_edges` idea — `panelcleaner/image_ops.py:836-846` uses
   `GaussianBlur` on an "L" mask — a binary mask blurred into a soft ramp is the vendored
   precedent). Rationale for line art: ink edges are extended high-gradient structures; a
   gradient-magnitude mask rewards coherence (long strokes) and starves isolated specks, while
   the soften step removes the stair-step binary feel and keeps the blend halo-free.
3. **Canny-dilated soft mask** — measured 39.1 ms full-page (cheapest variant of the three
   end-to-end is still fine) but adds two opaque constants (hysteresis thresholds) and a
   dilate kernel; binary-then-blur hardens mask edges in a way that shows on screentones.
   Rejected for tunable-surface bloat.

Measured mask response on a synthetic 1600×2560 manga-style page (paper 232 w/ grain σ6,
screentone stripes, ink blocks, text bars — §2 script): Scharr-mag percentiles p50=111,
p90=1413, p99=1999, max=2377; a **grain-only flat region** (210±6) sits at p99≈115. So a floor
of ~40–120 cleanly separates grain (mag ≈ 100–120) from true edges (mag ≳ 1400 at p90): the
recommended default floor 40–120 band is data-backed, and `floor` is the mask's one real knob
(§3).

### 1.4 Dtype/memory discipline

uint8 in/out; **float32** intermediates only (`astype(np.float32)` once, everything downstream
f32). A 1600×2560 f32 plane is 16.4 MB; peak working set ≈ 5–6 transients ≈ ~100 MB — well
within the app's norms. float64 full-page arrays are avoidable and avoided (the vendored-paste
float64 blend in `denoise_inpaint_region` operates on a small *crop*, `core/image_ops.py:803-807`
— not a precedent for full-page math). House `.copy()`/no-mutation laws apply
(`core/image_ops.py:25`, `:675` entry normalization `:614-626`).

## 2. Parameter model + measured performance (pinned interpreter, this host)

Knobs across implementations: sigma/radius (IM sigma px; PIL radius), amount (IM gain 0..~1.5;
PIL percent 0..500), threshold (IM fraction 0..1; PIL integer 0..), plus the edge-mask's own
floor/scale (IM has none — this is the D-1 extension; GIMP/Photoshop ship none either). Typical
for manga scans at final pixel dims (D-1's own trial band + IM baseline agreement):
sigma 0.6–1.0 px, amount 0.4–0.8, threshold 4–10 levels.

**Measured** (synthetic 1600×2560 grayscale page, median of 5, f32):

| Operation | ms |
|---|---|
| `astype(f32)` full page | 4.4 |
| `cv2.GaussianBlur` σ0.8 | 6.2 |
| subtract / abs+gate / `np.where` | 4.7 / 7.0 / 5.4 |
| compose `clip(g + a*add, 0, 255)` | 16.2 |
| Scharr mag (2×Sobel + magnitude) | 15.2 |
| mask clip/scale + soften σ1.0 | 11.7 + 7.7 |
| stack restack → (H,W,3) | 5.4 (`np.repeat` variant: 17.3 — use `stack`) |
| **End-to-end: USM + gate + Scharr mask (grayscale)** | **112.6** |
| gate-only USM (no mask) | 61.3 |
| PIL UnsharpMask full page (reference) | 38.9 |
| Same pipeline on COLOR page: luma-only vs per-channel | 336 vs 346 |
| Preview scale (800 px long edge = 500×800) | 19.2 |
| `panelcleaner.denoise` grayscale full page (same run, same page) | 1272 |

Sharpening is **~11× cheaper than Denoise** on the identical page (113 vs 1272 ms) — the
"must be far cheaper" bar is met with an order of magnitude to spare. Even the worst case
(color page, 346 ms) is ~4× under the *fastest* Denoise path.

## 3. D-2 recommendation: the dialog surface (for user ratification)

Follow the ratified Denoise precedent (full parameter surface with defaults,
`260927-gde` D-4 — `gui/denoise_dialog.py:116-151`, `:187-192`). Five knobs, three primary + a
one-tap edge-mask preset; the mask's scale/soften stay internal constants (they are
unit-geekery; the floor is the perceptual knob and it is exposed via the preset).

| UI knob | Widget / range | Default | Formula mapping |
|---|---|---|---|
| **Amount** | QSpinBox 10..150 % | 60 | `a = amount/100` (IM gain units) |
| **Radius** | QSpinBox 5..25 (×0.1 px) | 8 | `sigma = radius/10` (0.5–2.5 px) |
| **Threshold** | QSpinBox 0..25 levels | 6 | `gate = |D| >= T` (all-or-nothing, IM-style) |
| **Edge mask** | QComboBox: Gentle / Balanced / Strong | Balanced | floor = 120 / 80 / 40 (grain-only p99≈115 → Gentle stays under it, Strong reaches for faint strokes) |
| (internal) | — | — | mask = `clip((ScharrMag(G) − floor)/160, 0, 1)` softened σ1.0; scale 160 ≈ (p99−floor) headroom |

- Defaults 60/0.8/6 reproduce the CONTEXT's IM baseline `-unsharp 0x0.8+0.6+0.025`
  (`260927-wl2-CONTEXT.md:92`) exactly under the §1.2 mapping.
- Amount's tooltip carries D-1's halo rule verbatim: white rims / thickened strokes → reduce
  Amount before Radius (`260927-wl2-CONTEXT.md:38-39`).
- The dialog helper note should carry the expectation limit: sharpening steepens EXISTING edges;
  it cannot recreate geometry erased by denoising (`260927-wl2-CONTEXT.md:40-41`).
- `result_values = (amount_pct, radius_x10, threshold, edge_choice)` — a pure-int 4-tuple, the
  Denoise carrier discipline (`gui/denoise_dialog.py:187-192`, STATE.md:265 "result_values not
  `result`"); the caller splats it positionally into `sharpen_page(base, *dialog.result_values)`
  exactly as `_on_denoise` does (`gui/main_window.py:2149`, `:2156-2167`).
- Tooltips flag Radius as the halo axis and Edge mask as the paper-protection axis; cost is
  flat (no fastNlMeans-style performance axis — §2), so no cost warning is needed (a small
  divergence from `gui/denoise_dialog.py:146-150` worth making deliberately).

## 4. Grayscale dispatch (Denoise precedent transfer)

The precedent transfers verbatim: `_page_is_grayscale` (max channel delta ≤ 1,
`core/image_ops.py:629-645`) → single-plane path → restack to (H,W,3)
(`core/image_ops.py:681-692` is the exact template; the canvas-shape contract raise at
`:703-710` should be cloned). Sharpening is linear and per-plane-separable, so a
channel-identical page sharpened on one plane and restacked is byte-identical to per-channel —
same argument as Denoise's (`260927-gde-RESEARCH.md:67-71`).

Color-page caveat: sharpen **each RGB channel against its own blur** vs **luminance-only**.
Per-channel USM sharpens chroma noise and produces **chroma fringing** on colored manga (each
channel's edges land at slightly different sub-pixel phases → color rims). Luma-only — compute
D, gate, and mask on `Y = 0.299R+0.587G+0.114B`, add the same high-pass `D` to all three
channels — sharpens geometry without touching chroma balance, and measured cost is identical
(336 vs 346 ms, §2). **Recommend luma-only for color pages** (this is a deliberate, documented
divergence from Denoise's per-channel CIELAB path — sharpening's failure mode is fringing,
denoising's is desaturation).

## 5. Integration pitfalls specific to this clone

1. **Honest test updates (the 7→8 pins).** `tests/test_gui_edit_section.py` owns the button-count
   contract: `test_edit_body_is_two_column_grid_of_six_text_buttons` pins
   `len(buttons) == 7` at :112 (and `rows == {0,1,2,3}` at :128 → becomes {0..4});
   `test_all_six_buttons_start_disabled_then_follow_gating` pins `== 7` at :365;
   `test_buttons_default_action_identity` lists the seven actions at :143-151 (`action_denoise`
   at :150) → append `action_sharpen`. The stale "six" docstrings/names (:13, :67, :74, :102,
   :354) get the same honest rename the Denoise task did. New mirrors to add:
   `test_denoise_button_default_action_is_action_denoise` (:394-407) /
   `test_denoise_button_click_reaches_on_denoise` (:411-434) for sharpen. Unrelated "seven"
   hits elsewhere (`test_gui_detection_settings.py:221`, `:344` — fit params) must NOT be
   touched. `tests/test_gui_image_dialogs.py` handler battery (:253-290 apply/undo, :295 cancel,
   :323-349 gating, :353-382 result_values passthrough) is the shape for `_on_sharpen` tests.
2. **Preview cost.** Full-res sharpen is ~19 ms at preview scale, ~113 ms full — fast enough
   that full-res preview is *feasible*. **Keep the debounced-downscale discipline anyway**
   (consistency with the Curves/Denoise family, `gui/denoise_dialog.py:61-64`, `:203-235`, and
   the 300 ms debounce + finished-stops-timer machinery `:92-102`), and because radius semantics
   stay honest: a downscaled preview is the accepted precedent (Denoise already previews
   σ≈0.8-px math on an 800-px base). Copy `finished.connect(self._preview_timer.stop)`
   verbatim (`gui/denoise_dialog.py:102`) — the orphan-render bug it fixes (M-1) is structural,
   not Denoise-specific.
3. **Halo/ringing on line art.** Single-pass USM at a≤0.8, σ≤1.0 produces one-sided
   overshoot ≈ a·|D| — the white rim D-1 warns about. No de-ringing exists in this algorithm
   class; the documented mitigation IS the tooltip (reduce Amount first) plus the edge mask
   confining overshoot to real edges. Test: synthetic ink block → assert rim overshoot ≤
   a·(local step) + 1 and that a uniform screentone flat region changes ≤ 2 levels (the
   "screentones are artwork" damage-table test, `260927-wl2-CONTEXT.md:88-91`; grain-only p99
   mask ≈ 0 at the Balanced floor backs it, §1.3).
4. **Clipping / uint8 wraparound.** Compose `I + a·M·D` MUST run in float32 and clamp
   `np.clip(..., 0, 255)` BEFORE `.astype(np.uint8)` — numpy uint8 addition wraps (255+1→0,
   ink-edge sparkle). The IM `ClampToQuantum` semantics (`magick/effect.c`, per-channel clamp)
   are the reference; the float-blend-then-cast precedent is `core/image_ops.py:803-807`.
5. **Theme contract + collector discipline.** Clone `_DIALOG_QSS` **verbatim** from
   `gui/denoise_dialog.py:39-59` (the f838e9a hotfix: a light clone was unreadable; the pin
   test `test_denoise_dialog_theme_matches_curves_dark_qss`,
   `tests/test_gui_denoise_dialog.py:40-60` asserts the exact rules — mirror it for Sharpen).
   Pure-collector contract: hold the caller's image unmutated, `preview_callback` only, no
   canvas attr (`tests/test_gui_denoise_dialog.py:135-153`).
6. **Handler gating + undo label.** `_on_sharpen` clones `_on_denoise`
   (`gui/main_window.py:2115-2174`): `_op_running`/page gate :2128, `.copy()` base :2132-2135,
   cancel-restore :2143-2148, base-restore-before-apply :2154, `transform_fn` returning
   `(image, None, None)` :2156-2167, `_apply_geometry_op(..., geometry=False)` :2169-2174,
   flash `"Sharpen applied."`. Membership in the enablement loop
   `gui/main_window.py:1886-1894`. `action_sharpen` construction beside `action_denoise`
   :1530-1536 (state holder, **no menu entry**, D-09 — STATE.md:345); EditSection gets it as
   ctor param + 8th list entry (`gui/side_panel.py:217-227`, `:244-245` raise guard, `:246-254`;
   construction site `gui/main_window.py:546-554`). **Do not forget**
   `_undo_op_label`'s op-name tuple at `gui/main_window.py:5650-5651` — `denoise` itself is
   absent there today (its undo flash falls back to the generic `"edit"` label, :5658); adding
   `"sharpen"` there is a one-line decision for planning (matching Denoise's precedent argues
   for leaving it out; the comment at :365 lists the extended set — flag either way).

## RESEARCH COMPLETE
