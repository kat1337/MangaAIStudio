---
task: 261229-veh
title: "Plain Color Brush tool — pick a color and brush directly onto the final/working page layer (no inpainting)"
mode: quick
validated: false
interpreter: C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe
suite_baseline: 1772   # derived LIVE at planning time: `pytest --collect-only -q` = 1772 collected
phase: quick-261229-veh
plan: 01
type: execute
wave: 1
depends_on: []
files_modified:
  - manga_ai_studio/core/mask_editor.py
  - manga_ai_studio/gui/assets/icons/color-brush.svg
  - manga_ai_studio/gui/tools_strip.py
  - manga_ai_studio/gui/tools_panel.py
  - manga_ai_studio/gui/canvas.py
  - manga_ai_studio/gui/main_window.py
  - tests/test_mask_editor/test_mask_editor.py
  - tests/test_gui_ocr_grab.py
  - tests/test_gui_tools_strip.py
  - tests/test_gui_crop_tool.py
  - tests/test_gui_boxes.py
  - tests/test_gui_color_brush.py
autonomous: true
requirements: [VEH-01, VEH-02, VEH-03, VEH-04]
user_setup: []

must_haves:
  truths:
    - "VEH-01 Tool registration: ToolMode.COLOR_BRUSH ('color_brush') is the 9th exclusive tool, placed right after ToolMode.RESTORE and before ToolMode.CROP (keeping OCR_GRAB last), exposed on ToolsStrip with bundled icon color-brush.svg, in the Tools menu via action_tool_color_brush, and bound to keyboard shortcut K. It is page-open gated like the sibling paint tools."
    - "VEH-02 Color + size controls: BrushBody in the side panel reuses the existing brush-size slider/spinbox (1-300 px) and adds a Brush color row reusing _ColorSwatchButton from inspector_panel.py + QColorDialog (DontUseNativeDialog) + hex readout, defaulting to #ffffff and persisted across sessions via MainWindow's QSettings store under key 'colorBrushColor'."
    - "VEH-03 Direct final-layer painting: Painting with Color Brush writes solid RGB pixels directly onto the canvas working image (the same composite layer that inpaint, fill-boxes, and Restore write to) via circular disc interpolation and bbox-only display refresh, never touches the three mask planes, never emits mask_modified, paints under text boxes without Alt (in PAINT_TOOLS), and is suppressed while Show Original (P) preview is active."
    - "VEH-04 Undo/redo, Show Original, persistence & export: Each completed stroke emits color_brush_committed with a detached pre_patch bbox slice; MainWindow writes back via set_image_from_numpy(..., bbox=...), syncs ImageFile.current_image, marks the session dirty, refreshes action states, and pushes history.push_image_action(x, y, pre_patch) so Ctrl+Z / Ctrl+Shift+Z undo/redo the stroke. On a fresh (never-inpainted) page, the true pre-stroke pixels are captured into _original_image_numpy before display write-back so Show Original (P) and Restore (O) work; on an already-inpainted page, _original_image_numpy is untouched (D-14). Strokes persist in .mas project saves and appear in Export Page and Export Typeset."
    - "Pre-existing uncommitted user changes preserved: manga_ai_studio/gui/main_window.py (Recent Projects hunks around lines 4706-4800), tests/test_gui_project.py, .gsd/, and .zcode/ are untouched and NEVER staged or committed."
  artifacts:
    - ".planning/quick/261229-veh-add-a-plain-color-brush-tool-that-paints/261229-veh-PLAN.md"
    - ".planning/quick/261229-veh-add-a-plain-color-brush-tool-that-paints/261229-veh-SUMMARY.md (executor-created)"
    - "manga_ai_studio/core/mask_editor.py (ToolMode.COLOR_BRUSH, DEFAULT_BRUSH_COLOR)"
    - "manga_ai_studio/gui/assets/icons/color-brush.svg (NEW: 24x24 monochrome strip icon)"
    - "manga_ai_studio/gui/tools_strip.py (action_color_brush + _TOOL_ICONS entry)"
    - "manga_ai_studio/gui/tools_panel.py (BrushBody color swatch row + brush_color_changed signal)"
    - "manga_ai_studio/gui/canvas.py (PAINT_TOOLS, color_brush_committed, direct-pixel stroke + bbox display refresh + cursor visuals)"
    - "manga_ai_studio/gui/main_window.py (action_tool_color_brush, K shortcut, QSettings colorBrushColor, _on_color_brush_committed)"
    - "tests/test_gui_color_brush.py (NEW: headless unit + GUI + persistence/export tests)"
  key_links:
    - "manga_ai_studio/core/mask_editor.py:52-89 (brush constants + ToolMode enum)"
    - "manga_ai_studio/gui/tools_strip.py:44-53 (_TOOL_ICONS), :163-225 (action_restore -> action_crop placement)"
    - "manga_ai_studio/gui/tools_panel.py:91-163 (BrushBody)"
    - "manga_ai_studio/gui/inspector_panel.py:289-323 (_ColorSwatchButton — reused directly, no circular import)"
    - "manga_ai_studio/gui/canvas.py:110-118 (PAINT_TOOLS), :257-267 (restore_committed), :517-530 (_restore_* slots), :1272-1288 (_set_image_from_numpy capture_original), :1410-1431 (_update_cursor_visuals), :1976-2240 (RESTORE press/stamp/bbox-refresh/advance/finish/release)"
    - "manga_ai_studio/gui/main_window.py:1488-1520 (_create_actions), :1616 (Tools menu), :1833-1860 (_refresh_action_states), :2570-2617 (_on_restore_committed), :4854-4891 (_wire_tool_actions), :6398-6410 (set_active_tool)"
