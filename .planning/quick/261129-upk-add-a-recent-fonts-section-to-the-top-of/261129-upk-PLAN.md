---
task: 261129-upk
title: "Recent Fonts section at the top of the Inspector font selector — recent families first, the current family present in both Recent and the full list, selection always on the Recent entry"
mode: quick
validated: false
interpreter: C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe
suite_baseline: 1725   # derived LIVE at planning time: `pytest --collect-only -q` = 1725 at HEAD 62ecc32 (matches STATE.md's last row). tests/test_gui_inspector_styling.py alone = 42 passed + 2 skipped (offscreen) at HEAD.
phase: quick-261129-upk
plan: 01
type: execute
wave: 1
depends_on: []
files_modified:
  - manga_ai_studio/gui/recent_fonts.py
  - manga_ai_studio/gui/inspector_panel.py
  - manga_ai_studio/gui/main_window.py
  - tests/test_gui_recent_fonts.py
  - tests/test_gui_inspector_styling.py
autonomous: true
requirements: [UPK-01, UPK-02, UPK-03]
user_setup: []
estimate:
  tokens: 120000
  raw_tokens: 120000
  tasks: 3
  confidence: low   # estimate-calibration: 0 samples (< min 3) -> derived 'low', factor 1 (not applied)

must_haves:
  truths:
    - "UPK-01 Recent section: loading a box whose family F is installed puts F at the TOP of the font dropdown inside a new Recent section = a non-selectable muted semibold 'Recent' header row, then the recent family rows (each rendered in its own font exactly like every full-list row), then a non-selectable 1px divider row, then the full family list (which still contains F). A panel with no recents shows NO section rows (rowCount == the family count)."
    - "UPK-02 The current family is present in BOTH sections: after any load the proxy model contains exactly TWO rows whose DisplayRole is F — the RECENT row first, the full-list row second."
    - "UPK-03 Selection always on the Recent entry: whenever the font popup opens, and right after every box load / multi-selection load / filter change, font_combo.currentIndex() is the FIRST row matching the displayed family (its RECENT row) — never the full-list duplicate. Probed on this stack: setCurrentText NEVER moves the current index, so the anchor is an explicit setCurrentIndex(findText(...)) inside ONE panel settle routine."
    - "Recents rule (defaults recorded under Assumptions): MRU order, cap 8, INSTALLED families only. A family enters recents when a box showing it is loaded (single selection, or a multi-selection with one common family) and when a font commit fires. It never enters on clear(), on the Mixed display, as an uninstalled family, on a Set-as-Default click, or from filter typing."
    - "No spurious commits: every recents row change, filter change and popup-about-to-open runs inside ONE font_combo.blockSignals(True) window followed by the display restore + Recent-entry anchor (the settle protocol, Design D5). Zero font_combo.currentTextChanged emissions come from loads, recents churn, filter keystrokes or popup open. The WR-01 / T-07-18 free-text gate is unchanged and intact by construction: section rows carry NO DisplayRole text, so findText('Recent') is -1 and typing the header label can never commit."
    - "Keyboard stepping keeps working: with the popup closed, Down / Up step through the Recent rows, skip the divider and continue into the full list WITHOUT looping (recents DATA updates at once; the ROWS re-order only at the next settle). Qt 6.10 already skips non-enabled rows in both open- and closed-popup navigation (probed) — add no key handling."
    - "Filter: 'Filter fonts…' filters the Recent rows exactly like the full-list rows (a family is visible in both sections or in neither); the header + divider stay while at least one recent family matches and vanish otherwise; the displayed family never changes while filtering."
    - "Persistence: recents survive restarts through QSettings key 'recentFonts' in the window's single-sourced _settings() store (the recentFiles / recentProjects convention). MainWindow seeds the Inspector at startup (families no longer installed are dropped) and writes on every real change. A bare InspectorPanel() — every existing test — persists nothing and starts with empty recents."
    - "Suite ledger honesty: full suite expected 1725 + 24 new = 1749 collected; only the known environmental families (clipboard/COM + viewport ghost) may fail, each triaged by a file-alone run — nothing weakened. The 42 pre-existing tests in tests/test_gui_inspector_styling.py pass with ZERO edits to existing test functions."
  artifacts:
    - ".planning/quick/261129-upk-add-a-recent-fonts-section-to-the-top-of/261129-upk-PLAN.md"
    - ".planning/quick/261129-upk-add-a-recent-fonts-section-to-the-top-of/261129-upk-SUMMARY.md (executor-created)"
    - "manga_ai_studio/gui/recent_fonts.py (NEW: MAX_RECENT_FONTS, RECENT_FONTS_KEY, RowKind, RecentFontsModel, RecentFontsFilterProxy, RecentFontComboBox, RecentFontsDelegate)"
    - "manga_ai_studio/gui/inspector_panel.py (new font model stack + settle protocol + recent_fonts_changed / recent_fonts() / set_recent_fonts())"
    - "manga_ai_studio/gui/main_window.py (_recent_fonts reader + _on_inspector_recent_fonts_changed writer + startup seed)"
    - "tests/test_gui_recent_fonts.py (NEW, 15 items) + tests/test_gui_inspector_styling.py (+9 items, all appended in one new section)"
  key_links:
    - "manga_ai_studio/gui/inspector_panel.py:602-633 (font combo build block — the stack replaced here; KEEP the attribute name _font_proxy: tests read panel._font_proxy.rowCount()/data() and assert view.model() is panel._font_proxy), :911 (__init__ ends in self.clear() — why a fresh panel must record nothing), :1025-1068 (load_multi_selection font block), :1280-1297 (_load_style_section — the single load choke point for load_box AND clear), :1733-1745 (clear), :2004-2018 (_on_font_widget_changed / _emit_style_font_if_changed — the WR-01 gate + commit path), :2020-2047 (_on_font_filter_changed), :2049-2064 (_on_default_font_clicked — unchanged)"
    - "manga_ai_studio/gui/main_window.py:131-134 (MAX_RECENT_FILES / MAX_RECENT_PROJECTS = 8 — the cap precedent), :156-157 (_QSETTINGS_ORG/_APP), :532 (InspectorPanel construction), :3345-3348 (_settings seam), :3360-3383 (_recent_files / _add_recent_file — the reader/writer pair mirrored), :5119-5150 (Inspector wiring block — seed + connect land right after it), :5579-5603 (_inspector_style_commit — it RE-LOADS the panel synchronously, so the commit path records BEFORE calling the callback), :5674-5677, :5844-5854 (defaultFontFamily writer — the sibling font persistence chain)"
    - "manga_ai_studio/gui/theme.py (TEXT_MUTED #9a9aa2 + DIVIDER #3a3a42 — the ONLY colors the delegate may use; zero new hex)"
    - "tests/test_gui_inspector_styling.py:35-41 (_make_inspector), :44-55 (_isolate_settings), :106-136 (_pagebox_with_style / _style_callbacks), :356-405 (free-text gate test), :490-506 (_window_with_page), :1065-1184 (the two font-filter tests that pin _font_proxy row counts — must stay green unedited)"
    - "tests/test_gui_detection_settings.py:502 (the class-level `lambda self: QSettings(ini)` monkeypatch precedent — needed because the startup seed reads settings inside MainWindow.__init__)"
