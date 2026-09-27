---
task: 260927-gde
title: Port Panel Cleaner's post-inpaint denoiser as a settings toggle + global image denoise tool
status: complete
completed: 2026-09-27
interpreter: C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe
suite_baseline: 1565
suite_after: 1590
new_tests: 25
commits:
  - d43309f
  - eddfbc6
  - 09e019c
  - 93f96d2
  - d898245
  - 788efb9
---

# Quick Task 260927-gde — SUMMARY

## What shipped

### Task 1 — Core denoise ops (`manga_ai_studio/core/image_ops.py`)

- `denoise_page(image_rgb, strength, color_filter_strength=None, template_window_size=7, search_window_size=21)` — the whole-image tool math. The positional CONTRACT is intact for Task 3's `denoise_page(base, *dialog.result_values)` splat. Entry normalization via `np.ascontiguousarray(..., uint8)` (float64 pages never reach cv2); `strength == 0` → unchanged `.copy()`; grayscale auto-dispatch (`max channel delta <= 1` over the page) → vendored single-plane `"L"` denoise + restack to `(H, W, 3)`; otherwise the vendored CIELAB `fastNlMeansDenoisingColored` path with `color_filter_strength=None` keeping the upstream h = h_color coupling. No BGR flip; inputs never mutated; all cv2 work delegated to `panelcleaner.image_ops.denoise`.
- `denoise_inpaint_region(image_rgb, inpaint_binary, filter_strength=10, color_filter_strength=10, colored_images=False, outline_size=5, fade_radius=1, template_window_size=7, search_window_size=21)` — the post-inpaint region flow. Empty-mask guard → `(arr.copy(), None)` (Pitfall 11); `grow_mask` → `fade_mask_edges` (the faded "L" mask is the float blend, never binarized); bbox from `alpha > 0` computed in-core (`np.nonzero`, no GUI import) padded by `search_window_size` and clipped; crop denoised through the vendored primitives; float masked paste-back; returns `(new_page, (x, y, w, h))`. Grayscale pages dispatch to the same single-plane path as `denoise_page` (kernel parity — see Deviations).
- Module import `panelcleaner.image_ops as _pc_image_ops` added at top — Qt-free, cv2+numpy+PIL only, numpy-1.x-safe code. `panelcleaner/config.py` diff: **empty**.
- 8 new tests in `tests/test_core/test_image_ops.py` (RED commit `d43309f`, GREEN in `eddfbc6`).

### Task 2 — Post-inpaint toggle (Detection settings + in-worker denoise)

- `DetectionSettingsBody.denoise_checkbox` — `"Denoise after inpainting"`, checkbox-only (no strength spin, D-4), `setChecked(True)` default (vendored `DenoiserConfig` default), tooltip naming the inpainted-region scope + the profile-INI `[Denoiser]` strengths. New `denoise_enabled_changed = Signal(bool)` wired to `toggled`; the checkbox joined the `set_masker_values` blockSignals list; new `set_denoise_enabled(bool)` (signal-silent population).
- `MainWindow._on_denoise_enabled_changed(checked)` → `setattr(profile.denoiser, "denoising_enabled", checked)` + `_save_masker_profile()` — the `_on_masker_params_changed` pattern. Startup population seeds the checkbox from `profile.denoiser.denoising_enabled` (legacy INIs without `[Denoiser]` yield True via the vendored import fallback). **No new QSettings key** (D-2/Pitfall 9).
- In-worker denoise in `_run_inpaint_task`, immediately after the successful `inpaint_patches` call, before the result return — worker thread, no Qt objects. Profile read guarded try/except (the threshold-read pattern); `fill_only` and empty-binary guards (`np.any(inpaint_binary)`) stand alone; `denoise_inpaint_region` failure → loguru warning + the UNdenoised inpaint result kept. `_on_inpaint_finished` untouched; masks are inputs only (D-1); the composite/undo paths downstream untouched.
- 7 new tests (3 in `tests/test_gui_detection_settings.py` + 4 in `tests/test_inpainting/test_inpaint_gui.py`) + 2 honest row-enumeration updates (RED commit `09e019c`, GREEN in `93f96d2`).