---

# Quick Task 261229-veh: Plain Color Brush Tool

## Objective

Add a plain **Color Brush** tool (`ToolMode.COLOR_BRUSH`) that lets the user pick a solid color and brush it directly onto the page's final/working composite image layer — no mask edits and no LaMa inpainting. Strokes reuse the exact same working-image write-back, undo/redo (`history.push_image_action`), `ImageFile.current_image` persistence, `.mas` project save/load, and Export Page / Export Typeset pipeline as inpainted, filled-in, and Restore-painted areas.

## Context & Constraints

- **Pinned Python interpreter (AGENTS.md):** `& "C:\Users\Stella\.pyenv\pyenv-win\versions\3.14.2\python.exe" -m pytest ...`. Never use bare `python` or `pytest`.
- **Testing policy (AGENTS.md):** Headless offscreen by default (`tests/conftest.py`). Run ONLY touched test files during iteration; run the full suite ONCE at task close with `-n 2 --dist loadfile`. **NEVER pass `-n auto`**.
- **Live suite baseline:** `1772 tests collected` at planning time.
- **Uncommitted working-tree guard (CRITICAL):** The working tree currently has uncommitted user changes in `manga_ai_studio/gui/main_window.py` (Recent Projects methods around lines 4706–4800) and `tests/test_gui_project.py`, plus untracked `.gsd/` and `.zcode/`.
  - Do NOT modify or revert those existing changes.
  - When committing changes to `manga_ai_studio/gui/main_window.py`, stage ONLY the Color Brush hunks (e.g., via `git add -p manga_ai_studio/gui/main_window.py` or a non-interactive patch of only the new hunks; verify `git diff --cached manga_ai_studio/gui/main_window.py` contains zero Recent Projects lines before committing).
  - Never stage `tests/test_gui_project.py`, `.gsd/`, or `.zcode/`.
- **Architecture precedent:** `ToolMode.RESTORE` (quick-260828-l3l + quick-260907-sni) already implements direct-pixel brushing onto the working image with circular disc interpolation, bbox-only display refresh, detached `pre_patch` emission, and `MainWindow` write-back (`_on_restore_committed`). Color Brush mirrors that architecture cleanly, with two key differences:
  1. It stamps a solid RGB color (`self._color_brush_rgb`) instead of copying from `_original_image_numpy`.
  2. It works on fresh pages where `_original_image_numpy` is still `None` — and captures the true pre-stroke image into `_original_image_numpy` before the post-stroke `set_image_from_numpy` call so `Show Original` (`P`) and `Restore` (`O`) work properly without capturing the already-painted pixels.
- **Shortcut:** `K` (verified free across all `QShortcut` / `QKeySequence` registrations in `manga_ai_studio/gui/main_window.py`).

