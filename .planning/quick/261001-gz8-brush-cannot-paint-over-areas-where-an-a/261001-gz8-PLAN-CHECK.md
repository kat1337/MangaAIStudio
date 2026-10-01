# PLAN CHECK — 261001-gz8 (mode quick-full)

Checked against the live tree (2026-10-01): all three planning docs plus every
key_link anchor read in `canvas.py`, `main_window.py`, `batch_runner.py`,
`mask_planes.py`, `mask_editor.py`, `image_file.py`, and the five named test
files; old-formula grep across `*.py` to catch edit-set omissions.

## ISSUES FOUND

```yaml
issues:
  - id: 1
    dimension: task-implementability (Task 3 batch pin) + key-link accuracy (batch_runner.py:306-318)
    severity: BLOCKER
    required_property: "Task 3 action 3's new batch pin must be RED before the :319 change and GREEN after, using the plan's own fixture instruction ('packed planes per the existing pack_binary fixtures')."
    evidence: >
      ImageFile.mask_manual/mask_erase are PACKED 1-D arrays in production:
      main_window.py:2822-2825 writes pack_binary(...) output into the slots;
      image_file.py:114-121 types them np.ndarray | None and has_mask_planes
      (:183-187) says "carries packed data"; the only existing packed fixtures
      set pack_binary output (tests/test_gui_batch.py:1262-1263). But
      batch_runner.py:306-318 reads the slots via
      mask_to_numpy_binary(page.mask_manual) — a QImage-only converter
      (mask_editor.py:181-206; first statement mask.convertToFormat(...) raises
      AttributeError on an ndarray). The try/except at :305-311 / :312-318
      swallows the error and silently falls back to zeros. With the plan's
      packed fixtures the manual/erase planes never reach :319, so the new pin
      stays RED after the formula change — the plan's "RED against :319
      pre-change within this task, GREEN after" (Task 3 action 3) is false at
      plan time, and the authorized edit set ("batch_runner.py (modify — :319
      only)") forbids the read fix that would make it green. If the executor
      instead reaches for QImage fixtures to force GREEN, the pin green-washes
      a dead path: real .mas batch pages carry packed planes and would still
      drop manual strokes entirely before the formula is even applied.
    fix_hint: >-
      Amend Task 3 to also fix the reads at batch_runner.py:306-318 — manual_bin
      = unpack_binary(page.mask_manual, h, w) / erase_bin =
      unpack_binary(page.mask_erase, h, w) (the blob-length guard is already
      inside unpack_binary, mask_planes.py:63-80) — and update the Task 3
      file-scope line from "modify — :319 only" to "modify — :306-319". Keep
      the packed fixtures so the pin covers the production path. Alternative:
      explicitly specify QImage fixtures and file the packed-read latent bug as
      a follow-up; do not leave the instruction ambiguous.
  - id: 2
    dimension: requirement coverage vs CONTEXT (dual-write at ALL entry points) / must_haves truth 2 verifiability
    severity: WARNING
    required_property: "The locked dual-write decision (CONTEXT specifics: _dual_write_stroke, _end_paint RECT and LASSO branches) is test-verified at every entry point it names."
    evidence: >
      must_haves truth 2 requires dual-write at ALL THREE entry points, but the
      test ledger pins only the brush path: test_erase_stroke_dual_writes_clear_
      and_ledger erases via _drive_brush_stroke (Task 1 action 2), and the three
      repaint pins' erase legs also use _drive_brush_stroke (Task 1 action 1).
      No test drives RECTANGLE or LASSO erase (Shift+rect/lasso) over manual
      content. A forgotten RECT/LASSO dual-write edit (Task 2 actions 3-4)
      leaves the suite green while reintroducing a user-visible regression:
      rect/lasso erase over a hand stroke stops erasing once the ledger no
      longer gates manual.
    fix_hint: >-
      Parametrize test_erase_stroke_dual_writes_clear_and_ledger over the three
      tools (brush stroke; rect press/release with eraser effective; lasso
      press/move/release), or add rect-erase and lasso-erase legs asserting
      manual is destructively cleared — a parametrized function keeps the
      ledger at +1 new test function, so the 1633 arithmetic still holds.
  - id: 3
    dimension: edit-set completeness (comment-only formula-text sites)
    severity: INFO
    required_property: All old-formula doc text inside the touched modules is honestly updated.
    evidence: >-
      Repo-wide grep for the old formula finds two sites absent from the plan's
      comment-only lists (Task 2 action 5, Task 3 action 1): main_window.py:6955
      (_run_inpaint_task docstring: "numpy composition (manual|auto & ~erase
      mirroring canvas.recompose_mask)") and tests/test_gui/test_inpaint_flow.py:6
      (module docstring: "inpaint_binary = (manual|high-std Auto|always) & ~erase").
      Doc/comment-only, zero behavior.
    fix_hint: >-
      Add both to Task 3's comment-only edits alongside the :7083 mirror comment
      update.
```