### Task 3 — Global Denoise tool (dialog + action wiring)

- `gui/denoise_dialog.py` (new) — `DenoiseDialog(QDialog)`, cloned from `curves_dialog.py`'s collector discipline: modal, never mutates models, pushes no undo. Full fastNlMeans surface: Strength 0–30/10, Color strength 0–30/10, Template window 3–15/7, Search window 5–35/21 with the cost warning in its tooltip. `result_values = (strength, color_strength, template_window, search_window)` stored on Apply (load-bearing name, STATE.md:265). Live preview: single-shot `QTimer` at 300 ms restarted on any `valueChanged` (spin slots carry ZERO preview work), rendering a downscaled copy (long edge ≈ 800 px) via `image_ops.denoise_page` and firing the `preview_callback`; "Preview shown at reduced resolution" label; full-res compute only in the caller's `transform_fn`.
- `MainWindow`: `action_denoise = QAction("Denoise…", self)` created beside `action_curves`, `triggered → _on_denoise`, `setEnabled(False)`; joined the `page_open and not self._op_running` enablement tuple (same gate as Curves/Resize, D-3); **no Tools-menu or Edit-menu membership** (see Deviations). `_on_denoise` clones `_on_curves`: gate → `base = canvas.get_image_numpy().copy()` → modal dialog with the capture-suppressed preview callback → Cancel restores `base.copy()` silently (capture-suppressed, no rebaseline) → Apply restores base again then `_apply_geometry_op("denoise", geometry=False, transform_fn=...)` with `flash="Denoise applied."` — ONE image-only, geometry-free undo entry, `geometry_altered` NOT set.
- `side_panel.EditSection` carries `action_denoise` as the 7th `setDefaultAction` button; `_build_edit_section` passes `self.action_denoise`.
- 10 new tests (4 in new `tests/test_gui_denoise_dialog.py`, 2 new + 2 honest updates in `tests/test_gui_edit_section.py`, 4 in `tests/test_gui_image_dialogs.py`) + curves-dialog suite untouched (RED commit `d898245`, GREEN in `788efb9`).

## Commits (six, in order)

| # | Hash | Message |
|---|------|---------|
| 1 | `d43309f` | test(quick-260927-gde): core denoise ops battery (RED) |
| 2 | `eddfbc6` | feat(quick-260927-gde): denoise_page + denoise_inpaint_region via vendored panelcleaner ops |
| 3 | `09e019c` | test(quick-260927-gde): post-inpaint toggle + worker denoise battery (RED) |
| 4 | `93f96d2` | feat(quick-260927-gde): denoise-after-inpaint toggle (Detection settings, profile INI) + in-worker region denoise |
| 5 | `d898245` | test(quick-260927-gde): denoise dialog + edit-section + handler battery (RED) |
| 6 | `788efb9` | feat(quick-260927-gde): global Denoise tool — curves-style dialog, action_denoise, EditSection 7th button |

Diff scope vs pre-task base `ac516bc` (excluding `.planning/`): exactly the plan's files lists — `manga_ai_studio/core/image_ops.py`, `manga_ai_studio/gui/denoise_dialog.py` (new), `manga_ai_studio/gui/tools_panel.py`, `manga_ai_studio/gui/main_window.py`, `manga_ai_studio/gui/side_panel.py`, plus the six test files. Nothing under `.planning/` committed. Working tree clean.

## Full-suite verification

Command: `"C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe" -m pytest -q`

**Result: 1590 collected (1565 + 25 ✓), 1584 passed, 6 failed — all six failures pre-existing environmental, none caused by this task.**

Triage (per contract, the failed file was re-run ALONE before accepting this): the 6 failures are all in `tests/test_gui_ocr_grab.py` (clipboard write/read-back tests, quick-260901-wmn/260907-m4u battery). Evidence chain:

1. The suite-reported failure set differs between the full run and the single-file run (which of the 6 fail shifts between attempts, e.g. `test_grab_finished_copies_to_clipboard_and_history` fails in-suite but passes alone) — classic environmental flakiness.
2. Even the *strictly single* re-run of one failing test (`test_box_text_copy_handler_empty_rules`, 1 test, no other collection) still fails — BUT the test's own fixture probe shows the OS/Qt clipboard never accepts the write: the fixture sets a "sentinel" via `QApplication.clipboard()` and asserts it reads back; direct `QMimeData` + `setMimeData` writes in a minimal probe also read back as `''` on this headless host. Qt's clipboard on this Windows session (no interactive desktop / RDP session context) silently drops `SetText`-family writes.
3. **Decisive**: the same single test fails **byte-identically at the pre-task baseline commit `ac516bc`** in a clean `git worktree` (`C:/tmp/mas-baseline-260927-gde`, since removed). The failure predates this task and is untouched by it — no denoise code is on any clipboard path.

This extends the known clipboard-flake family (COM OpenClipboard contention) already recorded in prior quick-task triages (260920-wkm, 260921-km2): the clipboard subsystem on this host is unreliable; nothing weakened, skipped, or loosened.

## Test-count ledger

**+25 = 8 (Task 1 core) + 7 (Task 2 toggle/worker) + 10 (Task 3 tool: 4 dialog + 2 NEW edit-section + 4 handler)** → 1565 → **1590 collected**, matching the plan's ledger. Two existing tests honestly updated (detection-settings row enumeration +1 row; Edit-section grid/gating six→seven buttons with rows {0,1,2,3}), not added.

## Deviations

- **No Tools-menu or Edit-menu membership by design — D-09 menu slimming (STATE.md:345) keeps image-op actions as EditSection state holders only.** `action_denoise` is created + enabled-loop-gated + mirrored into EditSection exactly like Curves/Resize; adding a Tools→Image entry would reverse the locked post-09-03 house decision and break `test_tools_menu_no_longer_lists_image_entries`.
- `denoise_inpaint_region` routes GRAYSCALE pages through the single-plane `"L"` denoise + restack (mirroring `denoise_page`'s auto-dispatch) rather than the plan's unconditional `denoise(crop, colored_images, ...)` call shape. Measured, not improvised: cv2's `fastNlMeansDenoising` aggregates kernels differently per plane count, so a 3-plane run of a channel-identical page differs from the 1-plane run (≤1 on far pixels, and the plan's own `test_denoise_inpaint_region_interior_matches_whole_image_denoise` pins region-core == `denoise_page`-whole byte-exact — impossible without dispatch parity). Color pages keep the plan's exact `colored_images`/`color_filter_strength` threading.
- The interior-match test compares against `image_ops.denoise_page(page, 10)` (the plan's §Action wording "equal `denoise_page` output") rather than a raw `panelcleaner.image_ops.denoise` call, and erodes the grown mask by 4 px before the border guard so the fade ring (which blends the ORIGINAL back in by design, alpha < 255) is excluded from the byte-exact core. Same contract, honest comparison region.
- The Task 2 failure-propagation test monkeypatches `manga_ai_studio.gui.main_window.denoise_inpaint_region` (in addition to the core-module name) because `main_window` binds the helper by `from ... import` at module top — patching only the core attribute could never be reached by the worker. This is the plan-sanctioned patch target (the name the call site resolves); the real function is exercised unpatched by the other three worker tests.
- The RED Task 3 commit shows a collection error for `tests/test_gui_denoise_dialog.py` (`ModuleNotFoundError: No module named 'manga_ai_studio.gui.denoise_dialog'`) — the specified RED failure mode for a new module's import; the remaining 9 new/updated tests failed RED with AttributeError/AssertionError as specified.
- Two post-RED test-file refinements (Task 1 interior-match comparison-region fix; Task 2 noisy-fake model + monkeypatch-target fix) were folded into their respective feat commits via `git commit --fixup` + autosquash rebase, keeping the tree at exactly the six contracted commits with the exact messages and correct per-commit staging (test files ride only with their own task's commits).
- `EditSection.denoise_action` is a keyword-optional parameter (default None, loudly rejected if None) so the constructor stays import-compatible for any out-of-tree caller; `MainWindow._build_edit_section` always passes it — the 7th button always exists in the app.