---

# Quick Task 261129-upk: Recent Fonts section in the Inspector font selector

## Objective

Add a **Recent Fonts** section to the top of the Inspector's font dropdown
(`QFontComboBox`): recent families listed first, the current family present in
both Recent and the regular list, and the selection always on the Recent entry.

Requirement IDs (the three clauses of the quick description):

- **UPK-01** — a Recent section at the top of the font selector, recent families first.
- **UPK-02** — the current family is present in both Recent and the regular list.
- **UPK-03** — the selection is always on the Recent entry.

Three tasks, one vertical slice each: (1) the model stack + the Inspector
settle protocol (session-scoped — the section works end to end), (2) the edge
pins that keep the slice safe (filter, keyboard stepping, inert section rows,
delegate forwarding, font-list changes), (3) cross-session persistence through
MainWindow's QSettings store + the full-suite close.

## Context — verified at planning time (HEAD 62ecc32, working tree clean apart from .gsd/)

**Live baselines.** Full suite `--collect-only -q` = **1725 collected**.
`tests/test_gui_inspector_styling.py` alone = **42 passed, 2 skipped** in ~6 s
offscreen (the 2 skips are the `needs_real_platform` "Yu Gothic UI" tests —
`.ttc` system fonts do not load offscreen). Pinned interpreter for every
command: `C:\Users\Stella\.pyenv\pyenv-win\versions\3.14.2\python.exe`. Never
pass `-n auto`; the full suite runs once at task close with `-n 2 --dist loadfile`.

**Stack:** PySide6 **6.10.1** (Qt 6.10.1) on Python 3.14.2, dark Fusion theme.

**Probed facts (measured this session in the pinned interpreter, offscreen, on a
stand-in model with the exact row layout below). Treat these as ground truth —
do not re-derive them, and do not design against them:**

| # | Fact | Consequence for this plan |
|---|------|---------------------------|
| P-1 | `QComboBox.setCurrentText()` on this editable combo sets the line-edit text and **never moves the current index**, even when the text matches a row. `findText()` DOES return the first match. | The orchestrator note "findText/setCurrentText resolve to the FIRST match" is half right. Selection on the Recent row needs an explicit `setCurrentIndex(findText(...))`. Today the app's index is simply never synced to the displayed family. |
| P-2 | Inserting rows above the current index shifts the index to keep the same item; a `dataChanged` on the current row makes `currentText()` follow the row (a reorder flipped the displayed family). | Recents churn must never run where the combo can observe it unblocked. |
| P-3 | A `modelReset` on the combo's model with signals UNBLOCKED leaks `currentTextChanged('')` then another text change. Blocked, with the display restored afterwards: zero leaks. | The settle window is mandatory, not cosmetic. |
| P-4 | The default delegate of a `QFontComboBox` is Qt's private `QFontFamilyDelegate` (an `QAbstractItemDelegate` subclass); the internal font model returns `FontRole`/`SizeHintRole` = None. | Replacing the delegate with a `QStyledItemDelegate` subclass would DROP the per-family preview rendering. Compose with the original delegate instead (probed: normal rows render pixel-identical through the composition). |
| P-5 | Rows whose flags lack `ItemIsEnabled` are skipped by keyboard navigation with the popup open AND closed (Up/Down/Home skip the divider), and a popup click on such a row never changes the selection (it does emit `activated(currentIndex)` and closes the popup). | No custom key handling. A viewport event filter that swallows mouse events over section rows keeps the popup open and emits nothing (probed). |
| P-6 | With the popup closed, arrow keys change the item and emit `currentTextChanged` — in this app that is a live font commit per press (pre-existing behavior, untouched). | If a commit immediately re-ordered the Recent rows and re-anchored, Down through two recents would loop forever between them. Hence the data/rows split in D2. |
| P-7 | `QComboBox.setModel` deletes the model it previously owned; the existing code reparents the font model to the proxy first. | Keep that ownership order: reparent the font source to the new list model BEFORE `setModel`. |
| P-8 | A composing `QAbstractItemDelegate` wrapper + the viewport guard + a reset-based flush inside a blocked window: zero signal leaks across load, MRU reorder, filter set/clear and popup open; closed-popup Down x8 progressed through every row without repeating. | The protocol in D5 is verified end to end. |

