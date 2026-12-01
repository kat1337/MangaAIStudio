---
task: 261129-upk
title: "Recent Fonts section at the top of the Inspector font selector — recent families first, the current family in both sections, selection always on the Recent entry"
phase: quick-261129-upk
plan: "01"
subsystem: ui
tags: [pyside6, qfontcombobox, qabstractlistmodel, qsortfilterproxymodel, item-delegate, qsettings, inspector, recent-fonts]
status: complete
completed: 2026-12-01
interpreter: C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe
base_sha: 5cff344
suite_collected: 1749  # live full run --collect-only count = 1725 (planning-time baseline) + 24 — exact ledger match
suite_full_run: "1 failed, 1739 passed, 9 skipped in 124.38s (0:02:04) — -q -n 2 --dist loadfile at 5f0f66c; the 1 failure is the KNOWN denoise order-dependent flake, pre-existing, triaged below"
commits:
  - 4c57f50  # Task 1 (tracer) — Recent Fonts stack + Inspector settle protocol (+9 items)
  - 5f27b63  # Task 2 RED — failing pins (+14 items; 2 red: the setWeight defect)
  - 6e599f2  # Task 2 GREEN — header label weight is QFont.Weight.DemiBold
  - 08bcc8d  # Task 2 — silent font-source pins tightened (test-only)
  - b118b48  # Task 3 RED — failing persistence test (+1 item)
  - 5f0f66c  # Task 3 GREEN — QSettings 'recentFonts' persistence in MainWindow
files_changed:
  - manga_ai_studio/gui/recent_fonts.py        # NEW
  - manga_ai_studio/gui/inspector_panel.py
  - manga_ai_studio/gui/main_window.py         # +37 lines
  - tests/test_gui_recent_fonts.py             # NEW, 15 items
  - tests/test_gui_inspector_styling.py        # +9 items, appended only (0 deleted lines)
requires:
  - phase: plan 07-05 / quick-260910-vej
    provides: "the Inspector Style section's QFontComboBox + 'Filter fonts…' proxy (G-07-2) and the WR-01 findText free-text gate"
  - phase: plan 05-05 / 07-11
    provides: "MainWindow's _settings() store and the recentFiles / recentProjects reader-writer precedent"
provides:
  - "RecentFontsModel — a Recent section (MRU, installed-only, cap 8) above the full font list; recents DATA and ROWS change separately"
  - "RecentFontsFilterProxy — the contains filter, symmetric over both sections, with the header/divider chrome rule"
  - "RecentFontComboBox.about_to_show_popup + RecentFontsDelegate (composes Qt's font delegate, paints the header/divider from theme, viewport guard)"
  - "InspectorPanel settle protocol — the only place rows/filter/display/anchor change; recent_fonts() / set_recent_fonts() / recent_fonts_changed"
  - "QSettings 'recentFonts' persistence (MainWindow _recent_fonts reader + _on_inspector_recent_fonts_changed writer + silent startup seed)"
affects: [inspector-styling, main-window-startup, font-selection, qsettings-store]
actuals:
  tokens: 22056   # chars/4 over the added+removed lines of the 5 changed files (estimate: 120000)
  tasks: 3
  commits: 6
tech-stack:
  added: []
  patterns:
    - "DATA/ROWS split: a model's data changes at once, its rows only in one flush() the owner calls inside a blocked-signals window"
    - "self-verifying cache: a cached index is checked against the live source where it is used, because Qt may mutate a model with its signals blocked"
    - "compose-don't-replace delegate for QFontComboBox (replacing it drops the per-family font preview)"
key-files:
  created:
    - manga_ai_studio/gui/recent_fonts.py
    - tests/test_gui_recent_fonts.py
  modified:
    - manga_ai_studio/gui/inspector_panel.py
    - manga_ai_studio/gui/main_window.py
    - tests/test_gui_inspector_styling.py
key-decisions:
  - "Rows change only in RecentFontsModel.flush(); the Inspector's _settle_recent_fonts is the single caller and blocks the font combo's signals around it"
  - "The family->row index is verified against the live font list on every use and before every flush (Qt 6.10 rewrites a QFontComboBox's internal model with signals blocked — measured)"
  - "RecentFontsDelegate takes (base, parent) and reads the row kind from KIND_ROLE on the index the view hands it"
  - "A closed-popup arrow key keeps the cursor where the user steps; it re-anchors on the Recent row when the popup next opens or a box loads"
