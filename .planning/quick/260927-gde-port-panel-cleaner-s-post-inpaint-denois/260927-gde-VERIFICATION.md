---
status: passed
---

# Quick Task 260927-gde — VERIFICATION

Verifier: gsd-verifier. Every truth checked against the working tree at HEAD `788efb9`
(base `ac516bc`), plus behavioral spot-checks run with the pinned interpreter
`C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe`. The 6 known clipboard
failures in `tests/test_gui_ocr_grab.py` are excluded per the orchestrator's known-facts
(pre-existing at baseline; the file is not in the task diff).

## Per-truth evidence

| # | Truth | Verdict | Evidence (file:line) |
|---|-------|---------|----------------------|
| 1 | Denoise targets ONLY the inpainter's output regions (grown composite binary, edge-faded, masked paste-back); never writes mask planes (D-1) | **PASS** | `core/image_ops.py:707-804` — `denoise_inpaint_region` grows (`grow_mask` :746), fades (`fade_mask_edges` :747), computes bbox from `alpha > 0` in-core (:752-759), denoises the padded crop (:761-793), float-blends (:796-800) and pastes into a copy (:802-803). The mask is normalized to a copy at :733 and only ever read. Worker call site `main_window.py:7190-7214` reassigns only `result_rgb` (:7212); no canvas/mask/PageBox writes anywhere in the block. `_on_inpaint_finished` (:7286+) contains zero denoise references (grep). Composite binary `(manual | auto) & ~erase` at :7017. Behavioral: seeded-grain probe — far pixels byte-identical, mask-core noise std 11.72→0.96, input array byte-identical after the call. |
| 2 | Toggle lives in DetectionSettingsBody as checkbox-only row, persists via profile INI (`profile.denoiser.denoising_enabled` through `_save_masker_profile`), defaults True, no new QSettings key (D-2, Pitfall 9) | **PASS** | `tools_panel.py:188-189` (new `denoise_enabled_changed = Signal(bool)`), :220-229 (`QCheckBox("Denoise after inpainting")`, `setChecked(True)` :221, checkbox-only row via `addRow` :229, `toggled` → signal :228); joins the `set_masker_values` blockSignals list :444; `set_denoise_enabled` :477-489. `main_window.py:4470-4472` (connect), :4489-4490 (startup population), :4706-4716 (`_on_denoise_enabled_changed` → `profile.denoiser.denoising_enabled = bool(checked)` + `_save_masker_profile()` at :4529). QSettings: `git diff ac516bc..HEAD` contains no new QSettings key/value — the only QSettings mentions in the diff are comments; all `self._settings` read/write sites are pre-task (view-state keys). Round-trip and startup-population behavior locked by passing tests (`tests/test_gui_detection_settings.py:549-596`). |
| 3 | In-worker denoise runs inside `_run_inpaint_task` after `inpaint_patches` returns, before the worker return — never in `_on_inpaint_finished`, never on the GUI thread; no-ops on fill_only/empty masks | **PASS** | `main_window.py:7180-7214` — the block sits between the `inpaint_patches` call (:7163-7165) and the worker return (:7266, `result_rgb.copy()` detached), on the worker thread, no Qt objects. Guards: `if not fill_only and np.any(inpaint_binary):` :7190; profile read try/except :7191-7200 (failure → `enabled = False`); `denoise_inpaint_region` wrapped in try/except → loguru warning + undenoised result kept :7213-7214. Core empty-mask no-op verified behaviorally: all-zero mask → byte-identical copy, `bbox=None`. Note: the plan's key_link cites ":7130 worker return" — a pre-task line citation; the return now sits at :7266 after this task's insertions. Semantics intact. |
| 4 | Global tool is a modal collector exposing the FULL fastNlMeans surface (10/10/7/21) with debounced downscaled preview, full-res apply through `_apply_geometry_op` as ONE image-only geometry-free undo entry (D-3/D-4) | **PASS** | `gui/denoise_dialog.py:80` `setModal(True)`; spins: Strength 0-30/10 (:109-111), Color 0-30/10 (:118-120), Template 3-15/7 (:127-129), Search 5-35/21 with cost-warning tooltip (:136-143); `result_values` carrier (:180-185 init, :230-238 on Apply); single-shot QTimer 300 ms (:92-95) restarted on every `valueChanged` (:170-176), render fires the downscaled (long-edge 800, :63, :196-210) `denoise_page` preview (:212-228). `main_window.py:2115-2174` `_on_denoise`: gate :2128, detached `base.copy()` :2132-2135, capture-suppressed preview callback :2139-2141, silent Cancel restore :2143-2148, pre-apply base restore :2154, `transform_fn` → `(denoise_page(...), None, None)` :2156-2167, `_apply_geometry_op("denoise", geometry=False, flash="Denoise applied.")` :2169-2174. `_apply_geometry_op` (:1907-1981) pushes exactly one undo entry; None mask/boxes → image-only; `geometry_altered` set only for geometry ops (:1935-1936). Locked by passing tests (`test_on_denoise_apply_pushes_one_image_only_entry`, cancel-restore, gating, and the 4-value passthrough pin). |
| 5 | All fastNlMeans math routes through vendored `panelcleaner.image_ops` primitives (`denoise`/`grow_mask`/`fade_mask_edges`); zero changes to `panelcleaner/config.py` | **PASS** | `git diff --stat 4c033c8..HEAD -- panelcleaner/` → empty (and `ac516bc..HEAD -- panelcleaner/config.py` → empty). All four denoise calls in app code delegate: `core/image_ops.py:683, :694` (denoise_page), `:771, :785` (denoise_inpaint_region); `grow_mask` :746, `fade_mask_edges` :747. Grep for `fastNlMeans\|cvtColor` in `manga_ai_studio/` finds no direct cv2 denoise call — only comments and pre-existing loader conversions in `batch_runner.py`. Behavioral monkeypatch probe: one `denoise_inpaint_region` + one `denoise_page` call routed exactly grow=1, fade=1, denoise=2 through the vendored module. |
| 6 | Every new core function is uint8-safe at entry (`np.ascontiguousarray` uint8), never mutates its inputs, performs no BGR flip | **PASS** | `core/image_ops.py:614-626` `_denoise_entry` → `np.ascontiguousarray(arr, dtype=np.uint8)`; mask also copied at :733; both functions return fresh arrays (:692/:704, :802-803). No `cvtColor`/BGR flip anywhere in the denoise section (grep). Behavioral: float64 input → uint8 output with no cv2 error; strength-0 path returns a true copy (mutating the result leaves the input intact); input byte-identical after a real region denoise (both probes). |
| 7 | Full pytest suite via the pinned interpreter collects ≥ 1565 + 25 with no new failures beyond the known environmental ones | **PASS** | `pytest --collect-only -q` (pinned 3.14.2 interpreter) → **1590 tests collected** = 1565 + 25 exactly, satisfying ≥. New-test census by grep: 8 (test_core/test_image_ops.py) + 3 (test_gui_detection_settings.py) + 4 (test_inpainting/test_inpaint_gui.py) + 4 (test_gui_denoise_dialog.py) + 2 new (test_gui_edit_section.py) + 4 (test_gui_image_dialogs.py) = **25**. Targeted runs all green: `test_image_ops.py` 37 passed; `test_gui_detection_settings.py + test_inpainting/test_inpaint_gui.py` 38 passed; `test_gui_denoise_dialog.py + test_gui_edit_section.py + test_gui_image_dialogs.py` 25 passed. Full-suite failures are the 6 pre-existing clipboard tests in `tests/test_gui_ocr_grab.py` (proven at baseline `ac516bc`; that file is not in the task diff) — excluded per known-facts. |