## Tasks

<tasks>

<task type="auto">
  <name>Task 1: Add ToolMode.COLOR_BRUSH, bundled icon, ToolsStrip button, BrushBody color picker, and update pinned tool-count tests</name>
  <files>
    manga_ai_studio/core/mask_editor.py
    manga_ai_studio/gui/assets/icons/color-brush.svg
    manga_ai_studio/gui/tools_strip.py
    manga_ai_studio/gui/tools_panel.py
    tests/test_mask_editor/test_mask_editor.py
    tests/test_gui_ocr_grab.py
    tests/test_gui_tools_strip.py
    tests/test_gui_crop_tool.py
  </files>
  <action>
    1. In `manga_ai_studio/core/mask_editor.py`:
       - Add constant `DEFAULT_BRUSH_COLOR = "#ffffff"` alongside `DEFAULT_BRUSH_SIZE` (white is the standard manga scanlation touch-up default for speech bubbles/margins).
       - Add `COLOR_BRUSH = "color_brush"` to `ToolMode` immediately after `RESTORE` and before `CROP` (preserving `OCR_GRAB` as the final enum member) and update the `ToolMode` docstring to describe the 9th tool (direct-pixel solid-color brush on the working image; never touches mask planes).
    2. Create `manga_ai_studio/gui/assets/icons/color-brush.svg`:
       - Author a clean 24x24 monochrome SVG icon matching `brush.svg` and `restore.svg` (`viewBox="0 0 24 24"`, `stroke="#e8e8ea"`, `stroke-width="2"`, `stroke-linecap="round"`, `stroke-linejoin="round"`) depicting a paintbrush/color-drop glyph visually distinct from `brush.svg` (e.g., diagonal brush handle + filled/accented droplet or nib so it reads as solid-color paint rather than mask brush).
    3. In `manga_ai_studio/gui/tools_strip.py`:
       - Add `ToolMode.COLOR_BRUSH: "color-brush"` to `_TOOL_ICONS`.
       - In `ToolsStrip.__init__`, create `self.action_color_brush` right after `self.action_restore` and before `self.action_crop` using `_make_tool_action("Color Brush", "Color Brush tool (K) — paints solid color directly onto the page; hold Alt to select or move a box.", ToolMode.COLOR_BRUSH)`.
       - Register `self.action_color_brush: ToolMode.COLOR_BRUSH` in `self._action_to_tool` and include `self.action_color_brush` in the button creation loop in the same position (after `action_restore`, before `action_crop`). Update the class docstring from 8 to 9 exclusive tools.
    4. In `manga_ai_studio/gui/tools_panel.py`:
       - Import `QColor` from `PySide6.QtGui`, `QColorDialog` from `PySide6.QtWidgets`, `DEFAULT_BRUSH_COLOR` from `manga_ai_studio.core.mask_editor`, and `_ColorSwatchButton` from `manga_ai_studio.gui.inspector_panel` (verified zero circular import: `inspector_panel.py` does not import `tools_panel.py`).
       - Add class-scope signal `brush_color_changed = Signal(str)` to `BrushBody`.
       - In `BrushBody.__init__`, initialize `self._brush_color: str = DEFAULT_BRUSH_COLOR` and add a compact horizontal row below `brush_row` containing: a `QLabel("Brush color:")`, `self.color_swatch = _ColorSwatchButton(self)` initialized with `color = DEFAULT_BRUSH_COLOR` and tooltip `"Choose Color Brush paint color."`, and `self.color_hex_label = QLabel(DEFAULT_BRUSH_COLOR)` (muted hex readout). Connect `self.color_swatch.clicked` to `self._on_color_swatch_clicked`.
       - Implement `_on_color_swatch_clicked(self)`: open `QColorDialog.getColor(QColor(self._brush_color), self, "Select Brush Color", QColorDialog.ColorDialogOption.DontUseNativeDialog)` (opaque RGB only; `DontUseNativeDialog` matches `inspector_panel.py` and keeps headless tests clean). If `color.isValid()`, call `self._apply_brush_color(color.name().lower())`.
       - Implement `_apply_brush_color(self, hex_color: str)`: validate with `QColor(hex_color)`, normalize to lowercase `#rrggbb` via `qcolor.name().lower()`, return early if invalid or unchanged (WR-01 no-op guard), update `self._brush_color`, `self.color_swatch.color`, `self.color_swatch.update()`, `self.color_hex_label.setText(...)`, and emit `self.brush_color_changed.emit(normalized)`.
       - Implement `brush_color(self) -> str` and signal-silent `set_brush_color(self, color: str) -> None` (validates with `QColor`, normalizes to lowercase `#rrggbb`, updates swatch + hex label without emitting `brush_color_changed`).
    5. Update pre-existing tests that explicitly pin the old 8-tool count or exact strip order so they reflect the 9th tool (`ToolMode.COLOR_BRUSH` after `RESTORE`, before `CROP`):
       - `tests/test_mask_editor/test_mask_editor.py`: add `"COLOR_BRUSH"` to the expected `ToolMode` member set.
       - `tests/test_gui_ocr_grab.py`: update `assert len(ToolMode) == 9` (keep `list(ToolMode)[-1] is ToolMode.OCR_GRAB`).
       - `tests/test_gui_tools_strip.py`: update button count (`11`), action count (`9`), `expected_modes` (add `ToolMode.COLOR_BRUSH`), `window_action` non-membership list (add `window.action_tool_color_brush` if needed or keep existing), and update the `order.index(ToolMode.CROP)` check in `test_strip_has_restore_action_carrying_toolmode` so `COLOR_BRUSH` sits at `RESTORE + 1` and `CROP` at `COLOR_BRUSH + 1`.
       - `tests/test_gui_crop_tool.py`: add `ToolMode.COLOR_BRUSH` between `ToolMode.RESTORE` and `ToolMode.CROP` in the expected `tools` list.
  </action>
  <verify>
    <automated>& "C:\Users\Stella\.pyenv\pyenv-win\versions\3.14.2\python.exe" -m pytest tests/test_mask_editor/test_mask_editor.py tests/test_gui_tools_strip.py tests/test_gui_crop_tool.py tests/test_gui_ocr_grab.py -x -q</automated>
  </verify>
  <done>
    `ToolMode.COLOR_BRUSH` and `DEFAULT_BRUSH_COLOR` exist in `mask_editor.py`, `color-brush.svg` renders as a non-null `QIcon` on `ToolsStrip.action_color_brush`, `BrushBody` exposes the color swatch + `QColorDialog` + `brush_color_changed` signal, and all 4 updated test files pass offscreen.
  </done>
