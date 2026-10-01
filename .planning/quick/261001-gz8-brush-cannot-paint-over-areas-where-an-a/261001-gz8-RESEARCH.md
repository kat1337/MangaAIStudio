# RESEARCH — 261001-gz8: brush cannot paint over previously-erased areas

All citations verified in the live tree (`manga_ai_studio/` unless noted). Locked decisions per
`261001-gz8-CONTEXT.md`: composite → `manual | (auto & ~erase)`; erase strokes dual-write a
destructive `CompositionMode_Clear` clear on `_mask_manual` PLUS the red ledger mark on
`_mask_erase`; per-stroke undo unchanged; no `.mas` migration.

## 1. Every erase-ledger touchpoint — correctness under the locked fix

| Site | Reads/writes ledger | Verdict under fix |
|---|---|---|
| `gui/canvas.py:780` `recompose_mask` | reads `erase_bin` (cached at 771-774) | **EDIT** — the formula line itself. |
| `gui/canvas.py:1921-1928` `_dual_write_stroke` | writes ledger via `paint_mask_stroke(plane, …, False)` (1925), invalidates `"erase"` (1928) | **EDIT** — add destructive clear on `_mask_manual` when `eraser`; invalidate BOTH keys (manual changed too). Shared by brush stroke moves (2171) and the click-dot path (`_begin_paint:1969`). |
| `gui/canvas.py:2195-2203` `_end_paint` RECT branch | rect erase: display clear 2196, plane mark 2199, invalidate `"erase"` 2200-2202 | **EDIT** — same dual-write + both-key invalidation. |
| `gui/canvas.py:2204-2213` `_end_paint` LASSO branch | lasso erase: display clear 2206, plane mark 2209, invalidate `"erase"` 2210-2212 | **EDIT** — same dual-write + both-key invalidation. |
| `gui/canvas.py:1930-1970` `_begin_paint` click-dot | display dot 1966 (`Clear` if eraser / `SourceOver` if brush, via `mask_editor._get_painter:110-115`); dual-write 1969 delegates to `_dual_write_stroke` | No direct edit — fixing `_dual_write_stroke` covers it. |
| `gui/canvas.py:927-945` `clear_mask` | fills erase transparent 940, invalidates 943, recomposes 944, emits once 945 | **Correct as-is** — empty planes ⇒ empty composite under either formula. No semantic change. |
| `gui/canvas.py:863-896` `consume_mask_display` | fills erase 892 | Correct as-is (all planes emptied). |
| `gui/canvas.py:784-805` `planes_snapshot` | packs `_mask_erase` (800) | Correct as-is — snapshot already captures manual+erase, so a dual-write erase stroke snapshots/restores **atomically** (locked undo decision; no format change). |
| `gui/canvas.py:807-861` `set_planes` (restore) | copies erase 852, invalidates both 860, recomposes 861 | Correct as-is — restore recomposes under the new formula. |
| `gui/canvas.py:971-1011` `apply_undo_mask` | unpacks `erase_packed` (1009) → `set_planes` | Correct as-is; docstring at 982 still quotes the old formula — update comment only. |
| `gui/canvas.py:553-566, 610-615, 1270-1283` plane (re)seeds | null/reseed erase | Correct as-is (replacement sites already drop both cache keys). |
| `gui/main_window.py:2808-2825` D-11 page-switch flush | packs `_mask_erase` → `imf.mask_erase` (2824-2825) | Correct as-is — packs live planes; dual-write lands before the pack. |
| `gui/main_window.py:3228-3237` `_snapshot_current_page` | packs erase (3236-3237) | Correct as-is. |
| `gui/main_window.py:3243-3270` `_page_plane_keys` → `core/project_io.py:596-598` `erasemask.bin` write; load `project_io.py:868` → `main_window.py:4000/4098` → restore `main_window.py:2944-2955` (page switch) and `4130-4152` (`_display_page_state`) | `.mas` round-trip | **Format unchanged, no migration (locked).** NEW behavior beyond formulas: old saves whose packed manual plane still contains erased-over hand strokes (old erase never removed manual pixels) will **re-show those strokes** on load until re-erased — the release-note item (CONTEXT lines 46-50). Applies to both restore sites. |
| `gui/main_window.py:7083-7089` `_run_inpaint_task` worker | composes `inpaint_binary = where(erase>0, 0, manual\|auto)` — explicit "mirror canvas.recompose_mask" | **NEEDS MATCHING CHANGE** → `manual_bin \| (auto_bin & ~erase_bin)`. Otherwise LaMa inpaints a different region than the canvas displays (the shipped bug would survive visually-fixed). |
| `core/batch_runner.py:313-319` batch worker | reads `page.mask_erase` (313-314), same old formula at 319 | **NEEDS MATCHING CHANGE** (same mirror). |
| `gui/main_window.py:6762-6788` fill dispatch, `6886-6911` inpaint dispatch | pass `manual_bin`/`erase_bin` separately (6770, 6895) | Correct as-is once the worker composites with the new formula. Side benefit: the `manual_has` gate (6748-6754) now correctly ignores destructively-erased manual pixels. |
| `gui/main_window.py:4951-4957` `_on_mask_modified` push hook, `core/history_manager.py:88,114,140,166` | snapshot value only (duck-typed `.copy()`) | Correct as-is (locked). |
| `gui/main_window.py:1964-1987` geometry op | rebuilds all planes from transformed composite (`set_planes(None, None, new_mask_bin)`) | Correct as-is — manual/erase transparent ⇒ formula-agnostic. |
| `core/mask_planes.py:84-118` `MaskPlanesSnapshot`, `core/image_file.py:115-121,173-187`, `core/mask_editor.py:229-255` pack/unpack | representation only | Correct as-is. |

