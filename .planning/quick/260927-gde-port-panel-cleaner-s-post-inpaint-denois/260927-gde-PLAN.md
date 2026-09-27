---
task: 260927-gde
title: Port Panel Cleaner's post-inpaint denoiser as a settings toggle + global image denoise tool
mode: quick-full
validated: true
interpreter: C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe
suite_baseline: 1565
must_haves:
  truths:
    - "Post-inpaint denoise targets ONLY the inpainter's output regions (grown composite inpaint binary, edge-faded, masked paste-back); it never writes the user's mask planes (D-1)."
    - "The toggle lives in DetectionSettingsBody as a checkbox-only row, persists via profile INI (profile.denoiser.denoising_enabled through _save_masker_profile), defaults True, and no new QSettings key is minted (D-2, Pitfall 9)."
    - "The in-worker denoise runs inside _run_inpaint_task on the worker thread after inpaint_patches returns and before the :7130 return — never in _on_inpaint_finished, never on the GUI thread, and it no-ops on fill_only/empty masks."
    - "The global tool is a modal collector dialog exposing the FULL fastNlMeans surface (Strength 10, Color strength 10, Template window 7, Search window 21), with debounced downscaled preview and full-res apply through _apply_geometry_op as ONE image-only, geometry-free undo entry (D-3/D-4)."
    - "All fastNlMeans math routes through the vendored panelcleaner.image_ops primitives (denoise/grow_mask/fade_mask_edges); zero changes to panelcleaner/config.py."
    - "Every new core function is uint8-safe at entry (np.ascontiguousarray uint8), never mutates its inputs, and performs no BGR flip."
    - "Full pytest suite via the pinned interpreter collects >= 1565 + 25 new tests with no new failures beyond the 2 known environmental ones."
  artifacts:
    - ".planning/quick/260927-gde-port-panel-cleaner-s-post-inpaint-denois/260927-gde-PLAN.md"
    - ".planning/quick/260927-gde-port-panel-cleaner-s-post-inpaint-denois/260927-gde-SUMMARY.md"
    - "manga_ai_studio/core/image_ops.py (denoise_page + denoise_inpaint_region added)"
    - "manga_ai_studio/gui/denoise_dialog.py (new)"
    - "manga_ai_studio/gui/tools_panel.py (denoise toggle row)"
    - "manga_ai_studio/gui/main_window.py (toggle wiring + in-worker call + action_denoise + _on_denoise)"
    - "manga_ai_studio/gui/side_panel.py (EditSection carries a 7th action)"
  key_links:
    - "panelcleaner/image_ops.py:773 (denoise), :811 (grow_mask), :836 (fade_mask_edges) — vendored primitives, byte-identical to upstream"
    - "panelcleaner/config.py:739-749 (DenoiserConfig defaults), :762-805 (INI export), :825-841 (import fallback) — zero changes needed"
    - "manga_ai_studio/gui/main_window.py:6911-6926 (composite inpaint binary + fill_only zeroing), :7063-7065 (inpaint_patches call), :7130 (worker return)"
    - "manga_ai_studio/gui/main_window.py:1509-1523 (action creation), :1873-1880 (enablement loop), :2041-2099 (_on_curves template), :545-552 (EditSection setDefaultAction list)"
    - "manga_ai_studio/gui/tools_panel.py:165/203-211 (DetectionSettingsBody + checkbox precedent), :384-401 (masker_values)"
    - "manga_ai_studio/gui/main_window.py:4401-4403 (startup population), :4441-4453 (_save_masker_profile), :4606-4616 (_on_masker_params_changed)"
    - "manga_ai_studio/gui/curves_dialog.py:424 (modal), :463-469 (result_values carrier), :806-829 (_preview + _on_apply template)"
---

# Quick Task 260927-gde: Post-inpaint denoise toggle + global denoise tool

## Objective

Port Panel Cleaner's post-inpaint denoiser into Manga AI Studio as (1) a Detection-settings
toggle that denoises ONLY the just-inpainted regions inside the inpaint worker (grown mask +
edge fade + masked paste-back, vendored `panelcleaner` ops, profile-INI persistence, default
ON), and (2) a global whole-image Denoise tool shaped like the Curves tool — a modal popup
dialog exposing the full fastNlMeans parameter surface with debounced downscaled preview,
applying through the standard image-op undo funnel with core math in `core/image_ops.py`.