**Project precedent applied:** Recent Files / Recent Projects (QSettings
`recentFiles` / `recentProjects`, cap 8, reader/writer pair in MainWindow);
`default_font_requested` → MainWindow persists `defaultFontFamily` (the panel
stays a pure emitter with zero store references); Inspector Style-section chrome
(`QLabel#styleHeaderLabel` 12px semibold `#9a9aa2` + `QFrame#styleDivider`
`#3a3a42`); "Mixed" sentinel never leaves the widget layer (Pitfall 7); WR-01
one-commit-per-real-change; "nothing weakened" test culture.

## Assumptions — defaults chosen for the open product decisions (override any of these before execution)

No user answers exist for these (default quick mode). Each default follows
project precedent or the conventional behavior for this kind of UI.

| # | Decision | Default | Rationale |
|---|----------|---------|-----------|
| A-1 | Persist recents across sessions? | **Yes** — QSettings key `recentFonts` in the same `_settings()` store | The direct precedent: recent files and recent projects persist there, and so does the sibling `defaultFontFamily`. |
| A-2 | Maximum recent families | **8** | `MAX_RECENT_FILES` and `MAX_RECENT_PROJECTS` are both 8. |
| A-3 | Visual delimiter | **Non-selectable "Recent" header row + non-selectable 1px divider row**, colored from `theme.TEXT_MUTED` / `theme.DIVIDER` | Mirrors the Inspector's own Style-section chrome (header + 1px divider). |
| A-4 | When a family enters recents | **On box load (single, or multi-selection with one common family) AND on font commit.** Not on `clear()`, Mixed, an uninstalled family, Set-as-Default, or filter typing | "The current family is always present in Recent" must hold whenever the Inspector shows a box — a font set last session or by paste/stamp/undo only surfaces through a load. `clear()` shows no box, so it must not record. |
| A-5 | Does the filter box filter the Recent rows? | **Yes, symmetrically**; header + divider stay while at least one recent family matches, otherwise the whole section is hidden | Keeps "present in both sections" true under filtering: the two rows of one family are visible together or hidden together. A non-matching current family is hidden in both, as today. |
| A-6 | Order inside Recent | **Most recently used first** | `_add_recent_file` / `_add_recent_project` move-to-front convention. |
| A-7 | Uninstalled families | **Never enter recents.** A box whose font is missing keeps today's display (the name as free text) | It cannot be in the regular list, so putting it in Recent would break "present in both" and would let the `findText` gate pass for a font the renderer cannot load (T-07-18). |
| A-8 | Selection during keyboard stepping | With the popup closed the cursor stays where the user is stepping; it re-anchors to the Recent entry when the popup next opens or a box loads | Required to avoid the P-6 loop. The user never sees the index while the popup is closed. |
| A-9 | "Clear Recent Fonts" affordance | **Not added** | Not requested. |

Out of scope (not changed): the live per-press font commit from closed-popup
arrow keys (pre-existing); the `Mixed` sentinel design; any font-management UI.

## Design

**D1 — Row layout** (the combo's model is the proxy; rows below are list-model
rows, the proxy preserves their order):

| Rows | Kind | Content | Flags | DisplayRole |
|------|------|---------|-------|-------------|
| 0 | HEADER (only when recents ≥ 1) | nothing visible; delegate paints "Recent" | `NoItemFlags` | None (`AccessibleTextRole` = "Recent") |
| 1..R | RECENT | recents in MRU order; every role forwarded from that family's font-source row | the source row's flags | family name |
| R+1 | SEPARATOR (only when recents ≥ 1) | nothing visible; delegate paints a 1px divider | `NoItemFlags` | None |
| R+2.. | FAMILY | the whole font list in source order | the source row's flags | family name |

Section rows carry **no DisplayRole/EditRole text**, so `findText` can never
match them and they can never become `currentText()`.

**D2 — `RecentFontsModel(QAbstractListModel)`** in
`manga_ai_studio/gui/recent_fonts.py`. Constructed with ANY
`QAbstractItemModel` as `font_source` (the combo's internal model in
production; a `QStandardItemModel` in unit tests). It keeps two things apart:

- *Recents DATA* — `remember(family)` (MRU move-to-front, installed-only,
  cap `MAX_RECENT_FONTS`; returns False and emits nothing when the list did not
  change), `set_recent_families(iterable)` (silent seed: keeps `str` values
  that are installed, de-duplicates, caps; never emits), `recent_families()`,
  `is_installed(family)`. A real change emits `recents_changed(list)`.
- *ROWS* — changed only by `flush()` (no-op and returns False when clean;
  otherwise applies the pending data with `beginResetModel`/`endResetModel`).
  `kind(row)` returns `RowKind.HEADER / RECENT / SEPARATOR / FAMILY`.
  `KIND_ROLE = Qt.ItemDataRole.UserRole + 1` carries the kind through
  `data()`. `any_recent_matches(regexp)` answers the proxy's chrome rule.

