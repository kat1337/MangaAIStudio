# Quick Task 260917-x3j — RESEARCH: Reusable SFX/text stamp library

Grounded in the tree at `C:/Src/Manga AI Studio` (Python 3.14.2 / PySide6 6.10.1 pinned stack). All citations are `file:line` in the current tree.

## 1. Stamp model & storage

**Core dataclass — a new Qt-free `core/stamp_store.py`** (headless-testable, like `core/text_style.py`):

```python
STAMPS_SCHEMA_VERSION = 1

@dataclass
class Stamp:
    name: str
    text: str
    style: dict                      # verbatim TextStyle.to_dict() projection
    def to_dict(self) -> dict:
        return {"name": self.name, "text": self.text, "style": dict(self.style)}
    @classmethod
    def from_dict(cls, d) -> "Stamp": ...
        # tolerant: non-dict -> None (caller skips); name/text coerced via str();
        # empty text rejected at SAVE time only, never at load.

def load_stamps(path: Path) -> list[Stamp]:
    # {"version": 1, "stamps": [...]} ; missing file -> []; malformed JSON or
    # a NEWER version -> loguru warning + [] (never raise — a corrupt stamps
    # file must not abort app start or project open); unknown keys ignored.

def save_stamps(path: Path, stamps: list[Stamp]) -> None:
    # json.dumps(..., ensure_ascii=False, indent=2) through
    # project_io._atomic_write_bytes (project_io.py:116-133 — temp file +
    # os.replace; it mkdirs parents at :122, which covers ~/.manga_ai_studio).
```

Key discipline: the style block is `TextStyle.to_dict()` output and loads back **only** through `TextStyle.from_dict` (`text_style.py:285-365` — the V5 boundary: clamps, type checks, unknown keys ignored, `None` → defaults). Never hand-parse style fields. Where the GUI needs a live style: `style=TextStyle.from_dict(stamp.style)`.

**Global file location:** `Path.home() / ".manga_ai_studio" / "stamps.json"`. That dir is already the app's profile home — `diagnostics.logs_dir` defaults to `Path.home() / ".manga_ai_studio"` (`diagnostics.py:193`) and `install()` mkdirs it (`diagnostics.py:226`). Don't import diagnostics; just `mkdir(parents=True, exist_ok=True)` on save (the `_atomic_write_bytes` behavior covers it). Load once per session in MainWindow; save on every mutation (small file, atomic — no dirty-flag integration needed).

**Schema versioning:** `version` int from day one. Unlike the manifest (`load_project` hard-rejects a newer version, `project_io.py:713-717`), a stamps file from a NEWER version should be tolerated as "unreadable → ignore + warn": stamps are convenience data, not user work product (the `_recent_projects` stale-entry precedent, `main_window.py:3969-3972`).

## 2. Project persistence seam

**Recommend: sibling `stamps.json` next to `manifest.json`, written immediately (atomically) on every stamp mutation while `_project_dir` is set — NOT a manifest key, NOT riding the save worker.**

Assessment:
- **Manifest key** requires touching `save_project` (`project_io.py:605-637`) AND `save_project_incremental` (`project_io.py:640-684`), both of which build a fixed 3-key manifest dict (`:624-628`, `:669-673`), plus `load_project`'s projection (`:735`). Every save would rewrite a potentially large base64-adjacent blob, and `validate_meta` strictness (`project_io.py:969-1012`) signals the format's stance: the manifest stays minimal. Also the stamps would be unreadable by any external manifest consumer.
- **Page-entry storage** is wrong by construction — stamps are chapter-scoped, pages are independently written/eligible (`_eligible_save_pages`), and a stamp would ride whichever page happened to be dirty.
- **Sibling file** leaves `project_io` byte-identical. It does extend the D-02 non-destructive-overwrite family ("ONLY the owned manifest.json and *.mas files are ever written", `project_io.py:613-616`) — document the stamps file as owned in the plan.
- **Immediate write beats riding `_save_project`**: the save path is an async T-QHH pipeline (PREPARE snapshot → pooled `Worker` → generation/serial-guarded completion, `main_window.py:3003-3271`, `:3230-3270`); threading a stamps payload through it buys nothing for a ~KB JSON and risks the `force_as`/eligibility edge cases. On a stamp mutation with `_project_dir is None` (new unsaved session), defer the write to `_on_save_finished` (`:3319`, where `ctx["project_dir"]` lands at `:3349`).
- **Cross-session swap must clear project stamps** (260826-1by discipline). There are exactly FOUR swap seams, same places `_project_dir` is set/reset: `_load_project_session` (`main_window.py:3892-3911`), `_load_single_page_mas` (`:3939-3957`, resets to None), `_load_folder` (`:2216-2225`), `_set_pages` (`:2270-2280`). Each must reload-or-clear the Project Stamps list; the empty-list case renders as an empty section (context menu still disabled-safe).

## 3. Drag & drop mechanics