## Verified dimensions (all PASS)

- **Context compliance (locked decisions)**: composite `manual | (auto & ~erase)` → Task 2.1 at canvas.py:780 (live line confirmed: `(manual_bin | auto_bin) & ~erase_bin`); destructive dual-write at all three erase entry points → Task 2.2-4 (live anchors confirmed: `_dual_write_stroke` :1921-1928 with plane mark :1925 / invalidation :1928, RECT :2195-2203, LASSO :2204-2213, click-dot delegation :1969); per-stroke undo unchanged → no snapshot edits, `MaskPlanesSnapshot` (mask_planes.py:84-118) already packs all three planes; NO .mas migration → release-note only in Risks; Brush+Rect+Lasso regression coverage → Task 1's three repaint pins; both-key invalidation → Task 2.2-4. Every decision has a verify command that exercises it — except the rect/lasso erase leg (issue 2).
- **Key-link spot-checks**: every anchor read matches the live tree — canvas.py :717-735, :737-782 (cache :771-774, formula :780), :634, :740, :982, :1911-1917, :1960-1962, :1966, :2170-2171, :2178-2180, :2218, :2220; main_window.py :6748-6754, :7083-7089, :7091; batch_runner.py :303-319; mask_editor.py :101-173 (Clear/SourceOver dispatch :110-115); mask_planes.py :6-11, :91-93; test anchors test_gui_mask_planes.py :8, :53-108, :237-249 (stale expected :248), :367-389 (:383-385), :393-419 (:416-419), :738-757; test_gui_canvas.py :442-457, cache tests :1283/:1305; test_inpaint_flow.py :122-210 (local model :168, docstring :126, assertion :182, shapes-only fake :209); test_batch_inpaint_parity.py :63; STATE.md:34 ("suite 1628 collected = 1614 + 14"); AGENTS.md:10-14 interpreter pin. **No stale anchors found.** The one accuracy defect is the semantic one in issue 1 (the plan's own batch_runner read-path assumption), not line drift.
- **Ordering / test-first RED (Task 1)**: the promised RED set of exactly 6 is arithmetically sound against current code — 4 new pins (three repaint pins fail because the :2220 commit recompose subtracts the erase ledger from fresh manual; the dual-write pin fails because erase never touches manual today) + the 2 updated-formula tests (:237 fixture has erase ⊂ manual, auto disjoint, so the new expected `manual | (auto & ~erase)` differs from today's output exactly at the manual hole; same shape at :393). The :367 test genuinely stays green after its honest update (fixture manual is empty, and clearing empty is empty; :389's `auto & ~ledger` equality holds since manual=0). Task 1 RED pins are valid proof for Task 2; Task 3 depends on Task 2 semantics — order correct.
- **Suite arithmetic**: 1633 = 1628 + 5 verified — baseline 1628 confirmed at STATE.md:34; growth is exactly the 4 new Task 1 functions + 1 new Task 3 function; the :237 rename and the inpaint-flow fake extension are count-neutral in-place edits.
- **Stays-green claims re-verified by fixture reading**: `test_erase_ledger_survives_redilate` (manual empty ⇒ identical under either formula), `test_canvas_eraser_tool_clears` (destructive clear ⇒ composite empty), `test_undo_erase_stroke_returns_erased_pixels` :738 (manual empty; undo restores `0 | (auto & ~0) == auto_bin`), cache test :1283 (paint strokes still invalidate only "manual"), parity test :63 (manual/erase zero).
- **Scope sanity**: files touched = canvas.py, mask_planes.py (docstring-only), main_window.py, batch_runner.py, and the three test files — all inside the declared fix surface; no drive-bys; commits code-only, no `.planning/` files. Only tension is issue 1, where the fix the plan actually needs slightly exceeds its own declared ":319 only" scope.
- **must_haves post-hoc verifiability**: truths 1, 3-8 verifiable by code read + the named pins (truth 3's both-key invalidation is caught by the dual-write pin — a stale manual cache key would resurrect cleared pixels in the composite). Truth 2 is verifiable by code read but only partially test-pinned (issue 2). Truth 5's batch leg is blocked by issue 1 until amended.

## Verdict

Plan is structurally excellent — anchors exact, RED set correct, arithmetic honest, scope tight. Fix issue 1 before executor dispatch (one-line read fix + scope-line update in Task 3); issue 2 strongly recommended (parametrize, arithmetic-neutral); issue 3 is a two-line courtesy.

## CHECK COMPLETE