A font-source structural change (`rowsInserted`, `rowsRemoved`,
`modelReset`, `layoutChanged`) rebuilds the family→source-row index, drops
recents whose font vanished (emitting `recents_changed` if the list changed),
resets the model, then emits `font_list_changed` so the owner can re-settle.

**D3 — `RecentFontsFilterProxy(QSortFilterProxyModel)`** keeps the existing
contains-match filter for RECENT and FAMILY rows (super call) and adds one
rule: a section row is accepted when the filter pattern is empty, otherwise
when `any_recent_matches(self.filterRegularExpression())`. The existing
`setFilterKeyColumn(0)`, case-insensitivity and `QRegularExpression.escape`
input stay exactly as they are (T-07-20).

**D4 — `RecentFontComboBox(QFontComboBox)` + `RecentFontsDelegate`.** The
subclass adds a no-arg `about_to_show_popup` signal emitted at the top of a
`showPopup()` override, BEFORE `super().showPopup()` positions and scrolls the
popup. The delegate is a `QAbstractItemDelegate` that COMPOSES the combo's
original delegate (captured from `font_combo.itemDelegate()` BEFORE
`setItemDelegate` — the original is not deleted and stays owned by the combo's
container): `paint`/`sizeHint`/`editorEvent`/`helpEvent` forward to it for
RECENT and FAMILY rows; HEADER rows paint "Recent" in `QFont(option.font)` at
pixel size 12, weight 600, color `theme.TEXT_MUTED`, left-aligned with the
item-view text margin (`PM_FocusFrameHMargin` + 1) and 4px above/below;
SEPARATOR rows paint a 1px `theme.DIVIDER` line, 9px tall. The delegate also
installs itself as an event filter on `font_combo.view().viewport()` and
swallows mouse press / release / double-click / move events whose
`view.indexAt(pos)` is a section row.

**D5 — Inspector settle protocol** (all in `inspector_panel.py`):

- `_show_font_family(text)` — display + anchor. `row = findText(text)` (or -1
  for empty text); if `row != currentIndex()`, `setCurrentIndex(row)` (the
  FIRST match — the Recent row; -1 for free text / Mixed / filtered out); then
  `setCurrentText(text)` if the displayed text differs. Callers hold a
  blocked-signals window.
- `_settle_recent_fonts(text=None, filter_regexp=None)` — the ONLY place rows,
  the filter, the display and the anchor change. `text=None` keeps whatever is
  currently displayed (capture `font_combo.currentText()` at entry, BEFORE the
  flush, because the flush resets the model). Body: block → optionally
  `_font_proxy.setFilterRegularExpression(filter_regexp)` →
  `_font_list_model.flush()` → `_show_font_family(text)` → unblock (try/finally).
- `_remember_recent_font(family)` — DATA only: returns for empty / `"Mixed"`,
  else `_font_list_model.remember(family)`. The model's `recents_changed` is
  connected straight to the panel's new class-scope
  `recent_fonts_changed = Signal(list)` (MainWindow persists it).
- Call sites:
  - `_load_style_section(style, rendered_size_px=None, remember_font=True)`:
    `remember_font` → `_remember_recent_font(style.font_family)`; then
    `_settle_recent_fonts(style.font_family)`; then `_loaded_style_font =
    font_combo.currentText()` (unchanged semantics). `clear()` calls
    `_load_style_section(TextStyle(), remember_font=False)`.
  - `load_multi_selection`: one common family → remember + settle(family);
    differing → `_settle_recent_fonts("Mixed")` (the sentinel stays display
    only; the anchor resolves to -1).
  - `_emit_style_font_if_changed`: after the unchanged WR-01 gate and
    `family != _loaded_style_font`, call `_remember_recent_font(family)`
    BEFORE `on_style_font(family)` — MainWindow's commit re-loads the panel
    synchronously, and the nested load then finds the family already recent,
    so exactly one `recent_fonts_changed` fires per real change.
  - `_on_font_filter_changed(text)`: build the escaped case-insensitive regexp
    exactly as today, then `_settle_recent_fonts(self._loaded_style_font or
    None, filter_regexp=regexp)`.
  - `font_combo.about_to_show_popup` → `_settle_recent_fonts` (re-anchor so the
    popup opens on the Recent entry). `_font_list_model.font_list_changed` →
    `_settle_recent_fonts`.
- Public: `recent_fonts()`; `set_recent_fonts(families)` = model seed (silent)
  + `_settle_recent_fonts()`; returns the normalized list.
- `_on_default_font_clicked` and the `findText(family) == -1` gate are NOT
  modified — D1 makes section rows unmatchable.

**D6 — MainWindow persistence** mirrors `_recent_files` / `_add_recent_file`:
`_recent_fonts()` reads `RECENT_FONTS_KEY` (unwrap a bare single string to a
one-element list — QSettings returns one for a single-entry list), keeps
non-empty `str` values; `_on_inspector_recent_fonts_changed(families)` writes
`[str(f) for f in families]`. Right after the Inspector wiring block:
connect `recent_fonts_changed` to the writer, then
`self.inspector_panel.set_recent_fonts(self._recent_fonts())`. Seeding is
silent; stale entries are dropped at read time and rewritten only on the next
real change (the `_recent_projects` behavior).

<threat_model>
ASVS Level 1, block threshold high. Code-internal desktop GUI change. No
network, no package installs (PySide6 / pytest / pytest-qt are already pinned),
no file-format change; the only new persisted state is one local QSettings
string list.

## Trust Boundaries

