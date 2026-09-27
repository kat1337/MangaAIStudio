# 260927-gde — Post-Execution Code Review (gsd-code-reviewer, quick depth)

Scope: `git diff 4c033c8..788efb9` — denoise_page / denoise_inpaint_region (core/image_ops.py),
DenoiseDialog (new), _on_denoise + in-worker post-inpaint denoise + [Denoiser] toggle persistence
(main_window.py), EditSection 7th button (side_panel.py), DetectionSettingsBody toggle
(tools_panel.py), and six test files. Advisory; nothing here blocks.

Verification run at HEAD (788efb9), pinned interpreter:
`pytest tests/test_core/test_image_ops.py tests/test_gui_denoise_dialog.py
tests/test_gui_image_dialogs.py tests/test_gui_edit_section.py
tests/test_gui_detection_settings.py tests/test_inpainting/test_inpaint_gui.py -q`
→ **100 passed in 7.44s**. House-law spot checks: `git diff 4c033c8..788efb9 -- panelcleaner/`
is empty; worker body has no Qt objects; pixels cross the Worker signal as fresh arrays
(`denoise_inpaint_region` always returns `arr.copy()`-based output; input never mutated —
`ascontiguousarray` may alias but only read-only views are taken); no BGR flips
(`Image.fromarray(..., "RGB")` symmetric in/out of the vendored cv2 call); uint8 normalization
at every cv2 boundary via `_denoise_entry`; all new GUI tests use `show()` + direct calls or
monkeypatched `exec` — no native modal loops; the 6→7 edit-section test updates are honest
contract changes, not weakening.

## Findings

### MAJOR

**M-1 — Debounce timer is never stopped on close: an orphan preview render fires AFTER the
dialog closes and can overwrite the canvas (Apply or Cancel path).**
`manga_ai_studio/gui/denoise_dialog.py:95` connects the single-shot `_preview_timer` to
`_render_preview_now`, and nothing stops it on `accept()`/`reject()` (`_on_apply` at
:230 and the button wiring at :176 only store/accept). Reproduction: change any spin, then hit
Enter (the default Apply button) or Esc within 300 ms. `exec()` returns immediately; `_on_denoise`
(main_window.py:2106/2092) restores the base and/or commits the full-res result; when control
returns to the event loop the still-armed timer fires `_render_preview_now` →
`preview_callback(composed)` (:228) → `canvas.set_image_from_numpy_preview(...)` at
main_window.py:2078 — painting an ~800 px DOWNSCALED preview over the just-applied full-res
result (or over the freshly restored base on Cancel). The dialog wrapper stays alive (parented
to MainWindow), so the fire is real, and the callback guard (:215) doesn't check visibility.
Undo/ImageFile state stays correct; the display is wrong until the next page event.
Suggested fix: `self._preview_timer.stop()` on dialog finish (connect `self.finished` to
`self._preview_timer.stop()`, or stop it at the top of `_on_apply`), and/or guard
`_render_preview_now` with `if not self.isVisible(): return`.

### MINOR

**m-1 — Denoiser-config read in the worker can leave locals partially bound on failure.**
`manga_ai_studio/gui/main_window.py:7192-7199`: the `try` parses `enabled` first, then
`strength`, `color_strength`, `colored`, `outline`, `fade`. If an attribute exists but
normalization raises (e.g. `int(...)` on a corrupt INI value), the handler sets only
`enabled = False` and the remaining names keep values from an outer scope — or raise
`NameError` on first binding. Today a second guard (`if enabled:`) makes that unreachable, but
one edit away from a swallowed NameError inside the denoise `except Exception` at :7213.
Suggested fix: initialize all six locals (`enabled = False; strength = color_strength = ...
= 0`) before the `try`, or read into one temp object and normalize inside a single guarded block.

**m-2 — `assert` used for a runtime shape contract in shipped core code.**
`manga_ai_studio/core/image_ops.py:703` (`assert out.shape == (h_img, w_img, 3)` in
`denoise_page`) is stripped under `python -O`, silently degrading the only guard on the
canvas (H, W, 3) contract. This repo's other core seams raise, not assert. Suggested fix:
`if out.shape != (h_img, w_img, 3): raise ValueError(...)`.

### INFO

**i-1 — The `_on_denoise` apply-path test never asserts the pixels actually changed.**
`tests/test_gui_image_dialogs.py:270-273` concedes "a flat color page denoises almost to
itself" and checks only shape + undo bookkeeping, so a regression that applied a no-op
(e.g. parameters silently dropped) would still pass every assertion in the file except the
spy test at :389. Suggested fix: build the fixture page with seeded grain (as
`test_inpaint_gui.py:_grain_page_16x` does) so `assert not np.array_equal(now, pre)` is
affordable.

**i-2 — Colored-flags test's input-purity assertion is a tautology.**
`tests/test_core/test_image_ops.py:923` ("Inputs untouched by both runs") asserts
`page.dtype == np.uint8` — true by construction and unrelated to mutation. Suggested fix:
snapshot-compare like the sibling tests (`snapshot = page.copy()` …
`np.array_equal(page, snapshot)`).

**i-3 — `_DENOISE_BORDER_GUARD` is doc-only; the test re-derives 15 independently.**
`manga_ai_studio/core/image_ops.py:611` names the border ring, and
`tests/test_core/test_image_ops.py` (interior-match pin) hard-codes its own `[:15, :]` erosion,
so the constant and the pin can drift silently. Suggested fix: import
`_DENOISE_BORDER_GUARD` in the test and build the ring from it (or drop the module constant).

## Per-category verdicts

- Denoise math wiring (`denoise_page` / `denoise_inpaint_region`): pass — positional GUI splat
  contract holds (`result_values` order matches the signature), grayscale auto-dispatch parity
  between page and region paths is real and pinned by the interior-match test, grow→fade→pad→
  denoise→float blend mirrors the upstream flow, empty-mask/zero-strength no-ops return fresh
  copies. (m-2)
- Thread-safety of the in-worker call (`_run_inpaint_task`): pass — pure numpy/PIL/cv2 below
  the call, no Qt objects, guard placement after successful inpaint and before emit, results
  detached; the profile read racing a GUI-thread toggle write is GIL-atomic attribute reads
  (worst case: one run uses the pre-toggle value). (m-1)
- Dialog collector purity: pass — no model/canvas/undo references, holds the caller's page
  unmutated (`_downscale` normalizes into a new buffer), `result_values` carrier only;
  startup seeding uses `blockSignals` so population never writes back. (M-1 is lifetime/
  display behavior, not purity.)
- Signal connection leaks: no findings — all connects are one-shot construction-time on
  MainWindow-lifetime objects or scoped to the dialog instance; no repeated-connect paths.
- Exception-handling width: pass — the denoise failure guard (:7204-7214) wraps only the
  denoise call and warns by name (`Post-inpaint denoise skipped`), never the inpaint or bbox
  code; the broad config-read `except Exception` matches the :6889 house pattern. (m-1 is
  partial-binding fragility, not over-catch.)
- Test quality: pass with caveats — 100/100 targeted tests green at HEAD; assertions are
  substantive (byte-exact interior match, debounce collapse counts, INI round-trip through a
  fresh ProfileManager, failure-fallback byte-identity vs. a computed legacy baseline).
  (i-1, i-2, i-3)

**Overall verdict: Ship-worthy with one small fix recommended before merge — M-1 (stop the
dialog's debounce timer on close) is the only user-visible defect; everything else is
hardening and test sharpening.**