patterns-established:
  - "Settle protocol: block -> optional filter -> flush -> display + anchor -> unblock (try/finally)"
  - "Zero-emission pins count slot calls directly (a blocked signal never reaches the slot)"
  - "Runtime-chosen families: tests pick installed families from QFontDatabase.families(), never hard-coded"
requirements-completed: [UPK-01, UPK-02, UPK-03]
coverage:
  - id: D1
    description: "Recent section at the top of the dropdown — muted semibold 'Recent' header row, recent families in MRU order, 1px divider row, then the full list; no section rows without recents"
    requirement: UPK-01
    verification:
      - kind: unit
        ref: "tests/test_gui_recent_fonts.py#test_model_remember_is_data_only_until_flush"
        status: pass
      - kind: unit
        ref: "tests/test_gui_recent_fonts.py#test_delegate_forwards_and_paints_sections"
        status: pass
      - kind: integration
        ref: "tests/test_gui_inspector_styling.py#test_recent_section_on_load_and_absent_on_fresh_panel"
        status: pass
    human_judgment: false
  - id: D2
    description: "The current family is present in BOTH sections (its Recent row first, its full-list row after the divider), under filtering too"
    requirement: UPK-02
    verification:
      - kind: integration
        ref: "tests/test_gui_recent_fonts.py#test_combo_settle_anchors_on_the_recent_entry"
        status: pass
      - kind: unit
        ref: "tests/test_gui_recent_fonts.py#test_model_proxy_symmetric_with_chrome_rule"
        status: pass
      - kind: integration
        ref: "tests/test_gui_inspector_styling.py#test_recent_font_filter_keeps_both_sections_silently"
        status: pass
    human_judgment: false
  - id: D3
    description: "Selection always on the Recent entry — after every load, multi-selection load, filter change and popup open — with zero spurious font commits"
    requirement: UPK-03
    verification:
      - kind: integration
        ref: "tests/test_gui_recent_fonts.py#test_zero_emissions_across_settles"
        status: pass
      - kind: integration
        ref: "tests/test_gui_recent_fonts.py#test_mru_reorder_keeps_text_and_index"
        status: pass
      - kind: integration
        ref: "tests/test_gui_inspector_styling.py#test_recent_font_loads_never_commit"
        status: pass
      - kind: integration
        ref: "tests/test_gui_inspector_styling.py#test_recent_mru_on_load_and_multi_selection"
        status: pass
    human_judgment: false
  - id: D4
    description: "Edge pins — closed-popup stepping never loops, section rows are inert to clicks, header text never commits, silent font-list changes keep every row on its own family"
    verification:
      - kind: integration
        ref: "tests/test_gui_recent_fonts.py#test_closed_popup_stepping_never_loops"
        status: pass
      - kind: integration
        ref: "tests/test_gui_recent_fonts.py#test_section_rows_inert_to_clicks"
        status: pass
      - kind: integration
        ref: "tests/test_gui_inspector_styling.py#test_recent_header_text_never_commits"
        status: pass
      - kind: unit
        ref: "tests/test_gui_recent_fonts.py#test_model_source_row_added_keeps_mappings"
        status: pass
      - kind: unit
        ref: "tests/test_gui_recent_fonts.py#test_model_source_row_removed_drops_recent"
        status: pass
    human_judgment: false
  - id: D5
    description: "Recents persist across restarts through QSettings 'recentFonts' (installed families only, cap 8), seeded silently at startup"
    verification:
      - kind: integration
        ref: "tests/test_gui_inspector_styling.py#test_recent_fonts_persist_across_sessions"
        status: pass
    human_judgment: false
  - id: D6
    description: "The section's look in the real popup on the desktop — header weight/color, divider, each recent family rendered in its own font, the highlight on the Recent row"
    verification:
      - kind: unit
        ref: "tests/test_gui_recent_fonts.py#test_delegate_forwards_and_paints_sections"
        status: pass
    human_judgment: true
    rationale: "Pinned only on QImages under the offscreen platform; the plan's end-of-phase human check (onscreen platform, real dropdown) was not run by the executor and remains for the user"
