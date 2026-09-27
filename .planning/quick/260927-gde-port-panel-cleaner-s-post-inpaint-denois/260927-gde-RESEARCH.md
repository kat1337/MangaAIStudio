# Research: Port Panel Cleaner's post-inpaint denoiser + global denoise tool (quick 260927-gde)

**Researched:** 2026-09-27 · Sources: `C:\Src\PanelCleaner` (upstream `pcleaner`), `C:\Src\Manga AI Studio`
(repo + vendored `panelcleaner/`), plus two measured benchmarks run on this host with the project's
interpreters. All decisions cross-checked against
`.planning/quick/260927-gde.../260927-gde-CONTEXT.md` (D-1…D-4) and `.planning/STATE.md`.

## 0. Inventory corrections (read first — affects every file path below)

- The vendored package is **`panelcleaner/` at the repo root** (`C:\Src\Manga AI Studio\panelcleaner\`), NOT
  `pancleaner/`. Proof: `tests/test_core/test_masker_vendor.py:62` does
  `from panelcleaner.masker import save_denoising_data`. (The worktree also contains a root-level **broken
  directory symlink named `pancleaner`** — listed by `ls` but unopenable, absent from `git ls-files`.
  Untracked junk; do not reference or delete it in this task.)
- The vendored package has **no `denoiser.py`** — `panelcleaner/` contains only `__init__, cli_utils,
  comic_text_detector, config, data, helpers, image_ops, inpainting, masker, model_downloader, ocr,
  structures` (dir listing, 2026-09-27). The `denoise_page` orchestration is NOT vendored; only the
  primitives are. The port must adapt the orchestration into Manga AI Studio code.
- CONTEXT.md's config names `denoise_level` / `color_denoise_level` / `denoise_mask_outline_thickness` /
  `mask_edge_fade` **do not exist in either tree** (grep across `pcleaner/` and the vendored package: 0
  hits). The real fields are `filter_strength` / `color_filter_strength` / `noise_outline_size` /
  `noise_fade_radius` (upstream `pcleaner/config.py:694-704`; identical in the vendored copy,
  `panelcleaner/config.py:739-749`).
- Vendored drift vs upstream `image_ops.py`: verbatim except an added SPDX/vendor header comment,
  `from __future__ import annotations`, and the `pcleaner.` → `panelcleaner.` import rewrites (41-line
  unified diff, all in headers/imports/font-resource lines; the denoise functions are byte-identical).
  Same names/signatures exist in both trees:
  - `denoise` — upstream `pcleaner/image_ops.py:757-792`; vendored `panelcleaner/image_ops.py:773-811`
    (Colored call `:794`, plain call `:805`)
  - `combine_noise_masks` — upstream `:736-754`; vendored `:752`
  - `grow_mask` — upstream `:795-817`; vendored `:811` (scipy `convolve2d` kernel growth, mode "1")
  - `fade_mask_edges` — upstream `:820-830`; vendored `:836` (GaussianBlur, returns "L")
  - `generate_noise_mask` — upstream `:833-876`; vendored `:849-892` (grow `:876`, fade `:877`, denoise
    `:880-886`, `putalpha` `:890`, return crop+coords `:892`)
- Interpreter: pinned `C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe` (AGENTS.md, "READ
  BEFORE RUNNING COMMANDS"); the app venv `.venv/Scripts/python.exe` is also 3.14.2 with cv2 4.11.0 /
  numpy 1.26.4. Deps already present: `opencv-python>=4.9`, `pillow>=10`, `scipy`, `numpy<2` (explicitly
  pinned because PanelCleaner pins it — `pyproject.toml` dependencies block). No new dependency needed.

## 1. The fastNlMeans parameter model (what the UI is actually exposing)

The two cv2 entry points (vendored `panelcleaner/image_ops.py:793-807`):

- `cv2.fastNlMeansDenoising(src, None, h, template_window_size, search_window_size)` — denoises each
  channel plane independently with the same `h`. Upstream relies on multi-channel input here: it feeds
  RGB crops (`denoiser.py:42` converts to RGB) with `colored_images=False`.
- `cv2.fastNlMeansDenoisingColored(src, None, h, h_color, template, search)` — converts to CIELAB
  internally, denoises the **L** plane with `h` and the **a/b (color)** planes with `h_color`, then
  converts back. This is the color-preserving variant.

Knobs, in UI terms:

- **`h` (filter_strength)** — "how different must a neighbour patch look before I stop averaging it into
  me". Low (3–7): light grain softened, scan texture survives. ~10 (default everywhere): paper grain and
  JPEG mosquito noise gone, linework intact. 15–25: heavy dither/halftone haze flattened, fine screentone
  and texture start to smear. 30+: plastic/waxy look, thin lines erode. Cost of `h` is ~zero (measured:
  full-page colored h=10 → 1305 ms vs h=20 → 1377 ms on cv2 4.13; 2975 → 2937 ms on cv2 4.11) — a slider
  on `h` is free at preview time.
- **`h_color` (color_filter_strength)** — same idea for chroma. On B/W-dominated manga pages the color
  residual is tiny, so `h_color = h` is the sane coupling (Panel Cleaner defaults both to 10 and never
  splits them in its GUI — §2). Too high on color pages → chroma bleed between adjacent flats.
- **`template_window_size` (default 7)** — the patch compared against neighbours. Larger = more
  pattern-blind smoothing; rarely touched.
- **`search_window_size` (default 21)** — the neighbourhood averaged. **This is the performance axis**:
  cost scales ≈ with its area. Measured full-page colored: s=15/t=3 → 648 ms, s=21/t=7 → 1305 ms,
  s=35/t=7 → 3799 ms (cv2 4.13; ratio ≈ area ratio). Fix it at 21 and never expose it.
- **Grayscale vs colored dispatch** — for a grayscale RGB page (R≈G≈B), per-channel denoise of three
  identical planes ≡ luminance denoise, so the single-plane path is ~2–5× cheaper: measured 1600×2560,
  t=7/s=21: grayscale 572–597 ms vs colored 1305–2975 ms. cv2 accepts 1–4-channel input on the plain
  variant (that is what upstream does), so passing an "L"-mode PIL image into the vendored
  `denoise(colored=False)` is the clean fast path.

**Measured timings** (this host, 2026-09-27, synthetic 1600×2560 grain page, `cv2.getNumThreads()`=20;
first number = app venv cv2 4.11.0/numpy 1.26.4, second = pinned-interpreter cv2 4.13.0/numpy 2.3.5):

| Region | Colored t7/s21 | Grayscale t7/s21 |
|---|---|---|
| Full page 1600×2560 (4.1 MP) | 2975 / 1305 ms | 597 / 572 ms |
| Half-res 800×1280 (1.0 MP) | 1042 / 508 ms | 213 / 225 ms |
| Quarter-area 400×640 (0.26 MP) | 679 / 290 ms | — |
| 400×640 full-res crop (post-inpaint region scale) | 730 / 314 ms | — |

(Also measured: `float32` input raises `cv2.error` on both variants — uint8 is mandatory.)

## 2. What Panel Cleaner exposes to users

- **Profile only, no per-run GUI controls.** The GUI batch pipeline gates the denoiser step on
  `profile.denoiser.denoising_enabled` (`pcleaner/gui/processing.py:393-396`), packs
  `DenoiserData(..., profile.denoiser, ...)` (`processing.py:420-428`), and runs it over files in a
  multiprocessing Pool sized by `profile.denoiser.max_threads` (`processing.py:433-440`). There is no
  per-run strength dialog anywhere in `pcleaner/gui/` — grep for denoise controls in the GUI returns only
  output surfacing and analytics.
- **The values users can set** (upstream `pcleaner/config.py:694-704`, `[Denoiser]` INI section
  `:716-768`; vendored `panelcleaner/config.py:739-749`, INI template `:762-805`,
  `import_from_conf` `:825-841`, `fix()` clamps `:796-809`):
  `denoising_enabled=True`, `max_threads=0` (= all cores), `noise_min_standard_deviation=0.25`,
  `noise_outline_size=5`, `noise_fade_radius=1`, `colored_images=False`, `filter_strength=10`,
  `color_filter_strength=10`, `template_window_size=7`, `search_window_size=21`.
  So: **strength knobs are profile ints with default 10; window sizes are profile fields fixed at
  7/21 by default and never exposed in the GUI** — the shipped parameter surface is exactly
  "enabled? + strength + color strength + outline + fade".
- The GUI only *surfaces* the step: `DenoiserConfig` is attached wholesale to the denoised-output and
  noise-mask ProcessOutputs (`pcleaner/gui/image_file.py:191, 310-334`), the review flow requests
  `denoised_output`/`denoise_mask` when enabled (`pcleaner/gui/mainwindow_driver.py:1745-1751`), requests
  are refused with an "Impossible Request" warning when the profile has it disabled
  (`pcleaner/gui/image_details_driver.py:433-446`), and the file table shows "boxes denoised / total"
  analytics (`pcleaner/gui/file_table.py:630-649`).
- Upstream semantics worth knowing: the denoiser targets masks in the std-dev band
  `> noise_min_standard_deviation` (`pcleaner/denoiser.py:54-59`); the config comment notes that when
  inpainting is enabled, the inpainter's threshold acts as the maximum for this band, beyond which masks
  hand off to the inpainter (`config.py:742-743`). 1-bit images skip denoising entirely
  (`denoiser.py:31-39`). Per box: crop → grow by `noise_outline_size` → fade by `noise_fade_radius` →
  denoise crop → `putalpha(faded)` → alpha-composite onto the page (`generate_noise_mask`,
  `image_ops.py:849-892` vendored; paste-back `denoiser.py:48, 61-74`).

## 3. RECOMMENDATION — global tool dialog parameter surface (D-4)

**Single Strength slider, 0–30, step 1, default 10, mapping `h = h_color = S`; window sizes hard-fixed at
7/21; color-vs-grayscale auto-detected per page.** No expert fields.

Justification:

- Panel Cleaner's own shipped surface is two strength ints (both 10) plus booleans; it never exposes the
  windows outside the profile file (§2). The windows are also the cost axis (§1: s=35 triples runtime) —
  exposing them invites a 30-second hang.
- `h` cost is flat (measured §1), so the slider is preview-friendly; and for scan grain the two strengths
  move together — on B/W pages `h_color` is nearly inert, on color pages coupling it to `h` matches the
  cv2 documented example pairing (h=10, hColor=10) and upstream's defaults.
- Rationale to record in the dialog tooltip: "Higher removes more grain/texture but can smear screentone;
  10 suits most scans."

Exact mapping (pure math in `manga_ai_studio/core/image_ops.py`, which today has rotate/crop/resize/
levels/curves but **no denoise** — function index at `core/image_ops.py:194-571`; imports are numpy+PIL
only, `:51-52`, Qt-free):

```python
def denoise_page(image_rgb, strength: int) -> np.ndarray:
    # image_rgb: (H,W,3) uint8 (canvas contract). S in [0..30].
    pil = Image.fromarray(image_rgb)
    if _is_grayscale_rgb(image_rgb):          # max|R-G|,|R-B|,|G-B| <= 1
        L = panelcleaner.image_ops.denoise(pil.convert("L"), False, strength, strength, 7, 21)
        return np.stack([np.array(L)] * 3, axis=-1)          # ~0.6 s full page
    out = panelcleaner.image_ops.denoise(pil, True, strength, strength, 7, 21)
    return np.array(out)                                      # ~1.3–3.0 s full page
```

This reuses the vendored primitive for both branches (D-1 discipline) and mirrors its exact call shape
(`panelcleaner/image_ops.py:793-807`).

**Dialog + wiring** (all template seams verified):

- New `gui/denoise_dialog.py` cloned from `gui/curves_dialog.py`: modal `QDialog`
  (`curves_dialog.py:424`), pure collector — it never mutates models and pushes no undo
  (`:383-390`); `result_values` carrier read after `exec() == Accepted`
  (`:463-469`, `:823-829`; the `result_values` name is load-bearing — `result` shadows
  `QDialog.result()`, STATE.md decision at line 265); single `_preview` driver
  (`:806-821`).
- `_on_denoise` in `main_window.py` clones `_on_curves` (`main_window.py:2041-2099`): gate on
  `self._op_running or self._current_page_index() is None` (`:2053`), detach the base with `.copy()`
  before opening (`:2057-2060`), preview through `canvas.set_image_from_numpy_preview(composed,
  capture_original=False)` (`:2064-2066`; bridge at `canvas.py:1137`), silent restore on Cancel
  (`:2068-2079`) and before Apply (`:2092`), then `_apply_geometry_op("denoise", geometry=False,
  transform_fn=..., flash="Denoise applied.")` — image-only, no mask/boxes, `geometry_altered` NOT set
  (`:1893-2002`, image-only precedent `:2094-2099`).
- Action: `action_denoise` created next to `action_curves` (`main_window.py:1509-1515`), added to the
  Tools→Image enablement loop (`:1873-1880` — gate `page_open and not self._op_running`, the same gate
  CONTEXT D-3 cites at ~1870; `_refresh_action_states` defined `:1686`), and mirrored into
  `EditSection` via `setDefaultAction` alongside the existing six (`_build_edit_section`
  `:528-564`, list `:545-552`; menu membership optional — note the project's menu-slimming precedent,
  `:1080-1084`, actions survive as state holders).

**Live preview cost (the one real divergence from Curves):** Curves previews instantly because its
compose is a LUT (`curves_dialog.py:816-821`); fastNlMeans is 3+ orders slower. Full-res colored preview
per slider tick (1.3–3.0 s, §1) is not interactive. Recommended: preview on a **downscale (long edge
≈ 800 px → ~0.3–0.7 s colored, ~0.1–0.2 s grayscale, §1)** with a **250–350 ms debounce QTimer**
(single-shot, restart on `valueChanged` — the dialog has no timer today, `curves_dialog.py` has zero
`QTimer` hits) and a "preview shown at reduced resolution" helper label; **Apply always computes at full
res** in `transform_fn` (which `_apply_geometry_op` already runs on the main thread synchronously —
acceptable at ~1.3–3.0 s worst case, matching the Resize/Curves sync-apply precedent; if that feels
long, the escape hatch is the existing Worker pattern, but sync keeps the one-undo-entry funnel intact).
Grayscale-detected pages preview in ~0.2 s even at half res.

## 4. RECOMMENDATION — post-inpaint toggle (D-1/D-2)

**What `_on_inpaint_finished` holds vs what the port needs.** The worker returns
`{"image": result_rgb, "bbox": (x,y,w,h)|None, "fill_count", "inpaint_count", "patch_count"}`
(`main_window.py:7130`; fill-only `:7032`; legacy `:6832`) — a full-page (H,W,3) **uint8** RGB array
(contract enforced in `core/inpaint_patching.py:444-446, 468-469`), plus the union bbox. The composite
inpaint mask `(H,W)` uint8 0/255 — `(manual | auto) & ~erase` (`main_window.py:6911-6919`) — **lives only
inside `_run_inpaint_task` and is not returned**. The canvas planes are consumed right after display
(`consume_mask_display()`, `main_window.py:7239`; canvas `:863`), so the finish handler cannot recover
"the area just inpainted" from the canvas. There is no box+MaskData model here: Manga AI Studio's
equivalent of Panel Cleaner's per-box mask is this single composite binary.

**Placement: denoise inside `_run_inpaint_task`, on the worker thread, immediately after
`inpaint_patches` returns (`main_window.py:7063-7065`), before the return at `:7130`.** Reasons: the mask
is in scope with zero new plumbing across the Worker boundary; `_on_inpaint_finished` stays a pure
display handler; Worker conventions are satisfied (QRunnable body touches only numpy/Python, no Qt —
`worker_thread.py:86-108`, docstring rule at `main_window.py:6773-6774`; `.copy()` at the boundary — the
return already does `result_rgb.copy()` at `:7130`); and the worker already reads the profile headlessly
with the same try/except pattern (`:6889-6893`). Skip entirely when `fill_only` (the inpaint binary is
zeroed at `:6925-6926` — nothing went through LaMa) and when the mask is empty (mirror the
`inpaint_patches` fast exit, `inpaint_patching.py:458-459`).

**Minimal port of the `denoise_page` flow, using the vendored ops:**

1. Grown mask: `mask_1bit = Image.fromarray(inpaint_binary)`, then vendored
   `grow_mask(mask_1bit, denoiser.noise_outline_size)` (`panelcleaner/image_ops.py:811-833`; default 5,
   `panelcleaner/config.py:743`) — same conv-kernel growth upstream uses.
2. Edge fade: `alpha = fade_mask_edges(grown, denoiser.noise_fade_radius)` (`:836-845`; default 1,
   `:744`) — "L" mask, 0–255.
3. Region-scoped denoise: crop the inpainted result around `bbox` padded by ≥ `search_window_size`
   (border windows truncate otherwise), build a PIL RGB crop, call the vendored
   `denoise(crop, colored=denoiser.colored_images, filter_strength, color_filter_strength, 7, 21)`
   (`:773-811`) — byte-for-byte upstream's `generate_noise_mask` inner call
   (`:880-886` upstream equivalent). With `colored_images=False` cv2 denoises the RGB planes per-channel
   (upstream passes RGB crops exactly this way), so color pages are safe without the flag.
4. Masked paste-back: `out = crop*alpha/255 + crop_original*(1-alpha/255)` (or PIL
   `crop_denoised.putalpha(faded)` + `paste(..., mask)`, the upstream shape, `:889-892`), write back into
   `result_rgb[bbox region]`, return. Cost scales with the inpainted region, not the page: measured
   730/314 ms for a 400×640 full-res crop (§1) — invisible next to LaMa itself. Whole-page fast-path
   inpaints (bbox ≈ page) cost the full 1.3–3.0 s.
5. Composite the finished image as today: `set_image_from_numpy(result_rgb, bbox=bbox)`
   (`main_window.py:7212`) already handles region compositing and the undo patch push
   (`:7189-7210, 7250-7256`) is unaffected because denoising happens before the result is emitted.

**Panel Cleaner flow elements with NO Manga AI Studio equivalent — and what to do:**

- **Box std-dev filter** (`denoiser.py:54-59`): drop. D-1's "which region" answer is the inpaint binary
  itself; Manga AI Studio already routed per-box fill-vs-inpaint via `mask_max_standard_deviation`
  (STATE.md line 332). `noise_min_standard_deviation` is NOT reused.
- **1-bit skip** (`denoiser.py:31-39`): replaced by the empty-mask/`fill_only` guards above; Manga AI
  Studio canvases are RGB uint8, mode "1" cannot occur.
- **MaskData JSON + `OutputPathGenerator` cache/save machinery** (`denoiser.py:19-24, 73-74`): drop —
  fully in-memory here; the noise-mask artifact has no consumer.
- **`max_threads` Pool** (`processing.py:433-440`): drop — single page, single Worker; cv2 already
  parallelizes internally (20 threads measured).
- **Mask scale-up factor** (`denoiser.py:41-46`): drop — the composite binary is born at page size.

**Which knobs the toggle reuses (D-2):** read `profile.denoiser` — `denoising_enabled` (the toggle state
itself), `filter_strength` (10), `color_filter_strength` (10), `noise_outline_size` (5),
`noise_fade_radius` (1), `colored_images` (False). All already exist in the vendored
`DenoiserConfig` (`panelcleaner/config.py:740-749`), already round-trip the INI
(`export_to_conf` writes the `[Denoiser]` section `:762-805`; Profile bundle includes it —
`self.denoiser.export_to_conf(...)` at `:1005` and import at `:1073`; `import_from_conf` reads it back
with default fallback `:825-841`) — **zero changes to config.py needed**. This is the same
"marked addition lives in the vendored config" precedent as `mask_dilation_radius` (STATE.md line 301),
except here nothing even needs adding.

**Widget + persistence (D-2, evidence):** the Detection settings section is
`DetectionSettingsBody` (`gui/tools_panel.py:165`) hosted in `CollapsibleSection("Detection settings",
..., settings_key="sidePanel/detectionExpanded")` (`main_window.py:486-508`). Its two persistence
patterns are cleanly split:

- **Values → profile INI.** Every quality knob flows `masker_values()` (field-keyed dict,
  `tools_panel.py:384-401`) → `setattr(profile.masker, ...)` → `_save_masker_profile()` →
  `profile_manager.save_profile(profile, "default")` → `Profile.safe_write` INI
  (`main_window.py:4606-4616`, `:4441-4453`; `config/profile_manager.py:31-39`). Startup population via
  `set_masker_values(profile..., blockSignals)` (`main_window.py:4401-4403`; `tools_panel.py:403-456`).
- **View-state → QSettings.** Only the section collapse (`sidePanel/detectionExpanded`,
  `main_window.py:498`, `_read_side_panel_expanded :4408-4428`) and the Detect Boxes toggle
  (`detectBoxesMode`, `:4430-4439`, `:4455-4464`) — and A7 explicitly locked Detect Boxes to QSettings
  *because it is a mode, not a quality knob* (`:4433-4434`; STATE.md line 314).

A "denoise after inpainting" toggle is a processing-quality knob → **profile INI pattern** (the dominant
one for this section's values): a `QCheckBox` row in `DetectionSettingsBody` (checkbox precedent:
`detect_checkbox`, `tools_panel.py:203-211`) wired like `masker_params_changed` → a handler that setattrs
`profile.denoiser.denoising_enabled` and calls a `_save_masker_profile`-shaped save; startup population
from `profile.denoiser` in the `:4401-4403` block. Default = vendored default `True`
(`panelcleaner/config.py:740`) — denoise is ON by default exactly as in Panel Cleaner, and a legacy INI
without a `[Denoiser]` section still yields True via the import fallback (`:825-841`). Optional (Claude's
discretion per CONTEXT): a small Strength spin (0–30, default 10) writing both `filter_strength` and
`color_filter_strength`; recommend checkbox-only first, strengths editable via the profile INI.

## 5. Pitfalls

1. **uint8 or nothing.** Both fastNlMeans variants raise `cv2.error` on float32 (measured, cv2 4.11 and
   4.13). Canvas numpy is already uint8; still, normalize with
   `np.ascontiguousarray(arr, dtype=np.uint8)` at the core-function entry.
2. **No BGR flip.** These functions are channel-order agnostic; the vendored primitive does
   `np.array(PIL)` in and `Image.fromarray` out with no `cvtColor` (`panelcleaner/image_ops.py:793-807`).
   Do not "fix" RGB→BGR — that would swap red/blue on paste-back.
3. **Grayscale dispatch gotchas.** `fastNlMeansDenoising` on a 3-channel input denoises per channel
   (upstream's own usage) — fine but 3× the work; converting to "L" first and stacking back is the fast
   path (§1). `Image.fromarray` on a 2-D result yields mode "L" — re-stack to (H,W,3) before returning to
   the canvas, which expects (H,W,3) (`inpaint_patching.py:434`, `main_window.py:6707`).
4. **GUI never blocks.** fastNlMeans is seconds-scale; it may run only (a) inside `_run_inpaint_task` on
   the QThreadPool Worker (`worker_thread.py:86-108`, dispatch precedent `main_window.py:6739-6744`) or
   (b) synchronously inside `_apply_geometry_op` on Apply — never in a preview tick. cv2 releases the GIL
   during compute, so the Worker path keeps the UI fully live. cv2's internal thread pool (20 here)
   already saturates the box; do not add a Pool.
5. **Preview cost.** See §3: debounce + downscale; full-res on Apply only. The capture-suppressed preview
   seam (`set_image_from_numpy_preview(..., capture_original=False)`, `canvas.py:1137`) prevents the
   Show-Original poisoning documented at length in `_on_curves` (`main_window.py:2068-2092`) — reuse it
   verbatim, including the Cancel/Apply restore of the detached base.
6. **Crop borders.** Windows truncate at crop edges; pad the post-inpaint crop by
   `search_window_size` (21) on each side so the pasted interior matches a whole-image result. Upstream
   sidesteps this only because its denoise unit is the box crop itself (`image_ops.py:849-892`).
7. **Alpha paste rounding.** The faded "L" mask is 0–255; composite in float and cast back, or use the
   PIL putalpha/paste path (upstream's exact semantics, `:889-892`). Never binarize the faded mask — the
   fade is the blend.
8. **Worker/result boundary discipline.** If the mask ever does cross into the finish handler instead,
   it must be `.copy()`-detached (Pitfall 2 is a house rule — STATE.md line 174; every bridge enforces
   it). The in-worker recommendation avoids the boundary entirely, and also dodges ordering traps:
   `consume_mask_display()` (`main_window.py:7239`) and `_consume_pagebox_fits()` (`:7248`) erase the
   mask state right after display.
9. **Persistence discipline (D-2).** Profile INI for the toggle/knobs (`profile.denoiser.*` — the fields
   already exist and round-trip, §4); QSettings only for view-state (`sidePanel/*Expanded` keys,
   `main_window.py:498, 556`). Do not mint a new QSettings key for a quality knob — that contradicts the
   section's dominant pattern and the A7 rationale (`:4433-4434`).
10. **numpy<2 pin.** The vendored package and the pin are load-bearing (`pyproject.toml`: "numpy<2 is
    pinned explicitly because PanelCleaner pins it"); keep any new core code numpy-1.x-safe (the pinned
    3.14.2 interpreter's own site-packages has numpy 2.3.5 — the app runs from `.venv`, which honors the
    pin; benchmark rows above show both environments for reference).
11. **fill-only runs.** `mode="fill_only"` results (`main_window.py:7032`) never touched LaMa — the
    denoise step must no-op there (check `inpaint_binary` emptiness, not the flag, to stay future-proof).
12. **Licensing.** Anything copied from upstream stays GPL v3 with the vendored-header convention
    (`panelcleaner/image_ops.py:1-7`; STATE.md line 368). Reusing the already-vendored functions avoids
    new licensing surface entirely.

## RESEARCH COMPLETE
