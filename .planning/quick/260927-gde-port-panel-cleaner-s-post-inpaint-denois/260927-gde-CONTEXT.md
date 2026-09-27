# Quick Task 260927-gde: Port Panel Cleaner's post-inpaint denoiser as a settings toggle + add a global image denoise tool (curves-tool style, edit category) for scanned grain/texture - Context

**Gathered:** 2026-09-27
**Status:** Ready for planning (Q4 pending research)

<domain>
## Task Boundary

Two features in Manga AI Studio (C:\Src\Manga AI Studio):

1. **Post-inpaint denoise toggle** — a settings toggle that, when inpainting
   finishes, denoises the area the inpainter just produced. Panel Cleaner
   semantics: NOT the user's mask planes — only the inpainter OUTPUT regions
   (grown around the inpainted text-mask areas, edge-faded, pasted back).
   Reference implementation: C:\Src\PanelCleaner\pcleaner\denoiser.py +
   pcleaner\image_ops.py (`denoise`, `generate_noise_mask`,
   `combine_noise_masks`, `fade_mask_edges`, `grow_mask`). The project already
   vendors this code: `pancleaner/` package inside the repo.
2. **Global denoise tool** — a new edit-category tool shaped like the Curves
   tool: popup window with denoise settings + live preview, applying through
   the same image-op undo path (`_on_curves` is the template). Target use:
   pages with grain/texture from paper scanning. Whole-image operation.

</domain>

<decisions>
## Implementation Decisions

### D-1: Post-inpaint denoise scope (locked)
- Toggle denoises ONLY the area just inpainted (the inpainter's output
  regions), following Panel Cleaner's `denoise_page` flow.
- It does NOT apply to or alter the user's mask planes — masks are inputs,
  not targets. User's exact words: "this does not apply to masks, only to
  inpainter output, check panelcleaner code for a better idea."
- Use the vendored `panelcleaner` package's existing ops (cv2.fastNlMeans
  family) rather than re-implementing. (Corrected per RESEARCH §0: package is
  `panelcleaner/`, not `pancleaner/`; it has primitives only — no
  `denoiser.py` — so the orchestration is adapted into Manga AI Studio code.)

### D-2: Toggle placement (locked)
- Right sidebar, Detection settings section, alongside the rest of the
  inpainting settings.
- Persistence must follow however the neighboring inpainting/detection
  settings persist (research to pin: INI Profile via ProfileManager vs
  QSettings — follow the dominant existing pattern of that section).

### D-3: Global denoise tool UI shape (locked)
- Curves-like popup window with denoise settings (per user: "similar to
  curves, a popup window with denoise settings").
- Lives in the Edit category (Edit menu + Edit section side-panel buttons),
  enabled iff a page is open AND no async op is running (same gate as
  Curves/Resize, main_window.py ~1870).
- Applies through the standard image-op undo path (same funnel as
  Rotate/Curves/Resize — core math in core/image_ops.py, GUI in
  main_window.py `_on_curves` pattern, dialog in gui/curves_dialog.py
  pattern).

### D-4: Parameter surface (RATIFIED after research — locked)
- **Global denoise tool dialog: expose the FULL fastNlMeans surface**, all
  with Panel Cleaner/vendored defaults: Strength (h, default 10), Color
  strength (h_color, default 10), Template window (default 7), Search window
  (default 21). User: "let's surface all parameters with the same default
  values." Grayscale→single-plane fast path stays automatic (not a user
  knob). Research §1/§3 constraints apply: search window is the cost axis
  (tooltip it), preview debounced + downscaled, full-res apply.
- **Post-inpaint toggle default: ENABLED** (matches vendored
  `denoising_enabled=True` and upstream behavior; the toggle exists mainly to
  turn it off).
- **Detection settings row: checkbox ONLY** — no strength spin. The
  post-inpaint path reads `profile.denoiser.filter_strength` /
  `color_filter_strength` etc. (INI-editable), per user: "no, let's stick to
  the defaults."

### Claude's Discretion
- Exact widget internals of the toggle row (checkbox + optional strength
  spinbox) to match existing Detection settings section styling.
- Whether the post-inpaint denoise runs inside the existing inpaint worker
  (same worker thread, sequential) or as a follow-up step in
  `_on_inpaint_finished` — must not block the GUI either way; follow the
  worker_thread.py conventions (no Qt objects in worker bodies; numpy/QImage
  `.copy()` at boundaries).
- Naming: menu labels, action names (`action_denoise…`), QSettings keys.
- Color vs grayscale dispatch: follow Panel Cleaner's `colored` branch logic.

</decisions>

<specifics>
## Specific Ideas

- Panel Cleaner reference flow (pcleaner/denoiser.py:12-79): filter boxes by
  std deviation > noise_min_standard_deviation → `generate_noise_mask` per
  box → `combine_noise_masks` → paste denoised result with the combined mask
  as alpha → save noise mask. 1-bit images are skipped (no noise).
- Core denoise primitive (pcleaner/image_ops.py:757): cv2.fastNlMeansDenoising
  (grayscale) / cv2.fastNlMeansDenoisingColored (color), params
  filter_strength, color_filter_strength, template_window_size (7),
  search_window_size (21).
- Panel Cleaner Denoiser config knobs (REAL names per RESEARCH §0 — upstream
  pcleaner/config.py:694-704, vendored panelcleaner/config.py:739-749):
  denoising_enabled (True), filter_strength (10), color_filter_strength (10),
  noise_outline_size (5), noise_fade_radius (1), colored_images (False),
  template_window_size (7), search_window_size (21). CONTEXT's earlier
  `denoise_level`/`mask_edge_fade` names were wrong — superseded by these.
- Manga AI Studio seams: `_on_inpaint_finished` (two worker call sites
  ~6623/~6741), `inpaint_patching.py` (patch loop owns the inpaint mask),
  `_build_edit_section` (main_window.py:528) for the Edit-section button,
  `_build_tools_menu` (~1311) / `_build_edit_menu` (~1023) for menu entries,
  `curves_dialog.py` as the dialog template, `core/image_ops.py` for pure
  math, `ProfileManager` (config/profile_manager.py) for INI persistence.

</specifics>

<canonical_refs>
## Canonical References

- C:\Src\PanelCleaner\pcleaner\denoiser.py — post-inpaint denoise orchestration
- C:\Src\PanelCleaner\pcleaner\image_ops.py — `denoise` primitive + mask ops
- C:\Src\PanelCleaner\pcleaner\config.py — Denoiser section defaults
- Repo AGENTS.md — pinned interpreter for pytest
- .planning/STATE.md — house decisions (serialization spelling, worker rules)

</canonical_refs>