## Context (verified anchors)

- **Vendored package is `panelcleaner/` at repo root; it has primitives only — NO
  `denoiser.py`.** `denoise` at `panelcleaner/image_ops.py:773` (cv2.fastNlMeansDenoisingColored
  for `colored=True`, per-channel plain variant otherwise; PIL in, PIL out, no cvtColor),
  `grow_mask` :811 (conv-kernel growth), `fade_mask_edges` :836 (GaussianBlur, returns "L").
  The `denoise_page` orchestration must be adapted into Manga AI Studio code (RESEARCH §0).
- **`DenoiserConfig` already exists and round-trips the INI** (`panelcleaner/config.py:739-749`;
  export :762-805, import-with-fallback :825-841, `fix()` clamps :846-849): `denoising_enabled=True`,
  `filter_strength=10`, `color_filter_strength=10`, `noise_outline_size=5`, `noise_fade_radius=1`,
  `colored_images=False`, `template_window_size=7`, `search_window_size=21`. **Zero config.py changes.**
- **The composite inpaint mask exists only inside `_run_inpaint_task`** (main_window.py:6911-6919,
  `(manual | auto) & ~erase`; zeroed at :6925-6926 when `fill_only`). The worker returns
  `{"image": result_rgb.copy(), "bbox", ...}` at :7130; `inpaint_patches` is called at
  :7063-7065. The worker already reads the profile headlessly with try/except (:6889-6893).
  → the denoise call goes there, on the worker thread, before the return.
- **Dialog template** `gui/curves_dialog.py`: modal `setModal(True)` :424; pure collector, no
  model mutation; `result_values` carrier :463-469 (name is load-bearing — `result` shadows
  `QDialog.result()`); `_preview` driver :806-821; `_on_apply` stores + accepts :823-829.
  No QTimer exists — the debounce is new.
- **`_on_curves`** main_window.py:2041-2099: gate `self._op_running or self._current_page_index()
  is None` :2053; `base = canvas.get_image_numpy().copy()` :2057-2060; preview via
  `canvas.set_image_from_numpy_preview(composed, capture_original=False)` :2064-2066; silent
  capture-suppressed restore on Cancel :2078 and before Apply :2092; then
  `_apply_geometry_op("curves", geometry=False, transform_fn=..., flash=...)` :2094-2099
  (image-only, `geometry_altered` NOT set).
- **Action wiring**: creation next to `action_curves`/`action_resize` :1509-1523; enablement
  loop `page_open and not self._op_running` :1873-1880; `EditSection(...)` setDefaultAction
  list :545-552 (class at `gui/side_panel.py:203`).
- **Detection settings**: `DetectionSettingsBody` tools_panel.py:165; checkbox precedent
  `detect_checkbox` :203-211; `masker_values()` :384-401; `set_masker_values` :403+ (blockSignals
  list :425). Persistence: handlers :4441-4453 (`_save_masker_profile`) + :4606-4616
  (`_on_masker_params_changed`); startup population :4401-4403.
- **fastNlMeans constraints** (RESEARCH §1/§5): uint8 input mandatory (float32 raises cv2.error);
  search window is the cost axis (s=35 ≈ 3× s=21); grayscale pages get a ~2-5× fast path via
  "L" single-plane denoise + restack; no BGR flip; pad region crops by ≥ search_window_size
  or border windows truncate; blend the faded "L" mask in float, never binarize it.
- **House laws**: one serialization spelling; `.copy()`-detach pixels crossing signals/threads;
  GUI tests never enter native modal loops or rely on pre-show viewport widths; box removal
  only via `EditorCanvas._detach_and_retire` (untouched here); menu-slimming precedent
  (STATE.md:345) — image-op QActions live as state holders mirrored into EditSection.

<threat_model>
ASVS Level 1, block threshold high. This is a code-internal desktop GUI feature integrating no
external service, no network API, and no untrusted input — the only external data is
user-opened image files already mediated by the existing loaders, and all new math operates on
in-memory uint8 arrays produced by those loaders. No new attack surface; threat model N/A
beyond the existing file-loading boundaries.
</threat_model>

## Ordering constraints