</task>

<task type="auto">
  <name>Task 2: Implement direct-pixel Color Brush painting on EditorCanvas and wire write-back, undo/redo, shortcut, and QSettings persistence in MainWindow</name>
  <files>
    manga_ai_studio/gui/canvas.py
    manga_ai_studio/gui/main_window.py
    tests/test_gui_boxes.py
  </files>
  <action>
    1. In `manga_ai_studio/gui/canvas.py`:
       - Import `DEFAULT_BRUSH_COLOR` from `manga_ai_studio.core.mask_editor`.
       - Add `ToolMode.COLOR_BRUSH` to `PAINT_TOOLS` (gives Alt-gated box passthrough and brush-circle cursor visibility automatically).
       - Add class-scope signal `color_brush_committed = Signal(object)` directly beside `restore_committed`, carrying the same payload schema `{"x": int, "y": int, "w": int, "h": int, "pre_patch": np.ndarray}` where `pre_patch` is a `.copy()`-detached slice of the pre-stroke image.
       - In `EditorCanvas.__init__`, initialize:
         - `self.brush_color: QColor = QColor(DEFAULT_BRUSH_COLOR)`
         - `self._color_brush_rgb: np.ndarray = np.array([self.brush_color.red(), self.brush_color.green(), self.brush_color.blue()], dtype=np.uint8)`
         - Per-stroke slots mirroring `_restore_*`: `self._color_brush_pre: np.ndarray | None = None`, `self._color_brush_work: np.ndarray | None = None`, `self._color_brush_bbox: list[int] | None = None`, `self._color_brush_display_pixmap: QPixmap | None = None`.
       - Add `set_brush_color(self, color: str | QColor) -> None`: convert string via `QColor(color)`, ignore invalid colors, store `self.brush_color`, update `self._color_brush_rgb` as a 3-element `np.uint8` array `(r, g, b)`, and call `self._update_cursor_visuals()`.
       - In `_update_cursor_visuals()`: add a `elif self.current_tool == ToolMode.COLOR_BRUSH:` branch right after the `ToolMode.RESTORE` branch. Compute perceived luminance `0.299*r + 0.587*g + 0.114*b`; use a dark neutral outline `QPen(QColor(45, 45, 51, 220), 1)` when luminance > 200 (so a white brush circle remains clearly visible over white speech bubbles) and `QPen(QColor(r, g, b, 220), 1)` otherwise, paired with `QBrush(QColor(r, g, b, 80))`.
       - Implement `_color_brush_gate_ok(self) -> bool`: return `False` if `self._showing_original` is True or `self.image_item.pixmap().isNull()` is True; otherwise `True` (deliberately does NOT require `self._original_image_numpy` so it works on fresh pages).
       - Implement `_color_brush_stamp(self, curr: QPointF) -> list[int] | None`: mirror `_restore_stamp` exactly (same integer disc bbox clamping and `np.ogrid` circular mask), assigning `region[disc] = self._color_brush_rgb` into `self._color_brush_work` and growing `self._color_brush_bbox`.
       - Implement `_refresh_color_brush_display(self) -> None` and `_refresh_color_brush_display_bbox(self, rect) -> None`: mirror `_refresh_restore_display` and `_refresh_restore_display_bbox` (full-frame `.copy()`-detached QImage->QPixmap at press/finish; `np.ascontiguousarray` sub-rect QPainter draw into `self._color_brush_display_pixmap` + `setPixmap` + `update` during mouse moves).
       - Implement `_finish_color_brush_stroke(self) -> None`: mirror `_finish_restore_stroke`, with ONE crucial addition for fresh pages — before clearing `pre` and emitting `color_brush_committed`, if `self._original_image_numpy is None` and `pre is not None` and `acc is not None`, set `self._original_image_numpy = pre.copy()`. This preserves the true pre-paint original for `Show Original` (`P`) and `Restore` (`O`) before `MainWindow._on_color_brush_committed` calls `set_image_from_numpy`, while leaving an existing `_original_image_numpy` untouched (D-14). Then emit `color_brush_committed` once with clamped `x, y, w, h` and `pre[y0:y0+bh, x0:x0+bw].copy()`.
       - Wire `ToolMode.COLOR_BRUSH` in `_begin_paint`, `_advance_paint` (same `step = max(1.0, self.brush_size / 4.0)` interpolation + `_union_stroke_rect` + `_refresh_color_brush_display_bbox`), and `_end_paint` (sets `_is_painting = False`, calls `_finish_color_brush_stroke()`, returns early without touching mask planes or emitting `mask_modified`).
    2. In `manga_ai_studio/gui/main_window.py` (TOUCH ONLY Color Brush sites; DO NOT touch the uncommitted Recent Projects hunks around lines 4706–4800):
       - Import `DEFAULT_BRUSH_COLOR` from `manga_ai_studio.core.mask_editor`.
       - In `_create_actions()`: create `self.action_tool_color_brush = QAction("Color Brush", self)` (checkable, `setData(ToolMode.COLOR_BRUSH)`, matching tooltip `"Color Brush tool (K) — paints solid color directly onto the page; hold Alt to select or move a box."`, connected to `lambda: self.set_active_tool(ToolMode.COLOR_BRUSH)`). Add it to `tools_menu` right after `self.action_tool_restore`.
       - In `_refresh_action_states()`: add `self.action_tool_color_brush` to the window-action page-open gating tuple and `self.tools_strip.action_color_brush` to the strip-action page-open gating tuple.
       - In `set_active_tool()`: add `self.action_tool_color_brush` to the window-action sync tuple.
       - In `_wire_tool_actions()`:
         - Connect `self.brush_body.brush_color_changed.connect(self._on_brush_color_changed)`.
         - Seed initial color from `self._settings().value("colorBrushColor", DEFAULT_BRUSH_COLOR)` (validate with `QColor`, fall back to `DEFAULT_BRUSH_COLOR`), calling `self.brush_body.set_brush_color(initial_color)` and `self.canvas.set_brush_color(initial_color)`.
         - Connect `self.canvas.color_brush_committed.connect(self._on_color_brush_committed)`.
         - Add `("K", ToolMode.COLOR_BRUSH)` to the shortcut loop (after `("O", ToolMode.RESTORE)`).
       - Implement `_on_brush_color_changed(self, hex_color: str) -> None`: call `self.canvas.set_brush_color(hex_color)` and persist via `self._settings().setValue("colorBrushColor", hex_color)`.
       - Implement `_on_color_brush_committed(self, payload) -> None`: mirror `_on_restore_committed` — unpack `x, y, w, h, pre_patch`, read `composite = self.canvas.get_image_numpy()`, call `self.canvas.set_image_from_numpy(composite, bbox=(x, y, w, h))`, sync `self.image_files[idx].current_image` (read back `get_image_numpy()`), call `self._set_session_dirty()`, call `self._refresh_action_states()` (so `Show Original` enables immediately on a fresh page), and push `self.history.push_image_action(x, y, pre_patch)` when `self.history is not None`.
    3. In `tests/test_gui_boxes.py`:
       - Add `ToolMode.COLOR_BRUSH` to `paint_tools` inside `test_cursor_hidden_for_move_and_crop_visible_for_paint_tools`.
    4. **Commit staging guard:** When committing Task 2, stage ONLY the Color Brush hunks in `manga_ai_studio/gui/main_window.py` (never stage the pre-existing Recent Projects hunks around lines 4706–4800, `tests/test_gui_project.py`, `.gsd/`, or `.zcode/`). Verify `git diff --cached manga_ai_studio/gui/main_window.py` before committing.
  </action>
  <verify>
    <automated>& "C:\Users\Stella\.pyenv\pyenv-win\versions\3.14.2\python.exe" -m pytest tests/test_gui_canvas.py tests/test_gui_boxes.py -k "restore or cursor_hidden_for_move" -x -q</automated>
  </verify>
  <done>
    Color Brush paints solid RGB strokes directly onto the working image with live bbox display refresh, preserves `_original_image_numpy` on fresh pages without rebaselining already-inpainted pages, writes back through `MainWindow._on_color_brush_committed` with full undo/redo and `current_image` sync, persists color via `QSettings`, and existing canvas/box cursor tests pass.
  </done>