duration: "~90 min active (60 min execution + 30 min triage), across a quota outage"
---

# Quick Task 261129-upk — Execution Summary

**A Recent Fonts section leads the Inspector's font dropdown — a muted "Recent"
header, the MRU families (installed only, cap 8), a divider, then the full
list — with the current family in both sections and the combo's index always
on its Recent row; recents persist through QSettings `recentFonts`.**

## What was implemented

**Task 1 — `4c57f50` (tracer): the stack + the settle protocol.**
- `manga_ai_studio/gui/recent_fonts.py` (new):
  - `RecentFontsModel(QAbstractListModel)` over any font-source model (the
    combo's internal model in production). Recents DATA changes at once
    (`remember`, `set_recent_families`, emitting `recents_changed`); ROWS
    change only in `flush()` (a model reset). Section rows carry
    `NoItemFlags` and no Display/EditRole text, so `findText` can never match
    them and Qt's own key navigation skips them.
  - `RecentFontsFilterProxy` — the existing contains filter for RECENT and
    FAMILY rows; the header + divider pass with an empty pattern and
    otherwise stay while a shown recent matches.
  - `RecentFontComboBox` — `about_to_show_popup`, emitted at the top of
    `showPopup()`.
  - `RecentFontsDelegate` — composes the combo's ORIGINAL Qt font delegate
    (so every family row keeps its own-font preview) and paints only the
    header (`theme.TEXT_MUTED`, 12px semibold) and the divider
    (`theme.DIVIDER`). A viewport event filter swallows mouse events over
    section rows. No hex literal; colors come from `theme` only.
- `inspector_panel.py` — the new model stack under `font_combo` in the P-7
  ownership order (attribute `_font_proxy` kept), the `_settle_recent_fonts`
  protocol (the ONLY place rows / filter / display / anchor change, inside
  one `blockSignals` window), `recent_fonts()` / `set_recent_fonts()` /
  `recent_fonts_changed`, and the five rewired call sites.

**Task 2 — `5f27b63` (RED), `6e599f2` (GREEN), `08bcc8d` (pins tightened).**
Fourteen edge pins. One real defect fixed: `QFont.setWeight(600)` raises
`TypeError` on PySide6 6.10.1 (it takes `QFont.Weight`) — see Deviations.

**Task 3 — `b118b48` (RED), `5f0f66c` (GREEN).**
`MainWindow._recent_fonts()` reader (bare-string unwrap, non-empty `str`
only) + `_on_inspector_recent_fonts_changed()` writer, and the silent startup
seed right after the Inspector wiring block. The panel stays a pure emitter.

## Per-task pytest results (pinned interpreter)

| Step | Result |
|------|--------|
| Task 1 precondition — `tests/test_gui_inspector_styling.py` at untouched HEAD 5cff344 | 42 passed, 2 skipped |
| Task 1 RED | 5 by `ModuleNotFoundError` (new module), 4 by `AttributeError` |
| Task 1 GREEN / tracer gate re-run on the commit | 51 passed, 2 skipped |
| Tracer integration check — 5 other Inspector-consuming files (`test_gui_boxes`, `test_gui_inspector_override`, `test_gui_sfx_editing`, `test_gui_side_panel`, `test_gui_stamps_panel`) | 334 passed, 4 skipped |
| Task 2 RED (after correcting my own test errors, see Deviations #7) | 2 failed, 63 passed, 2 skipped |
| Task 2 GREEN | 65 passed, 2 skipped |
| Mutation check (see below) | 12 / 12 mutants killed |
| Task 3 RED | 1 failed, 52 deselected |
| Task 3 GREEN, and re-confirmed at final HEAD 5f0f66c | 66 passed, 2 skipped |

Collected counts match the plan's ledger exactly:
`tests/test_gui_recent_fonts.py` = 15; `tests/test_gui_inspector_styling.py`
= 53 (42 pre-existing + 9 new + the 2 `needs_real_platform` skips).
`git diff 5cff344..HEAD -- tests/test_gui_inspector_styling.py` has **0
deleted lines** — the 42 pre-existing tests are unedited.

**Mutation check.** Twelve of the fourteen Task-2 pins passed on first contact
with the Task-1 code, so I checked they can fail: 12 single-guarantee mutants
(section rows given text; no viewport guard; section rows selectable; chrome
always accepted; settle not blocking signals; record-after-commit; blind
cached index; no drift check; `setCurrentText`-only anchor; `clear()` recording;
installed-only rule removed; asymmetric filter). All 12 are killed, each by the
pins meant to catch it (an unblocked settle turns six pins red). The first
pass exposed two holes in MY tests, fixed in `08bcc8d`: the silent-insert leg
asserted `is_installed()` before the Recent rows (that call repaired the
index, hiding a blind cache), and a silent *append* below every recent was not
pinned at all.

## Full-suite ledger reconciliation

One close run, `-q -n 2 --dist loadfile`, at HEAD `5f0f66c` (never `-n auto`):

- **Collected: 1749 = 1725 + 24 — exact.**
- **1 failed, 1739 passed, 9 skipped** in 124.38 s.
- The 9 skips are all `needs_real_platform` (offscreen platform): 2 in
  `test_gui_inspector_styling.py`, 4 in `test_gui_sfx_editing.py`, 1 each in
  `test_core/test_typeset_layout.py`, `test_core/test_typeset_effects.py`,
  `test_gui_export.py`.
- The failure: `tests/test_gui_image_dialogs.py::test_on_denoise_apply_passes_result_values_to_denoise_page`
  on gw0 — the spy recorded `[(20, 10, 7, 21), (13, 9, 5, 15)]` instead of
  `[(13, 9, 5, 15)]`.

**The plan's suite-ledger truth is met on count, weakened-tests and the 42
pre-existing tests, but not to the letter on "only the known environmental
families (clipboard/COM + viewport ghost) may fail": this run's one failure
belongs to a third, separately-recorded family.** It is triaged below and
logged in `.planning/WINDOWS.md` (entry 3, `unmet-truth`, open).

## Triage performed — the denoise failure is pre-existing, not this task

Five independent lines of evidence:

1. **File alone.** `tests/test_gui_image_dialogs.py` at HEAD: **13 passed**.
   At the baseline worktree: **13 passed**.
2. **Diff.** This task changed five files; `denoise_dialog.py`,
   `worker_thread.py`, `image_ops.py`, `batch_runner.py`, the test file and
   `conftest.py` are byte-identical to baseline, and `_on_denoise` /
   `_apply_geometry_op` are textually identical. The 37 added lines in
   `main_window.py` are one import, two settings methods, and the `__init__`
   wiring.
3. **Mechanism, reproduced on the baseline worktree at 5cff344** (a tree
   with no `recent_fonts` module at all). `DenoiseDialog.__init__` ends by
   arming its 300 ms preview timer; only the dialog's `finished` signal stops
   it. The tests' fake `exec` returns `Accepted`/`Rejected` directly, so
   `finished` never fires and the dialog — parented to the window — keeps an
   armed timer. pytest-qt 4.5.0 tears down with `close()` + `deleteLater()`,
   which bare `processEvents()` calls do not complete, so it survives into
   later tests. `test_on_denoise_cancel_restores_base_silently` sets the
   strength spin to 20 (re-arming the timer at `(20, 10, 7, 21)`); when that
   timer comes due during a later test's event processing, a pool thread runs
   `denoise_page(…, 20, 10, 7, 21)`. Measured on the baseline tree: the
   timer is armed after the faked exec (True), not armed after a real
   `accept()` (False), and a pool thread (`Dummy-*`) ran that stray call
   **before** the main thread's apply — the failing signature.
4. **Project history.** This exact test is a documented known flake:
   261005-jg0 ("1643 passed, 1 failed — … proven pre-existing by the baseline
   worktree") and 261102-ifg ("Known full-suite noise … order-dependent
   debounce leak between two tests in that file — passes in isolation;
   pre-existing at baseline c79cc32, flagged for follow-up").
5. **Baseline full suite, same form, worktree at 5cff344.** Clean run:
   **1725 collected, 1716 passed, 9 skipped, 0 failed** (142.10 s) — the
   flake did not fire this time, which is what a timing race does (it did not
   fire in 261102-ifg's run either, and did at c79cc32 in 261005-jg0's).
   A first baseline attempt was invalid: the fresh checkout lacked the
   gitignored `panelcleaner/comic_text_detector/models` package (3 modules
   could not import → `3 failed, 3 errors`, all that one
   `ModuleNotFoundError`; 1684 counted). Copying the 82 KB package in fixed
   it; run 2 above is the valid comparison.

It is a three-way race — which `processEvents()` the overdue timer fires in
× the new pool thread's first-slice delay under a busy second worker — which
is why it needs the loaded `-n 2` run. Unloaded, the re-arm → spy-window
interval measures 299–326 ms (median 314), right on the 300 ms boundary.

**Ruling out this task as the cause.** The tests in that file never select a
box, so the Inspector never loads there: no `recentFonts` write occurs, only
the one startup read. The settle protocol touches only the font combo's
model, filter, index and text, under `blockSignals`, and its sole outward
emission is `recent_fonts_changed` → a `QSettings.setValue`; the
zero-emission pins prove it (and mutant "settle does not block" shows those
pins have teeth). Not fixed here: out of scope (pre-existing, unrelated
file); the fix belongs in the test fakes (a real `accept()`/`reject()`, or
stopping the timer).

## Deviations from Plan

### Auto-fixed issues

**1. [Rule 1 - Bug] Header label weight raised `TypeError`**
- **Found during:** Task 2 (the delegate pin).
- **Issue:** `QFont.setWeight(600)` raises `TypeError` on PySide6 6.10.1 —
  it requires `QFont.Weight`. The header row's sizeHint/paint path was never
  laid out or painted in Task 1, so the tracer shipped it latent; I had also
  misread a truncated probe output as "int accepted".
- **Fix:** `HEADER_WEIGHT = QFont.Weight.DemiBold`.
- **Files modified:** `manga_ai_studio/gui/recent_fonts.py`
- **Verification:** 2 red pins in `5f27b63` went green in `6e599f2`.
- **Committed in:** `6e599f2`

**2. [Rule 2 - Missing Critical] Qt refreshes the font source with its signals blocked**
- **Found during:** Task 1 (designing the D2 source-change handler).
- **Issue:** D2 relies on `rowsInserted` / `rowsRemoved` / `modelReset` /
  `layoutChanged`. Measured on this stack: adding or removing a font at
  runtime rewrites the `QFontComboBox`'s internal model (227 → 228 → 227
  rows) with **zero** structural signals. D2's handler alone would leave a
  stale family→row index forwarding a Recent row to the wrong family.
- **Fix:** the cached index is verified against the live row on every use
  and the list's shape (count, first, last family) is checked before every
  `flush()`; `dataChanged` also triggers the handler.
- **Files modified:** `manga_ai_studio/gui/recent_fonts.py`
- **Verification:** `test_model_source_row_added_keeps_mappings` /
  `test_model_source_row_removed_drops_recent` (announced, silent and
  same-shape-swap legs); mutants "blind cached index" and "no drift check"
  are killed.
- **Committed in:** `4c57f50` (code), `5f27b63` + `08bcc8d` (pins)

**3. [Design clarification] The source-change handler defers its reset to `flush()`**
- D2 says the handler "resets the model". A reset with the combo's signals
  unblocked leaks `currentTextChanged` (P-3, a live font commit), so the
  handler rebuilds the index, drops vanished recents, marks the rows dirty
  and emits `font_list_changed`; the reset itself happens in the owner's
  blocked window. Rows still change only in `flush()`.

**4. [Design clarification] `RecentFontsDelegate(base, parent)`**
- The plan's snippet passes the list model as a second argument. The
  delegate reads the row kind from `KIND_ROLE` on whatever index the view
  hands it (proxy or source), so a model reference would be dead.

**5. [Test design] The combo-stack helper is a real `InspectorPanel`**
- The plan asks for a helper that mirrors the Inspector build order. The
  helper builds a bare panel and drives only its real entry points
  (`load_box`, the filter keystroke, the popup), so the settle protocol under
  test is the production one, not a copy.

**6. [Process] TDD commits and extra verification**
- Tasks 2 and 3 use separate RED / GREEN commits; `08bcc8d` is a test-only
  follow-up; the mutation check is beyond the plan.

**7. [Test-side errors I made and corrected before RED]** — none weakened an
  expectation; each was my arithmetic or inference:
  the eviction expectation dropped its surviving tail entry; the proxy pin
  counted the section rows' `None` texts as families; I asserted the index
  resets on typed text (contradicts the plan's own P-1 — only a settle
  re-anchors); the stepping test pressed Up from the third full-list row and
  expected it to cross the divider; `QColor` is unhashable on this build;
  and `_Stack.load()` bypassed `load_box`, leaving `_loaded_style_font`
  stale.

**Total deviations:** 2 auto-fixed (1 bug, 1 missing critical), 3 design
clarifications, 2 process notes, 1 block of test-side corrections.
**Impact on plan:** every must-have holds and the test ledger is exact at
24 items; the one unmet letter is the suite-close truth noted above, caused
by a pre-existing flake.

## Issues encountered

- The full-suite close showed one failure outside the plan's two named
  environmental families — triaged above as a known pre-existing flake.

## Out-of-scope findings (not fixed)

1. **The denoise debounce flake** (`tests/test_gui_image_dialogs.py`) —
   flagged for follow-up since October; now ledger entry 3.
2. **Un-isolated tests write to the real QSettings store.** Long-standing:
   every un-isolated `MainWindow` test writes `recentFiles` /
   `recentProjects` (the real store currently points them at pytest and temp
   folders). With this task such tests can also write `recentFonts` when a
   box is selected. An autouse QSettings-isolation fixture would close the
   whole family.
3. **Disclosure:** my triage driver built real windows, so its `_load_folder`
   wrote its own temp folder into the real `recentFiles`, as the suite's
   un-isolated tests do. I could not restore the prior list (suite runs had
   already overwritten it); the app's reader drops invalid paths. The temp
   folders are removed.

## Not verified

- The plan's **end-of-phase human check** on the real desktop (onscreen
  platform): the header/divider look, each recent family in its own font,
  the highlight on the Recent row, click-the-header inertness, persistence
  across a real restart. Pinned offscreen only; the 2
  `needs_real_platform` inspector tests still skip.

## Known stubs

None.

## Threat flags

None — the only new persisted state is the `recentFonts` string list the
plan's threat model already covers (T-upk-01), read with `str`-only
coercion and dropped unless installed.

## Commits

| Hash | Type | Task |
|------|------|------|
| `4c57f50` | feat | 1 — stack + settle protocol |
| `5f27b63` | test | 2 — RED pins |
| `6e599f2` | feat | 2 — GREEN |
| `08bcc8d` | test | 2 — pins tightened |
| `b118b48` | test | 3 — RED |
| `5f0f66c` | feat | 3 — GREEN |

No docs artifact was committed by the executor. `.planning/WINDOWS.md` was
modified (one appended entry) and is left for the orchestrator's docs commit.

## Self-Check: PASSED

- Files exist: `manga_ai_studio/gui/recent_fonts.py`,
  `manga_ai_studio/gui/inspector_panel.py`, `manga_ai_studio/gui/main_window.py`,
  `tests/test_gui_recent_fonts.py`, `tests/test_gui_inspector_styling.py`.
- Commits exist: `4c57f50`, `5f27b63`, `6e599f2`, `08bcc8d`, `b118b48`, `5f0f66c`.
- `git diff 5cff344..HEAD -- tests/test_gui_inspector_styling.py`: 0 deleted lines.
- Collected: `tests/test_gui_recent_fonts.py` 15, `tests/test_gui_inspector_styling.py` 53.
- Suite logs: HEAD `1 failed, 1739 passed, 9 skipped in 124.38s`; baseline
  run 2 `1716 passed, 9 skipped in 142.10s`; baseline run 1 (invalid)
  `3 failed, 1669 passed, 9 skipped, 3 errors in 156.73s`.
- Ledger: exactly one `261129-upk` row in `.planning/WINDOWS.md` (id 3).
- No hex literal in `recent_fonts.py`. Frontmatter: `gsd-tools verify-summary`
  passed; all 16 test references in `coverage` resolve to collected tests.

---
*Quick task: 261129-upk*
*Completed: 2026-12-01*