**Summary of NEW behavior beyond the locked decisions:** (a) the two worker mirrors above diverge
unless edited — treat them as in-scope; (b) old-save repaint-on-load (accepted, release-note);
(c) undoing an erase stroke now also restores the destructively-cleared manual pixels (already
atomic via the snapshot — visible effect only). `clear_mask` semantics do NOT change.

## 2. Minimal edit set

1. **`canvas.py:780`** — `composite = manual_bin | (auto_bin & ~erase_bin)` (one line; all operands uint8 0/255).
2. **`canvas.py:1921-1928` `_dual_write_stroke`** — after the existing plane mark, when `eraser`:
   `paint_mask_stroke(self._mask_manual, p1, p2, self.brush_size, True)` (destructive `Clear`),
   guarded like 1924; invalidation becomes `self._invalidate_plane_bin_cache()` (drop BOTH) when
   `eraser`, `"manual"` otherwise. Covers brush-move (2171) and click-dot (1969) paths.
3. **`canvas.py:2195-2203` RECT / `2204-2213` LASSO** — same addition: `paint_mask_rect(self._mask_manual, self._start_pt, curr, True)` / `paint_mask_lasso(self._mask_manual, self._lasso_path, True)` when `eraser`; invalidate both keys (replace the `"erase" if eraser else "manual"` at 2200-2202 / 2210-2212).
4. **Cache keys**: `_invalidate_plane_bin_cache` (717-735) itself is unchanged — erase strokes now call it with `None` (both keys); paint strokes keep `"manual"`. Its docstring line 720-723 ("in-stroke paint paths mutate ONE plane") needs a one-line update.
5. **Worker mirrors** (required for parity): `main_window.py:7089` and `batch_runner.py:319` → `manual_bin | (auto_bin & ~erase_bin)`.
6. **Comment/docstring-only** (formula text, no behavior): `canvas.py:634, 740, 982, 2218`; `mask_planes.py:10-11, 91-93`; `_active_stroke_plane` docstring 1911-1917.

No changes needed in `set_planes`/`apply_undo_mask`/`planes_snapshot`/`clear_mask`/persistence.

## 3. Live-paint feedback path stays consistent

Mid-drag the display composite `self._mask` is painted directly: dot at `canvas.py:1966`, stroke at
`2170` (eraser ⇒ `CompositionMode_Clear`, brush ⇒ `SourceOver`, dispatched in
`mask_editor.py:110-115`), refreshed at 1970/2173, and `recompose_mask()` only runs at commit
(`canvas.py:2220`, never from mouse-move — docstring 756-760). Today the stroke "vanishes on
release" because 2220 recomposes with the ledger-subtracts-everything formula at 780. After the
fix the two paths agree by construction: brush-over-erased shows live (`SourceOver` on `_mask`)
and survives commit (`manual` unconditional); erase clears live (`Clear` on `_mask`) and commit
reproduces it (manual destructively cleared + ledger gating only auto). No live-path edits needed.

## 4. Test coverage

**Existing coverage** (`tests/test_gui_mask_planes.py` is the home; pytest-qt `qtbot`, `@pytest.mark.gui`,
helpers `_canvas_with_page`/`_drive_brush_stroke`/`_rect_bin` at lines 53-108):
`test_composite_equals_manual_or_auto_minus_erase` (237), `test_erase_ledger_survives_redilate` (253),
`test_eraser_stroke_dual_writes_ledger_plane` (367), `test_planes_snapshot_round_trips_through_set_planes`
(393), undo family (663, 738, 761, 789), cache tests in `tests/test_gui_canvas.py` (1283, 1305).

**Will need updating (assert the OLD formula / old dual-write):**
- `test_gui_mask_planes.py:237` `test_composite_equals_manual_or_auto_minus_erase` — expected at 248 is `(manual | auto) & ~erase`; new expected `manual | (auto & ~erase)` (its erase rect sits inside manual, so the hole disappears).
- `test_gui_mask_planes.py:416-419` (inside `test_planes_snapshot_round_trips_through_set_planes`) — same expected-formula change.
- `test_gui_mask_planes.py:383-385` — "an erase stroke must not touch the manual plane" flips: now asserts the destructive clear (seed manual content, assert cleared) + ledger mark.
- Module docstring formula at `test_gui_mask_planes.py:8` (and 256-257, 368-371 docstrings).
- Still green unchanged: `test_erase_ledger_survives_redilate` (manual empty ⇒ identical), `test_canvas_eraser_tool_clears` (`test_gui_canvas.py:442` — manual cleared destructively ⇒ composite empty), cache tests (brush-only), `test_gui_gap_closure.py` consume/detect-refresh tests, `test_core/test_project_io.py` plane round-trips (formula-agnostic), `test_gui/test_batch_inpaint_parity.py` (manual/erase zero in fixture, line 63).

**New regression tests** (locked decision — all three paint tools; put in `tests/test_gui_mask_planes.py`,
drive erase then paint over the same region via `_drive_brush_stroke` / `_mouse_event` rect+lasso
press-release, assert composite pixels survive the commit recompose):
- `test_brush_repaint_over_erased_area_survives_commit`
- `test_rectangle_repaint_over_erased_area_survives_commit`
- `test_lasso_repaint_over_erased_area_survives_commit`
- plus `test_erase_stroke_dual_writes_clear_and_ledger` (manual cleared + ledger marked), and worker-parity updates if the mirrors change (`test_core/test_batch_runner.py`).

**Run with the pinned interpreter** (AGENTS.md:13, 20): `C:\Users\Stella\.pyenv\pyenv-win\versions\3.14.2\python.exe -m pytest tests/test_gui_mask_planes.py -q` (bash: quote the path).

## RESEARCH COMPLETE
