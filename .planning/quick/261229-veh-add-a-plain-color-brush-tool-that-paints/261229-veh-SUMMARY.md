---
phase: quick-261229-veh
plan: 01
subsystem: gui
tags: [color-brush, canvas, tools-strip, tools-panel, qsettings, undo-redo]
requires:
  - quick-260828-l3l (Restore tool direct-pixel working-image brush pipeline)
  - quick-260907-sni (Persistent per-stroke display pixmap + bbox-only refresh)
provides:
  - ToolMode.COLOR_BRUSH (9th exclusive tool, shortcut K, bundled color-brush.svg)
  - BrushBody color swatch + QColorDialog (DontUseNativeDialog) + QSettings persistence
  - EditorCanvas direct solid-RGB painting on working composite layer with fresh-page baseline capture
  - MainWindow write-back, undo/redo, Show Original/Restore interop, .mas persistence, export parity
affects:
  - manga_ai_studio/core/mask_editor.py
  - manga_ai_studio/gui/assets/icons/color-brush.svg
  - manga_ai_studio/gui/tools_strip.py
  - manga_ai_studio/gui/tools_panel.py
  - manga_ai_studio/gui/canvas.py
  - manga_ai_studio/gui/main_window.py
tech-stack:
  added: []
  patterns:
    - "Direct working-image disc-stamped brushing (mirrors ToolMode.RESTORE) with fresh-page _original_image_numpy capture before display write-back"
    - "Reused _ColorSwatchButton from inspector_panel.py with DontUseNativeDialog QColorDialog + WR-01 no-op guard"
key-files:
  created:
    - manga_ai_studio/gui/assets/icons/color-brush.svg
    - tests/test_gui_color_brush.py
  modified:
    - manga_ai_studio/core/mask_editor.py
    - manga_ai_studio/gui/tools_strip.py
    - manga_ai_studio/gui/tools_panel.py
    - manga_ai_studio/gui/canvas.py
    - manga_ai_studio/gui/main_window.py
    - tests/test_mask_editor/test_mask_editor.py
    - tests/test_gui_ocr_grab.py
    - tests/test_gui_tools_strip.py
    - tests/test_gui_crop_tool.py
    - tests/test_gui_boxes.py
key-decisions:
  - "Shortcut K bound for Color Brush (free across all MainWindow QShortcuts)"
  - "Default color #ffffff (manga speech bubbles/margins) persisted via QSettings key 'colorBrushColor'"
  - "Fresh-page baseline capture inside _finish_color_brush_stroke (when _original_image_numpy is None) preserves true pre-stroke pixels for Show Original (P) and Restore (O) without rebaselining already-inpainted pages (D-14)"
  - "Luminance-adaptive cursor outline (dark #2d2d33 pen when luma > 200) keeps white brush circle visible over white bubbles"
requirements-completed: [VEH-01, VEH-02, VEH-03, VEH-04]
completed: 2026-12-29
---

# Quick Task 261229-veh Summary: Plain Color Brush Tool

Implemented a plain **Color Brush** tool (`ToolMode.COLOR_BRUSH`) that lets the user pick a solid RGB color and paint directly onto the page's final/working composite image layer without modifying mask planes or invoking LaMa inpainting.

## Commits

- `d5bd81d` — `feat(261229-veh): add ToolMode.COLOR_BRUSH, strip icon, and BrushBody color picker`
- `fe39c0d` — `feat(261229-veh): implement Color Brush painting on canvas and wire MainWindow`
- `539cd3f` — `test(261229-veh): add headless test suite for Color Brush tool`

## What Was Built

1. **Tool registration & controls (VEH-01, VEH-02):**
   - Added `ToolMode.COLOR_BRUSH = "color_brush"` and `DEFAULT_BRUSH_COLOR = "#ffffff"` in `manga_ai_studio/core/mask_editor.py`, placed immediately after `ToolMode.RESTORE` and before `ToolMode.CROP` (keeping `ToolMode.OCR_GRAB` last).
   - Created bundled 24x24 monochrome strip icon `manga_ai_studio/gui/assets/icons/color-brush.svg` and registered `ToolsStrip.action_color_brush` in `manga_ai_studio/gui/tools_strip.py`.
   - Extended `BrushBody` in `manga_ai_studio/gui/tools_panel.py` with a Brush color row reusing `_ColorSwatchButton` from `inspector_panel.py`, `QColorDialog.getColor(..., DontUseNativeDialog)`, muted hex readout, WR-01 no-op guard, signal-silent `set_brush_color`, and `brush_color_changed(str)`.
   - Updated pinned 8-tool-count / strip-order tests in `test_mask_editor.py`, `test_gui_ocr_grab.py`, `test_gui_tools_strip.py`, `test_gui_crop_tool.py`, and `test_gui_boxes.py`.

2. **Direct-pixel canvas painting & MainWindow wiring (VEH-03, VEH-04):**
   - Added `ToolMode.COLOR_BRUSH` to `PAINT_TOOLS` (Alt-gated box passthrough + brush-circle cursor) and implemented luminance-adaptive cursor visuals in `EditorCanvas._update_cursor_visuals`.
   - Implemented circular disc stamping (`_color_brush_stamp`), interpolated drag moves (`step = max(1.0, brush_size / 4.0)`), bbox-only display refresh (`_refresh_color_brush_display_bbox`), Show Original suppression (`_color_brush_gate_ok`), fresh-page `_original_image_numpy` capture in `_finish_color_brush_stroke`, and detached `pre_patch` emission via `color_brush_committed`.
   - Wired `MainWindow.action_tool_color_brush`, Tools menu placement, page-open gating, `K` shortcut, `QSettings` `"colorBrushColor"` persistence, and `_on_color_brush_committed` write-back (`set_image_from_numpy` bbox refresh, `ImageFile.current_image` sync, dirty flag, action-state refresh, `history.push_image_action`).

3. **Verification:**
   - Added 13 headless tests in `tests/test_gui_color_brush.py` covering `BrushBody`, `EditorCanvas`, `MainWindow` undo/redo/QSettings, `.mas` project round-trip, and `bake_typeset_page` export parity — **13 passed in 1.53s**.
   - Full headless suite (`-m pytest -q -n 2 --dist loadfile`): **1776 passed, 9 skipped, 0 failed in 105.89s** (baseline: 1772 collected = 1763 passed + 9 offscreen skips; exact +13 delta = 1785 collected).

## Deviations & Guard Compliance

- None. All pre-existing uncommitted user changes in `manga_ai_studio/gui/main_window.py` (Recent Projects hunks around lines 4706–4800), `tests/test_gui_project.py`, `.gsd/`, and `.zcode/` were left completely untouched and unstaged.