| Boundary | Description |
|----------|-------------|
| QSettings store → app startup | `recentFonts` is user-writable local data read at startup |
| combo line edit → style commit | free text typed into the editable combo crosses into `TextStyle.font_family` via the WR-01 gate |
| "Filter fonts…" box → proxy | user text becomes a match expression |
| font-list model churn → combo signals | row changes can make Qt emit `currentTextChanged`, which the panel turns into a commit |

## STRIDE Threat Register

| Threat ID | Category | Component | Severity | Disposition | Mitigation Plan |
|-----------|----------|-----------|----------|-------------|-----------------|
| T-upk-01 | Tampering | `recentFonts` QSettings read (`_recent_fonts`) | low | mitigate | str-only coercion, bare-string unwrap, then `RecentFontsModel.set_recent_families` keeps installed families only and caps at 8 — garbage can never reach a row |
| T-upk-02 | Tampering | free text in the editable combo vs the new header row | medium | mitigate | section rows carry no DisplayRole (D1), so the `findText(family) == -1` WR-01 / T-07-18 gate rejects the header label unchanged; pinned by `test_typing_header_text_never_commits` |
| T-upk-03 | Tampering (integrity of box styles) | model churn emitting `currentTextChanged` → spurious font commit + bogus undo entry | medium | mitigate | D5: rows/filter/anchor change only inside `_settle_recent_fonts` under `blockSignals`; pinned by the zero-emission tests (probed: an unblocked reset leaks a text change) |
| T-upk-04 | Tampering | "Filter fonts…" input | low | mitigate | unchanged: `QRegularExpression.escape` + contains match, case-insensitive (T-07-20) |
| T-upk-05 | Denial of service | recents growth under rapid selection churn | low | mitigate | cap 8 in the model; QSettings write only on a real list change |
| T-upk-06 | Information disclosure | recent font names on disk | low | accept | local UI preference data in the same store as recent file paths; nothing leaves the machine |
| T-upk-SC | Tampering | package installs | low | accept | this plan installs nothing — no package-manager task exists, so the legitimacy gate has nothing to audit |
</threat_model>

<tasks>

<task type="tracer">
  <name>Task 1: Recent Fonts stack + settle protocol in the Inspector (session-scoped)</name>
  <precondition>The pinned interpreter runs tests/test_gui_inspector_styling.py green at HEAD before any edit (42 passed, 2 skipped offscreen).</precondition>
  <files>manga_ai_studio/gui/recent_fonts.py, manga_ai_studio/gui/inspector_panel.py, tests/test_gui_recent_fonts.py, tests/test_gui_inspector_styling.py</files>
  <behavior>
    - Model with a fake font source (QStandardItemModel rows Alpha, Beta, Gamma, Delta): remember("Beta") returns True, recent_families() is ["Beta"], rowCount() is STILL 4, exactly one recents_changed(["Beta"]); flush() returns True and rowCount() becomes 7 with kinds header, recent, separator, family x4; the recent row's DisplayRole is "Beta"; a second flush() returns False.
    - Section rows: flags() equals Qt.ItemFlag.NoItemFlags; data(DisplayRole) is None; data(KIND_ROLE) is RowKind.HEADER / RowKind.SEPARATOR; the header's data(AccessibleTextRole) is "Recent".
    - Combo stack (real RecentFontComboBox, real font database, families chosen at runtime from QFontDatabase.families()): after settle(A) the combo's currentIndex() equals findText(A) and that row's kind is RECENT, currentText() is A, and A appears exactly twice in the proxy; after settle(B) then settle(A) the index is still 1 and the text is still A.
    - No emissions: a spy on font_combo.currentTextChanged and currentIndexChanged sees ZERO calls across every settle, an MRU reorder, filter set and filter clear, and popup show/hide.
    - Panel, section on load (bare InspectorPanel, no MainWindow): a fresh panel has recent_fonts() empty and _font_proxy.rowCount() equal to the family count; load_box with an installed family F gives recent_fonts() == [F], rowCount() == family count + 3, the first three kinds header / recent / separator, and font_combo.currentIndex() on F's RECENT row.
    - Panel, MRU at load: loading F1 then F2 then F1 yields recent_fonts() == [F1, F2]; a multi-selection with one common family records it; a multi-selection with differing families (Mixed) records nothing.
    - Panel, commit records once and first: with commit callbacks wired, setCurrentText(F2) after loading F1 fires the font callback once with F2 and recent_fonts_changed exactly once with [F2, F1], and recent_fonts() already holds F2 first at the moment the font callback runs; re-committing the unchanged family fires nothing.
    - Panel, no-record edges: clear() on a fresh panel leaves recent_fonts() empty and the row count equal to the family count; loading a box whose family is not installed leaves recents empty while font_combo.currentText() still shows that family name and currentIndex() is -1.
  </behavior>
  <action>
    Write the behavior tests first (tests/test_gui_recent_fonts.py for the first four bullets, a new section at the END of tests/test_gui_inspector_styling.py headed "quick-261129-upk — Recent Fonts" for the four panel bullets), confirm they fail, then implement.

    Create manga_ai_studio/gui/recent_fonts.py exactly per Design D1-D4: module constants MAX_RECENT_FONTS = 8 and RECENT_FONTS_KEY = "recentFonts"; RowKind; KIND_ROLE; HEADER_TEXT; RecentFontsModel (data-side API remember / set_recent_families / recent_families / is_installed; row-side flush / kind / any_recent_matches; overrides rowCount, data, flags; signals recents_changed(list) and font_list_changed(); the source-change handling in D2); RecentFontsFilterProxy (filterAcceptsRow rule in D3); RecentFontComboBox (about_to_show_popup + showPopup override); RecentFontsDelegate (composition delegate + viewport event filter in D4). Colors come ONLY from manga_ai_studio.gui.theme (TEXT_MUTED, DIVIDER) — no new hex anywhere.

    In InspectorPanel (inspector_panel.py) implement D5. Replace the font build block at lines 616-633 with the new stack in this order: create RecentFontComboBox; capture self._font_source = font_combo.model(); create self._font_list_model = RecentFontsModel(self._font_source, parent=self); reparent self._font_source to the list model BEFORE font_combo.setModel (P-7); create self._font_proxy = RecentFontsFilterProxy(self) over the list model with the SAME setFilterKeyColumn(0) and case-insensitivity as today; setModel(self._font_proxy); capture the original delegate and install self._font_delegate = RecentFontsDelegate(original, self._font_list_model, parent=self.font_combo) via setItemDelegate; connect about_to_show_popup and font_list_changed to _settle_recent_fonts; connect the list model's recents_changed to the new class-scope recent_fonts_changed = Signal(list). Keep the attribute name _font_proxy. Add recent_fonts() and set_recent_fonts(families).

    Rewire the five call sites in D5: _load_style_section gains keyword-only remember_font: bool = True and calls _remember_recent_font before the settle; clear() passes remember_font=False; load_multi_selection handles the one-common-family and Mixed branches through remember + settle; _emit_style_font_if_changed records BEFORE on_style_font(family), leaving the findText gate and the Mixed guard byte-for-byte as they are; _on_font_filter_changed routes the whole update through _settle_recent_fonts with the escaped regexp built exactly as today.

    Update the font build comment (lines 602-615) and the _on_font_filter_changed docstring to describe the list model + filter proxy + composing delegate stack and the settle protocol; tag new comments "quick-261129-upk:" (house style).

    Do NOT: replace the delegate with a QStyledItemDelegate (P-4 — it would drop the font preview); give section rows a DisplayRole; call flush(), setFilterRegularExpression or setCurrentIndex outside _show_font_family / _settle_recent_fonts; add key-event handling (P-5); edit any existing test function.
  </action>
  <verify>
    <automated>"C:\Users\Stella\.pyenv\pyenv-win\versions\3.14.2\python.exe" -m pytest tests/test_gui_recent_fonts.py tests/test_gui_inspector_styling.py -q</automated>
  </verify>
  <done>All behavior-bullet tests pass (9 new items: 5 in tests/test_gui_recent_fonts.py, 4 in the new section of tests/test_gui_inspector_styling.py); the 42 pre-existing tests in tests/test_gui_inspector_styling.py still pass with no existing test function edited and the 2 needs_real_platform tests still skip; loading a box with an installed family shows the Recent section with that family first, the family in both sections, and font_combo.currentIndex() on its Recent row; a fresh panel shows no section rows; clear(), the Mixed display and an uninstalled family record nothing.</done>