</task>

<task type="auto">
  <name>Task 3: Add comprehensive headless test suite for Color Brush and run full-suite verification</name>
  <files>
    tests/test_gui_color_brush.py
  </files>
  <action>
    1. Create `tests/test_gui_color_brush.py` covering all requirements headlessly (using `qtbot`, `tmp_path`, and isolated `QSettings` INI monkeypatching — mirroring `tests/test_gui_canvas.py` and `tests/test_gui_inspector_styling.py` patterns):
       - **BrushBody color picker tests:**
         - Default color is `#ffffff` (swatch color + hex label); `set_brush_color("#12ab34")` updates swatch/label without emitting `brush_color_changed`.
         - Clicking `color_swatch` with monkeypatched `QColorDialog.getColor` returning a valid `QColor("#ff3366")` updates swatch/label and emits `brush_color_changed` once with `"#ff3366"`.
         - Cancelling the dialog (invalid `QColor()`) or picking the same color emits nothing.
       - **Canvas direct-pixel painting tests:**
         - Single-click dot and dragged stroke with `ToolMode.COLOR_BRUSH` paint the exact chosen RGB onto the working image, respect `brush_size`, leave mask planes empty, and emit zero `mask_modified` signals.
         - Painting on a fresh page (never inpainted) sets `_original_image_numpy` to the pre-stroke pixels (NOT the painted pixels), enables `Show Original` toggle (`show_original(True)` displays pre-paint pixels, `show_original(False)` displays painted pixels), and allows `ToolMode.RESTORE` to paint original pixels back over the Color Brush stroke.
         - Painting on an already-inpainted page preserves the pre-existing `_original_image_numpy` untouched (D-14).
         - Pressing while `Show Original` preview (`_showing_original=True`) is active is a silent no-op (no pixel change, no `color_brush_committed` emission).
         - Painting over a text box without Alt paints onto the working image underneath the box (Alt-gated box passthrough).
         - `color_brush_committed` payload carries clamped integer `x, y, w, h` and a `.copy()`-detached `pre_patch` whose mutation does not alias the live canvas buffer.
         - Cursor circle is visible under `ToolMode.COLOR_BRUSH` and updates its fill/pen when `set_brush_color` changes (contrasting dark pen for white `#ffffff`, color pen for dark colors like `#112233`).
       - **MainWindow integration, undo/redo, QSettings, persistence & export tests:**
         - `action_tool_color_brush` and `tools_strip.action_color_brush` are disabled with no page open and enabled once a page is loaded; `K` shortcut (or `set_active_tool(ToolMode.COLOR_BRUSH)`) syncs canvas, strip, and Tools menu.
         - Completing a Color Brush stroke updates `image_files[0].current_image`, marks session dirty, enables `action_show_original`, and pushes an image-history entry so `on_undo()` (`Ctrl+Z`) reverts the stroke and `on_redo()` (`Ctrl+Shift+Z`) reapplies it.
         - `QSettings` persistence: picking a brush color writes `"colorBrushColor"` to the isolated settings store; constructing a new `MainWindow` with the same settings store seeds both `brush_body` and `canvas` with that color.
         - Project persistence & typeset export: saving a `.mas` project via `project_io.save_project` and reloading via `project_io.load_project` (or `MainWindow` save/load) preserves the Color Brush pixels on the page image, and `bake_typeset_page` produces an exported image containing the Color Brush pixels underneath typeset text.
    2. Run `tests/test_gui_color_brush.py` first to verify all new tests pass cleanly.
    3. Run the full headless test suite ONCE at task close with `-n 2 --dist loadfile` (NEVER `-n auto`), confirming zero regressions against the `1772` baseline + new tests.
  </action>
  <verify>
    <automated>& "C:\Users\Stella\.pyenv\pyenv-win\versions\3.14.2\python.exe" -m pytest tests/test_gui_color_brush.py -x -q; if ($LASTEXITCODE -eq 0) { & "C:\Users\Stella\.pyenv\pyenv-win\versions\3.14.2\python.exe" -m pytest -q -n 2 --dist loadfile }</automated>
  </verify>
  <done>
    All new tests in `tests/test_gui_color_brush.py` pass and the full headless suite passes with zero regressions (`-n 2 --dist loadfile`). Working tree still has only the pre-existing uncommitted user changes in `manga_ai_studio/gui/main_window.py` (Recent Projects) and `tests/test_gui_project.py` plus untracked `.gsd/` and `.zcode/`.
  </done>