- **Task 1 first** (pure core ops). **Task 2 and Task 3 both depend on Task 1** (`denoise_page`,
  `denoise_inpaint_region`). **Task 2 and Task 3 are otherwise independent** — either may land
  second; they touch disjoint GUI surfaces (Detection settings + inpaint worker vs. dialog +
  action wiring) and only share `main_window.py` in non-overlapping regions.
- Test-first: each task commits its RED tests, then the implementation that turns them GREEN.

---

## Task 1 — Core denoise ops in `manga_ai_studio/core/image_ops.py` (test-first)

**Files**
- `manga_ai_studio/core/image_ops.py` (modify)
- `tests/test_core/test_image_ops.py` (modify — append denoise battery)

**Action**
1. Add a top-level import `from panelcleaner import image_ops as _pc_image_ops` (Qt-free; cv2 +
   numpy + PIL only — preserves the module's headless purity; numpy-1.x-safe code only).
2. `denoise_page(image_rgb, strength: int, color_filter_strength: int | None = None,
   template_window_size: int = 7, search_window_size: int = 21) -> np.ndarray` — whole-image
   tool math (D-3/D-4). `color_filter_strength=None` (default) keeps the h = h_color =
   strength coupling; an explicit value denoises chroma independently on the colored path
   (grayscale pages have no chroma — the parameter is unused there). This positional order
   (strength, color_filter_strength, template_window_size, search_window_size) is the
   CONTRACT Task 3's `denoise_page(base, *dialog.result_values)` splat depends on:
   result_values = (strength, color_strength, template_window, search_window).
   - Normalize entry: `arr = np.ascontiguousarray(image_rgb, dtype=np.uint8)` (Pitfall 1 —
     cv2 raises on float32); `strength = max(0, int(strength))`; `strength == 0` → return
     `arr.copy()` unchanged.
   - Grayscale auto-dispatch (RESEARCH §1/§3): when `max(|R-G|, |R-B|, |G-B|) <= 1` over the
     page, convert to PIL "L", call `_pc_image_ops.denoise(pil_l, False, strength, strength,
     template_window_size, search_window_size)`, restack the 2-D result to `(H, W, 3)`
     (Pitfall 3 — canvas contract is (H,W,3), `inpaint_patching.py:434`). Otherwise call
     `_pc_image_ops.denoise(Image.fromarray(arr), True, strength,
     strength if color_filter_strength is None else color_filter_strength, template, search)`
     (the color-preserving CIELAB variant).
   - NO BGR flip anywhere (Pitfall 2). Returns a new array; input never mutated.
3. `denoise_inpaint_region(image_rgb, inpaint_binary, filter_strength: int = 10,
   color_filter_strength: int = 10, colored_images: bool = False, outline_size: int = 5,
   fade_radius: int = 1, template_window_size: int = 7, search_window_size: int = 21)
   -> tuple[np.ndarray, tuple[int, int, int, int] | None]` — the adapted `denoise_page` flow
   for post-inpaint regions (D-1, RESEARCH §4):
   - Empty-mask guard: `inpaint_binary` all-zero → `(arr.copy(), None)` (fill-only/no-LaMa
     runs, Pitfall 11; replaces upstream's 1-bit skip).
   - Grow: `grow_mask(Image.fromarray(binary), outline_size)`; fade:
     `alpha = fade_mask_edges(grown, fade_radius)` (the faded "L" mask IS the blend — never
     binarize, Pitfall 7).
   - Region: bbox from `alpha > 0` (`np.nonzero`, computed HERE in core — `compute_mask_bbox`
     lives in the GUI file, do not import it), padded by `search_window_size` on each side and
     clipped to page bounds (Pitfall 6 — border windows truncate otherwise).
   - Denoise the RGB crop via `_pc_image_ops.denoise(crop_pil, colored_images,
     filter_strength, color_filter_strength, template_window_size, search_window_size)`
     (byte-for-byte upstream's `generate_noise_mask` inner call shape).
   - Masked paste-back in float: `out = crop_denoised*(alpha/255) + crop_orig*(1-alpha/255)`,
     round, cast uint8, write into a copy of the page; return `(new_page, (x, y, w, h))`.
   - Input arrays never mutated (worker/result boundary discipline — the worker's return
     already `.copy()`-detaches at :7130).
4. Tests (RED first, in `tests/test_core/test_image_ops.py`, small 64-128px seeded-noise
   fixtures so the suite stays fast; exercise the REAL vendored functions — no mocking of
   `panelcleaner.image_ops` per the 01-07 gap-closure discipline):
   - `test_denoise_page_grayscale_auto_dispatch_restacks_single_plane` — flat-gray + seeded
     grain: output shape (H,W,3) uint8, channels remain identical to each other, flat-region
     noise std strictly reduced.
   - `test_denoise_page_color_page_takes_colored_path` — per-channel-distinct noise page:
     output differs from the "L"-restacked path and channels stay uint8/shape-preserved.
   - `test_denoise_page_float_input_is_normalized_without_error` — float64 input in [0,255]
     → uint8 out, no cv2.error (Pitfall 1).
   - `test_denoise_page_strength_zero_returns_unchanged_copy` — identity, and mutating the
     result does not affect the input (copy semantics).
   - `test_denoise_inpaint_region_empty_mask_is_noop` — all-zero mask → byte-identical copy,
     bbox None (fill-only contract).
   - `test_denoise_inpaint_region_touches_only_grown_region_and_blends_edges` — pixels far
     outside the grown mask byte-identical to input; mask core changed; input array untouched.
   - `test_denoise_inpaint_region_interior_matches_whole_image_denoise` — the Pitfall-6 pin:
     on a grayscale grain page, mask-core pixels equal `denoise_page` output byte-for-byte
     (fastNlMeans is deterministic; proves the ≥search-window padding).
   - `test_denoise_inpaint_region_colored_flag_threads_to_vendor` — `colored_images=True`
     on a color page yields the CIELAB-variant result (differs from the per-channel default).

**Verify**
```
"C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe" -m pytest tests/test_core/test_image_ops.py -q
"C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe" -m pytest tests/test_core -q
```
RED → GREEN: the 8 new tests fail with ImportError/AttributeError before implementation, pass after.

**Done**
- [ ] `denoise_page` + `denoise_inpaint_region` exist in `core/image_ops.py`, Qt-free, numpy-1.x-safe, delegating all cv2 work to `panelcleaner.image_ops`.
- [ ] All 8 new tests pass via the pinned interpreter; `tests/test_core` green.
- [ ] No `.copy()`/mutation violations: inputs byte-identical after every call (asserted in tests).
- [ ] Commits: `test(quick-260927-gde): ...` (RED) then `feat(quick-260927-gde): core denoise ops ...`.

---

## Task 2 — Post-inpaint toggle (Detection settings + in-worker denoise)

**Files**
- `manga_ai_studio/gui/tools_panel.py` (modify — toggle row)
- `manga_ai_studio/gui/main_window.py` (modify — wiring, startup population, in-worker call)
- `tests/test_gui_detection_settings.py` (modify + add)
- `tests/test_inpainting/test_inpaint_gui.py` (modify — append worker tests)

**Action**
1. `DetectionSettingsBody` (tools_panel.py, beside the `detect_checkbox` precedent :203-211):
   a new `QCheckBox("Denoise after inpainting")` row — checkbox ONLY, no strength spin (D-4);
   default `setChecked(True)` (vendored default, `panelcleaner/config.py:740`); tooltip states
   it cleans only the freshly inpainted regions (inpainter output, never the mask planes) and
   that strength knobs live in the profile INI (`[Denoiser]`). New signal
   `denoise_enabled_changed = Signal(bool)` connected to `toggled`; the checkbox joins the
   `set_masker_values` blockSignals list (:425 pattern) and gains
   `set_denoise_enabled(bool)`; update the existing row-enumeration test for the new row.
2. `MainWindow` wiring (mirror `_on_detect_boxes_changed`/`_on_masker_params_changed`
   :4606-4616 and `_save_masker_profile` :4441-4453): connect
   `detection_body.denoise_enabled_changed` → `_on_denoise_enabled_changed(checked)` →
   `setattr(profile.denoiser, "denoising_enabled", checked)` + `self._save_masker_profile()`.
   Startup: in the :4401-4403 block, populate from
   `profile.denoiser.denoising_enabled` (a legacy INI without `[Denoiser]` yields True via the
   vendored import fallback :825-841). NO QSettings key (D-2, Pitfall 9 — quality knob, not
   view-state).
3. In-worker denoise in `_run_inpaint_task`, immediately after the successful
   `inpaint_patches` call (:7063-7065), before the return (:7130) — on the worker thread, no
   Qt objects (Worker conventions, `worker_thread.py:86-108`; dispatch precedent :6739-6744):
   - Read the toggle + knobs with the same try/except pattern the worker already uses for the
     profile (:6889-6893): `denoiser_cfg = self._profile...denoiser` guarded; on failure or
     `denoising_enabled=False` → skip entirely.
   - Guards BEFORE denoising: skip when `fill_only` and, future-proof per Pitfall 11, when
     `inpaint_binary` has no nonzero pixels (`np.any`) — the fill-only return at :7032 never
     reaches here but the empty-mask check stands alone.
   - Call `denoise_inpaint_region(result_rgb, inpaint_binary, filter_strength=...,
     color_filter_strength=..., colored_images=..., outline_size=noise_outline_size,
     fade_radius=noise_fade_radius)` (Task 1 helper) inside try/except Exception → loguru
     warning + keep the undenoised result (a denoise hiccup must never fail a finished
     inpaint); reassign `result_rgb` from the returned array. The composite inpaint binary is
     in scope here — zero new plumbing across the Worker boundary, and `_on_inpaint_finished`
     stays a pure display handler (RESEARCH §4). Masks are inputs, not targets (D-1): nothing
     in this path writes `canvas` planes or `PageBox` fit data.
   - Composite/undo paths downstream (`set_image_from_numpy(..., bbox=...)` :7212, undo push
     :7189-7210/:7250-7256) are untouched — denoising happens before the result is emitted.
4. Tests (RED first):
   - `tests/test_gui_detection_settings.py`:
     - `test_detection_settings_has_denoise_toggle_default_on` — checkbox exists in
       DetectionSettingsBody, checked True, tooltip mentions inpainted regions + INI strengths.
     - `test_denoise_toggle_round_trips_through_profile_ini` — toggle off → handler fires →
       `profile.denoiser.denoising_enabled is False` → `save_profile` → fresh `ProfileManager`
       load reads False; toggle back on → True (D-2 INI pattern, NOT QSettings).
     - `test_denoise_toggle_populated_from_profile_at_startup` — profile with
       `denoising_enabled=False` → window's checkbox unchecked after the :4401-4403 populate.
     - UPDATE the existing widget-enumeration test (+1 row) — keep its row-count contract honest.
   - `tests/test_inpainting/test_inpaint_gui.py` (real-function tests on tiny synthetic pages
     with the `_FakeInpaintModel` fixture family; denoise on ≤128px is milliseconds):
     - `test_inpaint_worker_denoises_inpaint_region_when_enabled` — seeded grain page, toggle
       on: worker output differs from a toggle-off run inside the inpainted region and is
       byte-identical far outside it.
     - `test_inpaint_worker_fill_only_run_skips_denoise` — `fill_only=True` → output
       byte-identical to the legacy fill-only result (guard proves no-op).
     - `test_inpaint_worker_toggle_off_is_byte_identical_to_legacy` — disabled → byte-identical
       to pre-task behavior (no accidental denoise on the default-off test path).
     - `test_inpaint_worker_denoise_failure_keeps_inpaint_result` — `monkeypatch` of
       `manga_ai_studio.core.image_ops.denoise_inpaint_region` to raise (propagation-guard-style
       wiring pin, the 01-07-sanctioned patch target) → worker still returns the inpainted page.

**Verify**
```
"C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe" -m pytest tests/test_gui_detection_settings.py tests/test_inpainting/test_inpaint_gui.py -q
"C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe" -m pytest tests/test_core/test_image_ops.py -q
```

**Done**
- [ ] Checkbox-only toggle in Detection settings, default ON, persisted to the profile INI `[Denoiser] denoising_enabled`, no new QSettings key; startup population works.
- [ ] Denoise runs inside `_run_inpaint_task` on the worker thread with fill_only/empty-mask guards and failure fallback; `_on_inpaint_finished` untouched.
- [ ] User mask planes and PageBox fit data provably untouched by the denoise path (D-1).
- [ ] `panelcleaner/config.py` diff is empty; 7 new tests green via the pinned interpreter.
- [ ] Commits: `test(quick-260927-gde): ...` (RED) then `feat(quick-260927-gde): post-inpaint denoise toggle ...`.

---

## Task 3 — Global Denoise tool (dialog + action wiring, curves-style)

**Files**
- `manga_ai_studio/gui/denoise_dialog.py` (new — clone shape from `gui/curves_dialog.py`)
- `manga_ai_studio/gui/main_window.py` (modify — `action_denoise`, `_on_denoise`, enablement, EditSection)
- `manga_ai_studio/gui/side_panel.py` (modify — `EditSection` carries a 7th action)
- `tests/test_gui_denoise_dialog.py` (new)
- `tests/test_gui_edit_section.py` (modify + add)
- `tests/test_gui_image_dialogs.py` (modify — append `_on_denoise` tests)

**Action**
1. `DenoiseDialog(QDialog)` in `gui/denoise_dialog.py`, cloned from `curves_dialog.py`'s
   collector discipline: modal (`setModal(True)`, :424 precedent), never mutates models, pushes
   no undo. FULL fastNlMeans surface as labeled spin rows (D-4): Strength (h) 0-30 default 10,
   Color strength (h_color) 0-30 default 10, Template window 3-15 odd default 7, Search window
   5-35 odd default 21 — search-window tooltip carries the cost warning (RESEARCH §1: the
   performance axis). `result_values = (strength, color_strength, template_window,
   search_window)` stored on Apply (:823-829 shape; the `result_values` name is load-bearing,
   STATE.md:265).
   Live preview diverges from Curves by necessity (LUT vs seconds-scale fastNlMeans, RESEARCH
   §3): a single-shot `QTimer` (~300 ms debounce, restart on any `valueChanged`) renders the
   preview on a DOWNSCALED copy (long edge ≈ 800 px) via `image_ops.denoise_page`, firing the
   `preview_callback` with the composed frame; a small "Preview shown at reduced resolution"
   label. Full-res compute happens ONLY in the caller's `transform_fn` on Apply. No preview
   work in any spin's immediate slot.
2. `MainWindow` wiring:
   - `action_denoise = QAction("Denoise…", self)` created beside `action_curves` (:1509-1523
     pattern), `triggered → _on_denoise`, `setEnabled(False)`.
   - **Decision — no Tools-menu membership:** D-3's "edit category" resolves to the project's
     current post-09-03 shape, where image-op QActions are deliberate state holders mirrored
     into the Edit section via `setDefaultAction` (D-09 menu slimming, STATE.md:345;
     `main_window.py:1546-1553`; `tests/test_gui_edit_section.py:276`
     `test_tools_menu_no_longer_lists_image_entries` locks the slimmed Tools menu). Adding a
     Tools→Image entry would reverse a locked house decision and break that test. Wiring is:
     creation + enablement loop + EditSection button.
   - Add `self.action_denoise` to the `page_open and not self._op_running` enablement tuple
     (:1873-1880 — same gate as Curves/Resize, D-3).
   - `EditSection` (side_panel.py:203) gains `action_denoise` as a 7th `setDefaultAction`
     button; update `_build_edit_section`'s call (:545-552). Enablement/tooltip inheritance
     stays free (09-03 contract).
   - `_on_denoise` clones `_on_curves` (:2041-2099): gate :2053; `base = canvas.get_image_numpy().copy()`
     :2057-2060; open `DenoiseDialog(self, page_image=base, preview_callback=lambda composed:
     self.canvas.set_image_from_numpy_preview(composed, capture_original=False))` :2064-2066
     (capture-suppressed preview seam, canvas.py:1137 — never poisons the Show-Original
     baseline); Cancel → silent capture-suppressed restore of `base.copy()` :2078; Accepted →
     restore base again :2092 (undo "before" = true pre-op image), then
     `transform_fn` returns `(image_ops.denoise_page(base, *dialog.result_values), None, None)`
     (None mask/boxes → image-only) via `_apply_geometry_op("denoise", geometry=False,
     transform_fn=..., flash="Denoise applied.")` — `geometry_altered` NOT set.
3. Tests:
   - `tests/test_gui_denoise_dialog.py` (new; qtbot; never `exec()` — `show()`/direct method
     calls only per the no-native-modal-loop house law):
     - `test_denoise_dialog_defaults_expose_full_surface` — four spins at 10/10/7/21 (D-4).
     - `test_denoise_dialog_apply_stores_result_values` — set spins (e.g. 12/8/5/15), Apply →
       `result_values == (12, 8, 5, 15)` and dialog accepted.
     - `test_denoise_dialog_preview_is_debounced_and_downscaled` — recording
       `preview_callback`; two rapid value changes → exactly one preview after the debounce
       window; frame's long edge ≤ ~800 px on a large input (RESEARCH §3 contract).
     - `test_denoise_dialog_is_pure_collector` — dialog holds the caller's page image
       unmutated and mutates no external state on reject.
   - `tests/test_gui_edit_section.py`:
     - UPDATE `test_edit_body_is_two_column_grid_of_six_text_buttons` → seven buttons, rows
       {0,1,2,3}, cols {0,1} (honest contract update, not a weaken).
     - UPDATE `test_all_six_buttons_start_disabled_then_follow_gating` to include the denoise
       button's gating parity.
     - NEW `test_denoise_button_default_action_is_action_denoise` (setDefaultAction identity).
     - NEW `test_denoise_button_click_reaches_on_denoise` (click → handler invoked, dialog
       monkeypatched — no native loop).
   - `tests/test_gui_image_dialogs.py` (mirroring the `_on_curves` MainWindow handler tests in
     `tests/test_gui_curves_dialog.py:654-850`):
     - `test_on_denoise_apply_pushes_one_image_only_entry` — with a page open and the dialog
       class monkeypatched to return fixed `result_values`, Apply → exactly ONE image-only
       undo entry, flash "Denoise applied.", mask/boxes untouched, `geometry_altered` not set.
     - `test_on_denoise_cancel_restores_base_silently` — Cancel → pre-dialog pixels restored
       capture-suppressed, zero undo entries.
     - `test_on_denoise_gated_without_page_or_during_op` — early return when
       `_current_page_index() is None` or `_op_running` (action + handler both dark).
     - `test_on_denoise_apply_passes_result_values_to_denoise_page` — with the dialog
       monkeypatched to fixed `result_values`, assert the `transform_fn` hands EXACTLY those
       four values to `manga_ai_studio.core.image_ops.denoise_page` (full-res apply passes
       dialog values through to core math, pinning the D-4 parameter passthrough end-to-end).

**Verify**
```
"C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe" -m pytest tests/test_gui_denoise_dialog.py tests/test_gui_edit_section.py tests/test_gui_image_dialogs.py -q
"C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe" -m pytest tests/test_gui_curves_dialog.py -q
```

**Done**
- [ ] `gui/denoise_dialog.py` exists: modal pure collector, full 4-param surface with D-4 defaults, `result_values` carrier, debounced downscaled preview, full-res apply in the caller.
- [ ] `action_denoise` gated with the Curves/Resize loop, mirrored into EditSection as the 7th button; Tools menu stays slimmed (D-09 precedent preserved).
- [ ] `_on_denoise` applies ONE image-only geometry-free undo entry; Cancel restores silently; preview never poisons the Show-Original baseline.
- [ ] 10 new tests + 2 honest test updates green via the pinned interpreter; existing curves-dialog tests untouched and green.
- [ ] Commits: `test(quick-260927-gde): ...` (RED) then `feat(quick-260927-gde): global denoise tool ...`.

**Deviation notes**
- No Tools-menu or Edit-menu membership by design — D-09 menu slimming (STATE.md:345) keeps
  image-op actions as EditSection state holders only; the executor must repeat this in
  SUMMARY.md deviations.

---

## Ledger note (expected test-count growth)

New test functions specified: Task 1 = 8, Task 2 = 7, Task 3 = 10 (4 dialog + 2 NEW
edit-section + 4 handler) → **+25**.
Expected suite after execution: **1565 → ~1590 collected** (ledger entry: `suite ≈1590 = 1565 + 25`,
plus 2 known environmental flakes unchanged). Two existing tests are honestly updated, not added
(detection-settings row enumeration; Edit-section grid/gating six→seven).