</task>

<task type="auto" tdd="true">
  <name>Task 2: Edge pins — filter interplay, keyboard stepping, inert section rows, delegate forwarding, font-list changes</name>
  <precondition>Task 1 is complete and its two test files are green.</precondition>
  <files>tests/test_gui_recent_fonts.py, tests/test_gui_inspector_styling.py, manga_ai_studio/gui/recent_fonts.py, manga_ai_studio/gui/inspector_panel.py</files>
  <behavior>
    - Filter (panel): with a loaded family F and a filter that matches F, the proxy shows F exactly twice (RECENT first, FAMILY second) with header + divider present and font_combo.currentIndex() on the RECENT row; a filter matching nothing leaves zero rows, the displayed text unchanged and currentIndex() == -1; clearing the filter restores the row count and re-anchors on the RECENT row; font_combo.currentTextChanged fires ZERO times during all of it.
    - Header text (panel): setCurrentText("Recent") with commit callbacks wired records no font commit, and the Set-as-Default click emits nothing while that text is shown.
    - Seed (panel): set_recent_fonts(["MAS Not Installed", F, F, 7, None]) leaves recent_fonts() == [F], shows the section, and emits recent_fonts_changed ZERO times.
    - Loads never commit (panel): with callbacks wired, load_box / load_multi_selection / clear sequences leave the recorded font commits empty and fire ZERO font_combo.currentTextChanged.
    - Keyboard stepping (combo stack): with recents [A, B] and the popup closed, Down pressed four times on the line edit yields B, then two further families from the full list, then the next full-list family — A is never returned to — and recent_families() reflects the commits in MRU order; the next showPopup opens with the view's current row on the RECENT row of the current family.
    - Inert section rows (combo stack): with the popup open, QTest.mouseClick on the header row and on the separator row leaves the text, index and popup visibility unchanged and fires zero text emissions.
    - Delegate forwarding (unit): with a recording QAbstractItemDelegate as the composed base, paint / sizeHint / editorEvent / helpEvent are forwarded for RECENT and FAMILY rows and never for section rows; section sizeHints are the header's (text height + 8) and 9px; painting a HEADER and a SEPARATOR row onto a QImage leaves pixels equal to theme.TEXT_MUTED and theme.DIVIDER respectively.
    - Popup-open hook and unmatchable chrome (combo stack): about_to_show_popup fires exactly once per showPopup, BEFORE the popup is visible; with recents shown, font_combo.findText("Recent") is -1 and findText(F) is F's RECENT row.
    - Model battery (fake source): nine remembered families keep 8 with the oldest evicted and the newest first; re-remembering an existing family moves it to the front without growing and without a second recents_changed when nothing changed; remember("") and an uninstalled family return False, set no dirty flag and emit nothing; a source row added for a new family makes is_installed true and keeps every family row mapping to its own text; removing the source row of a recent family drops it from recents, emits recents_changed, and emits font_list_changed; the proxy shows a family in both sections or in neither for every tested filter, case-insensitively, with the chrome present iff some recent matches.
  </behavior>
  <action>
    Write these tests first (combo-stack and model-battery tests go in tests/test_gui_recent_fonts.py; the four panel tests join the Task-1 section of tests/test_gui_inspector_styling.py), run them, and fix whatever they expose. A failing pin is a real defect in the Task-1 slice — fix production code in manga_ai_studio/gui/recent_fonts.py or manga_ai_studio/gui/inspector_panel.py, never the expectation, and name the defect in the summary.

    Test-writing rules that keep these deterministic offscreen: pick installed families at runtime from QFontDatabase.families() (never hard-code a family beyond what existing tests already use); build the combo stack through a small helper in the test module that mirrors the Inspector build order in D5 (so the proxy, delegate and about_to_show_popup wiring are the production ones); drive key presses with QTest.keyClick on font_combo.lineEdit() with the popup closed, and clicks with QTest.mouseClick on font_combo.view().viewport() at view.visualRect(index).center(); for the keyboard-stepping test connect font_combo.currentTextChanged to model.remember, which is exactly what the panel's commit path does; for delegate forwarding pass a recording delegate as the base instead of Qt's real one; for the model battery use a QStandardItemModel as the font source; use qtbot.addWidget on every top-level widget. For the zero-emission assertions count slot calls directly (a blocked signal never reaches the slot, so any call is a leak).

    If the source-change handling (rowsInserted / rowsRemoved / modelReset / layoutChanged from the font source) is incomplete after Task 1, finish it per D2 — a stale family→row index would point a Recent row at the wrong font.
  </action>
  <verify>
    <automated>"C:\Users\Stella\.pyenv\pyenv-win\versions\3.14.2\python.exe" -m pytest tests/test_gui_recent_fonts.py tests/test_gui_inspector_styling.py -q</automated>
  </verify>
  <done>14 new items pass (10 in tests/test_gui_recent_fonts.py, 4 in tests/test_gui_inspector_styling.py) with no expectation weakened; after this task tests/test_gui_recent_fonts.py holds 15 passing items and tests/test_gui_inspector_styling.py holds the 42 pre-existing plus 8 new passing and the 2 platform skips; the filter keeps the current family in both sections with the selection on its Recent row, closed-popup arrow stepping never loops, and section rows are inert.</done>
