# Quick Task 260927-wl2: Add a global sharpen tool (edit-category popup dialog like Denoise/Curves) to restore edge crispness on scanned pages, complementing the Denoise tool - Context

**Gathered:** 2026-09-27
**Status:** Ready for research (parameter surface pending research + user ratification)

<domain>
## Task Boundary

One feature in Manga AI Studio: a **global sharpen tool** shaped exactly like
the Denoise tool (edit-category popup dialog, live preview, image-only undo
entry), for restoring edge crispness on scanned pages — the natural follow-up
to Denoise (denoise removes grain; sharpen restores the ink-edge crispness the
scan/denoise softened). Core math in `manga_ai_studio/core/image_ops.py`;
dialog + action wiring mirrors the Denoise seams at HEAD `f838e9a`.

</domain>

<decisions>
## Implementation Decisions

### D-1: Algorithm — edge-masked, thresholded unsharp masking (locked)
- Unsharp mask PLUS a difference threshold PLUS an edge mask, so sharpening
  lands on strong coherent ink edges and NOT on smooth paper or residual
  grain: `sharp = I + amount * mask * (I - G_sigma(I))` where the high-pass
  term is gated by the threshold (differences below threshold are not
  amplified) and by an edge mask derived from the image.
- User provided external advice (GPT-6 Sol) which is the source of truth for
  intent; distilled constraints:
  - Threshold exists so faint residual paper texture does not become
    conspicuous again (protects Denoise's work).
  - Edge mask targets surviving ink edges; smooth paper stays alone. NOT a
    wholesale high-frequency boost from the original scan (that reintroduces
    paper texture), NOT an unrestricted Laplacian/sharpen kernel (accentuates
    speckles, ringing, white rims around strokes).
  - Practical starting point at final pixel dimensions: Gaussian sigma
    ~0.6–1.0 px, amount ~0.4–0.8 (i.e. 40–80%), difference threshold ~4–10
    levels on 8-bit. Trial values, not gospel.
  - If edges gain white rims or strokes thicken unnaturally → reduce amount
    before touching radius (halo control).
  - Expectation limit (dialog copy may reflect this): sharpening steepens
    EXISTING edges; it cannot recreate geometry erased by denoising.
  - Reference semantics: ImageMagick `-unsharp 0x<sigma>+<amount>+<threshold>
    ` (threshold as fraction of channel range; 0.025 ≈ 6/255). Research must
    pin the exact mapping to the chosen implementation (PIL UnsharpMask
    radius/percent/threshold vs manual cv2 GaussianBlur compose).
- Research decides the concrete implementation path + edge-mask construction;
  user ratified the algorithm class, not the numerics.

### D-2: Parameter surface (RATIFIED after research — locked)
- **Expose all 4 parameters** (user: "let's expose all 4 parameters"):
  Amount % (QSpinBox 10–150, default 60), Radius ×0.1 px (5–25, default 8 =
  σ0.8), Threshold levels (0–25, default 6), Edge-mask preset combo
  Gentle/Balanced/Strong (default Balanced; floor 120/80/40). Mask
  normalization scale + soften stay internal constants. Defaults reproduce
  the CONTEXT ImageMagick baseline `0x0.8+0.6+0.025` exactly (RESEARCH §3).
- `result_values = (amount_pct, radius_x10, threshold, edge_choice)` —
  pure-int 4-tuple, Denoise carrier discipline; caller splats positionally
  into `sharpen_page(base, *dialog.result_values)`.
- **Color pages: LUMA-ONLY** (user: "luma-only") — compute D/gate/mask on
  Y = 0.299R+0.587G+0.114B, add the same high-pass to all three channels;
  grayscale auto-dispatch (max-channel-delta ≤ 1 → single-plane) transfers
  from Denoise verbatim. No chroma fringing by construction.
- Tooltips: Amount carries the halo rule (reduce Amount before Radius);
  Radius = halo axis; Threshold = grain guard; Edge mask = paper protection.
  No cost warning needed (sharpening ~113 ms full-page vs Denoise ~1.3 s).

### D-5: Undo-label fix (added to scope — user ratified)
- The research spotted that `denoise` is absent from `_undo_op_label`'s
  known-op tuple (main_window.py:5650-5651) — Denoise undo entries fall back
  to the generic "edit" label. In scope: add BOTH "denoise" and "sharpen"
  so flashes read like rotate/curves/resize.

### D-3: Placement (locked)
- Button **next to the Denoise tool**: `action_sharpen` as the Edit-section
  8th button (setDefaultAction parity), same enablement gate (page open, no
  async op), image-only geometry-free undo entry, no menu entry (D-09
  slimming precedent — image-op actions are state holders mirrored into
  EditSection only).
- Honest test updates required: the Edit-section tests currently pin SEVEN
  buttons (Denoise task moved six→seven); they go seven→eight here.

### Claude's Discretion
- Dialog internals: clone `gui/denoise_dialog.py` discipline (modal pure
  collector, `result_values`-style carrier, ~300 ms debounced downscaled
  preview, dark Curves QSS verbatim incl. the theme-contract pin lesson,
  finished-stops-timer fix). Naming: `gui/sharpen_dialog.py`,
  `action_sharpen`, `_on_sharpen`, flash "Sharpen applied.".
- Color vs grayscale dispatch: follow the Denoise precedent (auto-detect
  grayscale pages, cheaper single-plane path; sharpen on "L" restacked).
- Whether the edge mask should optionally see the pre-Denoise state — assume
  NO (tool operates on the current page like Curves/Denoise; it is the user's
  choice to run Sharpen after Denoise).
- uint8 safety: float intermediate, explicit clip on compose, no input
  mutation, `.copy()` at boundaries (house law).

</decisions>

<specifics>
## Specific Ideas

- GPT-6 Sol's workflow ordering (advisory, not enforced by code): keep the
  original scan untouched; correct background/illumination separately; denoise
  conservatively; THEN edge-masked thresholded sharpen; compare against the
  original at 100% zoom on faint details (eyelashes, lettering, screentone
  dots).
- Damage table (from the same advice): intact-but-soft edges → this tool;
  broken/faded strokes → revisit denoising (sharpening can't help); scanner
  blur → deconvolution is a different tool (out of scope here); screentones
  are artwork — the mask/threshold should not shred them (worth a test).
- ImageMagick baseline for comparison: `-unsharp 0x0.8+0.6+0.025`.
- Existing seams to reuse (all live at HEAD `f838e9a`): `core/image_ops.py`
  (`denoise_page` entry-normalization pattern; `panelcleaner.image_ops`
  primitives incl. Gaussian-based `fade_mask_edges`), `gui/denoise_dialog.py`
  (the now-canonical dialog template: debounce timer + finished-stop, dark
  QSS, result_values), `_on_denoise`/`action_denoise` wiring in
  `main_window.py`, EditSection button list (7th → 8th),
  `tests/test_gui_denoise_dialog.py` / `test_gui_edit_section.py` /
  `test_gui_image_dialogs.py` as test-shape templates (incl. the theme pin).

</specifics>

<canonical_refs>
## Canonical References

- User-provided GPT-6 Sol analysis (full text preserved in this session's
  discussion; distilled into D-1) — algorithm choice + constraints + starting
  values + expectation limits.
- ImageMagick `-unsharp` semantics (sigma/gain/threshold) — naming/mapping
  reference.
- Repo: `.planning/quick/260927-gde-port-panel-cleaner-s-post-inpaint-denois/`
  (RESEARCH/PLAN/SUMMARY — the sibling feature this mirrors), repo AGENTS.md
  (pinned interpreter), `.planning/STATE.md` (house decisions; D-09 at :345).

</canonical_refs>