</task>

</tasks>

## Verification

- **Iteration (per task):** Run only the touched test files with the pinned interpreter (`C:\Users\Stella\.pyenv\pyenv-win\versions\3.14.2\python.exe -m pytest ... -x -q`).
- **Task close (once):** `& "C:\Users\Stella\.pyenv\pyenv-win\versions\3.14.2\python.exe" -m pytest -q -n 2 --dist loadfile`.
- **Git hygiene check:** Before each commit, verify `git status --short` and `git diff --cached` confirm that none of the user's pre-existing Recent Projects hunks in `manga_ai_studio/gui/main_window.py`, `tests/test_gui_project.py`, `.gsd/`, or `.zcode/` are staged.

## Success Criteria

1. User can select the **Color Brush** tool from the left tool strip, Tools menu, or shortcut `K`.
2. User can pick any RGB color via the swatch in the Brush panel (default `#ffffff`, persisted in `QSettings`) and adjust size with the existing Brush size slider/spinbox (1–300 px).
3. Dragging or clicking on the canvas paints solid color directly onto the working/final page layer without touching masks or running inpainting, with live bbox-only display refresh and Alt-gated box passthrough.
4. Strokes are undoable/redoable (`Ctrl+Z` / `Ctrl+Shift+Z`), compatible with `Show Original` (`P`) and `Restore` (`O`), saved in `.mas` projects, and included in Export Page and Export Typeset.
5. All new and existing tests pass headlessly with zero regressions and zero contamination of pre-existing uncommitted user changes.