</task>

<task type="auto" tdd="true">
  <name>Task 3: Persist recents across sessions (MainWindow and QSettings) + full-suite close</name>
  <precondition>Tasks 1 and 2 are complete; their two test files are green.</precondition>
  <files>manga_ai_studio/gui/main_window.py, tests/test_gui_inspector_styling.py</files>
  <behavior>
    - Startup seed: with MainWindow._settings patched at class level to an isolated INI that already holds recentFonts = [F_installed, "MAS Not Installed"], a freshly built window reports inspector_panel.recent_fonts() == [F_installed] and shows the section.
    - Single-entry round trip: an INI holding recentFonts with exactly one entry seeds that one family (never its characters).
    - Write on change: loading a box with another installed family G makes the INI's recentFonts read back as [G, F_installed]; a load that changes nothing writes the same list.
  </behavior>
  <action>
    Write the test first, at the end of the Task-1 section of tests/test_gui_inspector_styling.py. It must patch MainWindow._settings at CLASS level BEFORE building the window — monkeypatch.setattr(MainWindow, "_settings", lambda self: QSettings(str(ini), QSettings.Format.IniFormat)), the tests/test_gui_detection_settings.py:502 precedent — because the seed is read inside MainWindow.__init__; the instance-level _isolate_settings helper patches too late for this test. Build the window with the existing _window_with_page helper, choose F_installed and G at runtime from QFontDatabase.families(), read the INI back through a fresh QSettings after calling sync() on it, and never touch the real registry.

    Then implement D6 in manga_ai_studio/gui/main_window.py: import RECENT_FONTS_KEY from manga_ai_studio.gui.recent_fonts; add _recent_fonts() (reads the key with a [] default, unwraps a bare str to a one-element list, keeps non-empty str values) and _on_inspector_recent_fonts_changed(families) (writes the list of str) next to the recent-files pair at lines 3360-3383, each with a docstring naming the recentFiles precedent; immediately after the Inspector wiring block (after the default_font_requested connection, around line 5150) connect inspector_panel.recent_fonts_changed to the writer and then call inspector_panel.set_recent_fonts(self._recent_fonts()). The panel stays a pure emitter with no store reference. Add no Clear Recent Fonts command.

    Close out: run the two touched test files, then the full suite ONCE in the parallel form below (never -n auto). If anything fails outside the two touched files, run that file alone and compare against a baseline worktree before calling it environmental; never weaken a test. In the summary record the exact collected count (expected 1725 + 24 = 1749), the pass/fail split and the triage of any environmental failure.
  </action>
  <verify>
    <automated>"C:\Users\Stella\.pyenv\pyenv-win\versions\3.14.2\python.exe" -m pytest tests/test_gui_inspector_styling.py tests/test_gui_recent_fonts.py -q</automated>
    <automated>"C:\Users\Stella\.pyenv\pyenv-win\versions\3.14.2\python.exe" -m pytest -q -n 2 --dist loadfile</automated>
  </verify>
  <reversibility rating="reversible">One new QSettings string-list key written through the existing store accessor; deleting the key restores the previous state, and a bare InspectorPanel() is unaffected.</reversibility>
  <done>The persistence test passes (1 new item); the full suite collects 1749 with only known environmental families failing (triaged file-alone); recents survive a restart through the "recentFonts" key, uninstalled entries are dropped at startup, and a bare InspectorPanel() still persists nothing.</done>