**Confirmed state:** `canvas.py` has NO `setAcceptDrops` / `dragEnterEvent` / `dragMoveEvent` / `dropEvent` and no `setDragMode` (grep: zero hits) — the field is clear. The app's own drag-drop precedent is widget-level `QListView` overrides in `file_table.py:164-211` (accept-by-MIME in enter/move, decode in drop).

**Recommended pattern:**
- **Source:** a `QListWidget` subclass per section body with `setDragEnabled(True)`, `setSelectionMode(SingleSelection)`, and a `startDrag(Qt.DropAction)` override that builds `QDrag(self)` + `QMimeData` carrying `application/x-mas-stamp` = the stamp's JSON (or its index + which library); `drag.exec(Qt.CopyAction)`. Avoid mouse-event reinvention — `startDrag` only fires on a real item drag, and clicks (selection) stay untouched.
- **Target:** on `EditorCanvas.__init__`: `self.setAcceptDrops(True)`. Override `dragEnterEvent`/`dragMoveEvent` on the **view** (QAbstractScrollArea routes viewport drag events to the view's handlers — this is the standard QGraphicsView pattern; a viewport event filter is unnecessary complexity). Accept only when `event.mimeData().hasFormat("application/x-mas-stamp")`; otherwise `event.ignore()` so nothing else changes behavior.
- **Coordinate mapping:** exactly the existing `_scene_pos` idiom — `self.mapToScene(event.position().toPoint())` (`canvas.py:1894-1899`; viewport-rect variant at `:2608`).
- **Creation path — mirror `_paste_boxes`, not `_commit_create`:** `canvas.py:3411-3469` is the proven template: `before = self.boxes_snapshot()` (CR-01 pre-snapshot), build a fresh `PageBox` (`origin=USER`, `payload` = new `TextBlock` with `text=stamp.text` AND `translation=stamp.text` — `current_focus_text` prefers translation, `text_renderer.py:294-314`; assignment form per `project_io.py:449-460`), `style=TextStyle.from_dict(stamp.style)`, fresh-box semantics (`bubble_no=None`, `mask/std_dev/fill_color/inpaint_override=None`, `edited=True`, `:3446-3453`), `BoxItem` + `_register_box_item` (the ONE construction path, `canvas.py:2729-2761`), select + primary, `set_pending_boxes_op_name(f"Dropped stamp '{name}'")`, ONE `boxes_modified.emit(before)`. Undo (via `_on_boxes_modified` → `push_boxes_state`, `main_window.py:4545-4564`) and Inspector sync (`:4573`) then ride for free. Initial rect: a nominal ~200×60 int rect centered on the drop point (int coords at the Box boundary per `_commit_create`, `canvas.py:3502-3503`); auto-fit governs the visual size.
- **No interference with existing mouse handling:** Qt delivers drag events as a separate channel from `QMouseEvent`s — pan (`mousePressEvent:1514-1567`), box hit-testing, and Alt+drag create are never invoked during a gallery drag. Add two guards in `dropEvent`: ignore when no page is loaded (empty scene) and when the inline editor is active (`self._inline_editor.is_active()`, the dispatch-guard precedent at `:1543`).
- **Wiring:** canvas owns a public `create_stamp_box(scene_pos, text, style_dict)` method (the `_paste_boxes` clone); its `dropEvent` calls it after decoding the MIME. The stamps panel needs no direct canvas reference — MainWindow mediates (single-subscription signal discipline, `main_window.py:233-253`).

## 4. Thumbnails

**Render with the real engine:** `layout()` + `paint()` (`text_renderer.py:948-1102`, `:1183-1216`) into a `QImage(w, h, Format_ARGB32)`:
1. Fill the chosen background color.
2. `painter.setClipRect(0, 0, w, h)` — `paint()` never clips (UI-SPEC A6, `text_renderer.py:41-42`), so long/overflowing text must be clipped at the thumbnail boundary (the bake's page-edge clipping precedent).
3. `result = layout(text, style, QRectF(0, 0, w, h), vertical=bool(style.vertical))` at a nominal thumbnail rect (~220×64 scene px); `paint(painter, result, style)`.
This is canvas ≡ bake ≡ thumbnail (D-01 single visual truth) and automatically inherits outline/glow/shadow/gradient/pattern/rotation.

**Auto-fit vs fixed size:** run the style as-is — auto-fit stamps shrink into the thumb; manual-size stamps render at their size and overflow (clip handles it). No special scaling.

**Contrast rule (concrete):** effective fill color = Color A (`style.color`) for all three fill types (pattern alpha is modulated BY Color A, `text_renderer.py:513-527`). Compute WCAG relative luminance L = 0.2126R' + 0.7152G' + 0.0722B' (linearized sRGB), ignoring alpha. Default background `#3a3a42` (the app's panel/divider gray, `side_panel.py:65`). If `contrast_ratio = (L1+0.05)/(L2+0.05)` between text and `#3a3a42` is **< 2.0**, flip that item's background to whichever of `#ffffff`/`#000000` yields the higher ratio. Very low alpha (< ~0.25) renders near-invisible on any background — acceptable; do not special-case.

**Caching:** bounded `OrderedDict` LRU keyed on `(text, md5 of json.dumps(style.to_dict(), sort_keys=True))`, capped ~32 — the exact `_tile_cache` pattern (`text_renderer.py:411-412, 457-510`). Render lazily on first section expansion / stamp add; invalidate by key change (rename doesn't change the key — thumbnails are text+style keyed, not name keyed). Pattern-tile base64 decode already rides the renderer's own LRU (`_decoded_scaled_tile`, `:457-510`), so repeated thumbnail passes over pattern stamps don't re-decode.

## 5. Pitfalls

- **QDrag lifetime:** keep `QDrag` parented to the list widget and hold a Python reference through `exec()`; do not let the `QMimeData` be garbage-collected mid-drag (build → exec in one local scope).
- **Do not simulate real OS drags in pytest-qt.** Test the canvas slot directly: synthesize the drop as a plain call to `canvas.create_stamp_box(QPointF(...), text, style)`; for the event layer, the `test_box_persistence.py:805-870` pattern is the house style (MagicMock event + monkeypatched `_scene_pos`). Existing undo contract test `test_create_box_pushes_one_undoable_entry` is the template for asserting exactly ONE undo entry per drop.
- **GUI-thread cost:** thumbnails are small (~220×64) — a few ms each with effects; still render lazily (on expand/add), never all-at-startup. Pattern stamps: first decode cost is bounded by the renderer's 8192px decode guard + 8-entry LRU (`text_renderer.py:404-411`); a 4 MB tile's decode is one-time per (tile, scale).
- **Stack-specific crashes:** on Python 3.14.2 / PySide6 6.10.1, `QPainterPath.addText`/`strokePath` and un-laid-out `QTextLayout` access-violate (probed, `text_renderer.py:24-32`) — thumbnails MUST go through `layout()`/`paint()`, never a glyph-path shortcut. Use `QDrag.exec()` (the 6.x spelling), not the removed `start()`.
- **Payload aliasing:** the stamp's style dict must be stored from `to_dict()`'s fresh projection (`text_style.py:255-283` — never the live dataclass state), and the dropped box gets `TextStyle.from_dict(...)` (a fresh instance) — a stamp can never alias a live box style (the Pitfall-8/`PageBox.copy` discipline, `text_style.py:5-7`).
- **Panel defaults:** `CollapsibleSection` constructs expanded (`side_panel.py:147`) and `_read_side_panel_expanded` (`main_window.py:4143`) defaults to expanded on a missing key — the stamps sections need their keys to default to **collapsed** (invert for these two keys only) to honor the user lock.
- **Empty text:** reject at save (toast/status, no dialog precedent needed); a stamp loaded with empty text is skipped on load, never crashes the gallery.

## 6. Integration anchors

- `main_window.py:470-514` (`_build_docks` section block) — add `section_stamps_global` / `section_stamps_project` via `SidePanel.add_section` (`side_panel.py:314-322`; call order = stacked order, Global on top); bodies are two instances of one new `StampsBody` list widget (the `BrushBody`/`DetectionSettingsBody` precedent, `tools_panel.py:91`, `:165`).
- `main_window.py:509-512` + `:4143` — D-02 restore loop; collapsed-by-default override for the two new keys.
- `main_window.py:516-552` (`_build_edit_section`) — precedent for a late-appended section + its own seed.
- `inspector_panel.py:632-641` — the "Set as Default Font" `QToolButton` row precedent → add a "Save as Stamp…" button in the Inspector (reads the selected box: `canvas._selected_box()`, `canvas.py:3083`; capture = `payload` focus text + `style.to_dict()`; no undo involvement).
- `canvas.py:3411-3469` (`_paste_boxes`) — the drop-creation template; `_register_box_item` (`:2729-2761`); `boxes_snapshot` (`:2868`).
- `canvas.py:1894-1899` (`_scene_pos`) — drop-position → scene mapping; `canvas.py:1514-1567` — the mousePress dispatch a drop must not touch.
- `main_window.py:4522-4584` (`_on_boxes_modified`) — the BOXES undo push + Inspector reload a drop rides for free.
- Session swaps (project-stamp clear/reload): `main_window.py:3892-3911` (project open), `:3939-3957` (single .mas), `:2216-2225` (folder), `:2270-2280` (`_set_pages`).
- Stamp persistence write: immediate in the mutation slots while `_project_dir is not None`; deferred-to-`_on_save_finished` (`main_window.py:3319`, ctx dir at `:3349`) when None. Global file: load once in `__init__`, save on mutation.
- `project_io.py:116-133` (`_atomic_write_bytes`) — the write helper for both stores; `project_io.py:449-460` — `TextBlock` construction form for the dropped box payload.
- Tests: `tests/test_gui_side_panel.py:33-38, 55-118` (`@pytest.mark.gui`, `ProfileManager(tmp_path)` window fixture, section-collapse assertions); `tests/test_box_persistence.py:805-870` (direct-slot create + undo-count assertions); core store tests headless under `tests/test_core/` (the `test_text_style` home, `text_style.py:44`).