## Artifacts check

All 7 planned artifacts exist on disk:

| Artifact | Status |
|----------|--------|
| `.planning/quick/260927-gde-port-panel-cleaner-s-post-inpaint-denois/260927-gde-PLAN.md` | exists |
| `.planning/quick/260927-gde-port-panel-cleaner-s-post-inpaint-denois/260927-gde-SUMMARY.md` | exists |
| `manga_ai_studio/core/image_ops.py` (denoise_page :648 + denoise_inpaint_region :707) | exists |
| `manga_ai_studio/gui/denoise_dialog.py` (new) | exists |
| `manga_ai_studio/gui/tools_panel.py` (toggle row :220) | exists |
| `manga_ai_studio/gui/main_window.py` (toggle wiring :4470, in-worker call :7190, `action_denoise` :1530, `_on_denoise` :2115) | exists |
| `manga_ai_studio/gui/side_panel.py` (EditSection 7th action :225/:253, mandatory at :244-245) | exists |

Diff scope `ac516bc..HEAD` = exactly the plan's file lists (2 app-modified + 1 new app file + side_panel/tools_panel + 6 test files + 2 planning docs); nothing under `panelcleaner/` touched; working tree carries only untracked planning/AGENTS files.

## Notes (non-gaps)

- Plan key_links cite pre-task line numbers (":7130 return", ":6911 composite"); the shipped
  code drifted (~+50 lines above those anchors) because the denoise block inserted above
  them. All semantic anchors verified at their new locations.
- `_on_denoise` cancels via `dialog.exec() != Accepted` with a capture-suppressed
  `set_image_from_numpy_preview` restore — consistent with the `_on_curves` template.
- Deviations recorded in SUMMARY.md (grayscale dispatch parity in `denoise_inpaint_region`,
  no Tools-menu membership per D-09, keyword-optional `denoise_action`) were each verified
  as implemented and are consistent with the plan's own deviation notes; none contradict a
  must_have.