</task>

</tasks>

## Test ledger (precise)

- **Task 1 — 9 new items.** `tests/test_gui_recent_fonts.py` (+5): model
  data-only remember + flush; section rows unselectable and unmatchable; combo
  settle anchors on the Recent entry with the family in both sections; MRU
  reorder keeps text and index; zero emissions across settles.
  `tests/test_gui_inspector_styling.py` (+4): section on load and absent on a
  fresh panel; MRU on load / multi-selection with Mixed recording nothing;
  commit records exactly once, before the callback; clear() and an uninstalled
  family record nothing.
- **Task 2 — 14 new items.** `tests/test_gui_recent_fonts.py` (+10): MRU and
  eviction cap; rejects empty / uninstalled; silent de-duplicating seed; source
  row added keeps mappings; source row removed drops the recent; proxy
  symmetric with the chrome rule; closed-popup stepping never loops; section
  rows inert to clicks; delegate forwarding + section paint; popup-open hook +
  `findText("Recent")` == -1.
  `tests/test_gui_inspector_styling.py` (+4): filter keeps both sections with
  zero emissions; header text never commits; silent seed; loads never commit.
- **Task 3 — 1 new item.** `tests/test_gui_inspector_styling.py`: startup
  seed + single-entry round trip + write on change.
- **Totals:** 24 new items; `tests/test_gui_recent_fonts.py` = 15,
  `tests/test_gui_inspector_styling.py` = 42 + 9 new passing + 2 skips
  (53 collected). Full suite expected **1749 collected = 1725 + 24**.

## Ordering constraints

1. Task 1 before Task 2 before Task 3 (one stack; Task 2 pins Task 1's slice;
   Task 3 wires MainWindow to Task 1's public API).
2. Inside Task 1 the ownership order is fixed (P-7): reparent the font source
   to the list model BEFORE `font_combo.setModel`, and capture the original
   delegate BEFORE `setItemDelegate`.
3. Every row/filter/anchor change goes through `_settle_recent_fonts`; nothing
   else may call `flush()`, `setFilterRegularExpression` or `setCurrentIndex`
   on the font combo.
4. In `_emit_style_font_if_changed` the record call stays BEFORE the commit
   callback (MainWindow's commit re-loads the panel synchronously).

## Verification

- Task 1 / Task 2: the two touched test files green with the pinned
  interpreter (iteration: the touched files only).
- Task 3: the full suite once, `-n 2 --dist loadfile`, collected = 1749, only
  known environmental families failing and each triaged file-alone.
- `git diff` shows no edit inside any pre-existing test function in
  `tests/test_gui_inspector_styling.py` (new tests are appended in the new
  section only).
- No new hex literal in `recent_fonts.py` or the Inspector changes: colors are
  imported from `manga_ai_studio.gui.theme`.
- End-of-phase human check (workflow.human_verify_mode = end-of-phase), on the
  real desktop with the onscreen platform: open the Typesetting Inspector,
  select a box, open the font dropdown — a muted semibold "Recent" header, the
  recent families each rendered in their own font, a 1px divider, then the full
  list; the current family appears twice with the highlight on the Recent row;
  select two more boxes with other fonts and reopen — the order is most recent
  first; type in "Filter fonts…" — Recent rows filter with the list and the
  section chrome disappears when nothing recent matches; click the header and
  the divider — nothing is selected and the popup stays open; restart the app —
  the section is still there.

<verification>
The goal is met when all three requirement IDs hold on the real stack: UPK-01
(the Recent section leads the dropdown, recent families first), UPK-02 (the
current family is in both sections) and UPK-03 (the selection is on the Recent
entry whenever the popup opens or a box loads), with the 42 pre-existing
inspector tests unedited and green, 24 new items green, and the full suite at
1749 collected with only triaged environmental failures.
</verification>

<success_criteria>
- A box with an installed font shows its family first under a "Recent" header, again in the full list, with the selection on the Recent row.
- No spurious font commit from any recents, filter or popup activity (zero-emission pins green).
- Closed-popup arrow keys step through the section without looping.
- Recents persist across restarts via QSettings "recentFonts", capped at 8, installed families only.
- Full suite 1749 collected; nothing weakened.
</success_criteria>

<assumption_delta_decision>
A family name no longer identifies one font-list row (it now appears as a
RECENT row and a FAMILY row) — a singular→plural transition on the row
identity. Noun now primary: a font-list row is identified by the pair
(section kind, family name). Decision: **promote** — the pair is the identity
the model exposes through `KIND_ROLE`, and every text-only lookup keeps
working by construction (section rows carry no text; the first text match is
by definition the Recent entry). No alongside path was added, so no debt is
carried; the invariant is pinned by the "family appears exactly twice, first
row is RECENT" and "findText(F) is the RECENT row" tests, which go red if a
future change gives a section row display text or reorders the sections.
</assumption_delta_decision>

<output>
Create `.planning/quick/261129-upk-add-a-recent-fonts-section-to-the-top-of/261129-upk-SUMMARY.md` when done.
</output>
