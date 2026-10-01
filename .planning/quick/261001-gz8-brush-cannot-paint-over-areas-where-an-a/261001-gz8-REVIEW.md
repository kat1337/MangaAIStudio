## REVIEW
4 FINDINGS — 0 BLOCKER / 1 WARNING / 3 INFO — the fix is correct at all three mirrors, honestly tested, and dtype-safe; every finding is doc-hygiene or a boundary note, none block landing.

Scope reviewed: `git diff b6316f6..e11a2f8` (7 files, +415/−59) plus surrounding
context read at HEAD. Independent verification performed (see bottom).

---

## Findings

### WARNING-1 — Four stale semantic claims the diff missed (docs contradict the new formula in the very files edited)

The diff rewrote formula text at 10+ sites but missed four that now state the
OLD semantics:

1. `manga_ai_studio/gui/main_window.py:6822-6823` — `inpaint()` docstring still
   says the one-shot worker does "patched LaMa (high-std Auto + always +
   **manual minus erase**)". Under the fix manual is explicitly NOT minus
   erase. The same method's worker docstring at `:6954-6956` was updated —
   this one, 130 lines above, contradicts it.
2. `manga_ai_studio/core/batch_runner.py:516-518` — `batch_clean()` docstring:
   "The clean stage is **UNCHANGED** — it reads ``mask_to_numpy_binary(page.mask)``".
   False for any page with boxes: this diff changed the clean stage to read
   packed planes via `unpack_binary` (`:313`, `:318`) and compose
   `manual | (auto & ~erase)` (`:324`). The "UNCHANGED" claim describes
   exactly the code this task changed.
3. `manga_ai_studio/core/batch_runner.py:264-266` — detect-stage comment:
   "manual/erase stay None (**batch pages have no hand strokes**)". This is
   the same stale claim the plan-check BLOCKER called wrong at the old
   `:307-308` and the diff itself rewrites at `:303-310` ("ImageFile.mask_manual/
   mask_erase carry PACKED 1-bit plane blobs … written by the D-11 page-switch
   seam"). A re-batch of an interactively-edited page carries planes; the two
   comments in the same function now disagree.
4. `tests/test_gui_mask_planes.py:267` — `test_erase_ledger_survives_redilate`
   docstring: "recomposition is always **(manual | auto) & ~erase**". The
   test's assertion (`:295`, `grown & ~ledger`) only remains valid because its
   manual fixture is empty; the stated formula is no longer the code under
   test.

None change behavior; all four sit on semantic-critical surfaces where a future
reader would be actively misled. Fix: one-line text edits each.

### INFO-1 — RECT/LASSO erase dual-write is production-unreachable (pre-existing, disclosed)

`canvas.py:1364-1372 _effective_eraser()` returns True only for the ERASER tool
or BRUSH+Shift. When `current_tool` is RECTANGLE or LASSO it always returns
False, so the new dual-write branches at `canvas.py:2227-2234` (RECT) and
`:2243-2250` (LASSO) cannot execute outside tests — with RECTANGLE/LASSO
active, `eraser` at `:2220` is always False. Consequences:

- The `_effective_eraser` docstring claim `canvas.py:1368-1369` ("Rectangle/
  Lasso paint/erase based on this flag too (a Shift+Rect drag is an
  erase-rect)") remains aspirational — Shift is only read while BRUSH is
  active.
- The rect/lasso cases of the parametrized pin
  (`tests/test_gui_mask_planes.py:509`, forcing `_effective_eraser` via
  monkeypatch at `:533`/`:542`) pin the branch code, not a production path.

Correctly disclosed in SUMMARY executor notes; the branches were equally
unreachable before this diff (same dispatch, same `_effective_eraser`), and the
edited code is correct if rect/lasso erase is ever wired up. No action required
for this task; the misleading `_effective_eraser` docstring is the residue
worth fixing when that decision is revisited.

### INFO-2 — Batch packed-plane fix applies only to pages WITH boxes (pre-existing boundary)

The `unpack_binary` reads live inside `if page.boxes is not None and
len(page.boxes) > 0:` (`batch_runner.py:302`). A page carrying packed
manual/erase planes but zero boxes falls to the legacy flat-mask branch
(`:326-330`), which reads the persisted composite `page.mask` and ignores the
planes. Not a regression — the pre-diff code read manual/erase in the same
boxed-only branch — and hand strokes still reach LaMa for such pages via the
composite written at page switch (`main_window.py:2808`). But "batch inpaint
actually receives carried manual/erase planes" is true only under the boxes
gate; a manual-strokes-only page re-batched with no boxes recomposes from a
stale composite, not the live planes. Boundary note for the release notes / a
future task.

### INFO-3 — Graceful fallback swallows the T-08-02 tamper check (deliberate, maximally broad)

`batch_runner.py:311-315` / `:316-320` wrap `unpack_binary(...)` in
`except Exception → zeros`. That is the required graceful-legacy-blob behavior
(a wrong-length blob raises `ValueError` in `mask_planes.py:76-80` and degrades
to zeros — verified no crash path), but the bare `Exception` also silently
zeroes a genuinely corrupted/tampered blob, converting the module's documented
loud T-08-02 validation into silent data loss on this read path, and hides
e.g. a TypeError from a non- ndarray legacy slot. Same swallow-everything
posture as the code it replaced, and locked by the plan ("convert that to the
same zeros-fallback"). A debug-level log in the except would cost nothing.

---

## Dimension checks

### (1) Three composition mirrors — identical formula and dtype semantics ✓

| Site | Formula | Operand provenance |
|---|---|---|
| `gui/canvas.py:787` | `manual_bin \| (auto_bin & ~erase_bin)` | manual/erase via `mask_to_numpy_binary` (alpha>0→255 threshold) or the per-plane cache; auto normalized at `set_auto_binary`/`set_planes` (`np.where(>0,255,0)`) |
| `gui/main_window.py:7092` | `manual_bin \| (auto_bin & ~erase_bin)` then `.astype(np.uint8)` | manual/erase via `mask_to_numpy_binary(...).copy()` extracted pre-dispatch; auto via `compose_auto_binary` → `_pil1_to_uint8` (0/255) |
| `core/batch_runner.py:324` | `(manual_bin \| (auto_bin & ~erase_bin)).astype(np.uint8)` | manual/erase via `unpack_binary` (bits×255 — 0/255 by construction); auto via `compose_auto_binary` |

Formulas are token-identical; every operand is uint8 strictly 0/255 at all
three sites, so the composites are byte-identical for identical plane content.
The worker fill gate at `main_window.py:6741-6754` (`manual_has` from
`_mask_manual`) is consistent with destructive erase under the new semantics.
No other composition site exists in the tree (grepped — remaining hits are the
updated docstrings plus the two stale-doc sites in WARNING-1).

### (2) Dual-write erase — entry points, cache invalidation, no re-show path ✓

- **Entry points**: all three erase paths dual-write. `_dual_write_stroke`
  (`canvas.py:1941-1946`: ledger mark SourceOver + destructive
  `paint_mask_stroke(..., True)` on `_mask_manual`, guarded on non-null)
  covers brush-move (`_advance_paint:2196-2197`) AND the click-dot
  (`_begin_paint:1992-1993` — a single eraser click dual-writes).
  RECT: `canvas.py:2225-2234`; LASSO: `:2241-2250` — same shape.
  No other site mutates the erase ledger (`_mask_erase` writes are only
  set_image/set_planes re-seeds, clear fills, and the null path — all already
  invalidate both keys or replace outright).
- **Cache invalidation**: erase → `_invalidate_plane_bin_cache()` (None → both
  keys, `canvas.py:717-735` — manual changed too); paint → `"manual"` only
  (erase plane untouched by paint, so the F5/S2 one-plane-conversion
  optimization survives correctly). Verified at all three sites
  (`:1948-1953`, `:2232-2234`, `:2248-2250`).
- **No re-show path**: the erase stroke destructively clears manual pixels, so
  no recompose can resurrect them (recompose reads current plane content
  only). Mid-drag display (Clear on `self._mask`) and the commit recompose
  agree by construction; repaint-over-erased now survives commit because
  manual is unconditional. Undo restores both mutated planes atomically —
  `MaskPlanesSnapshot` (`mask_planes.py:85-113`) packs manual+erase in one
  entry, `set_planes` restores and recomposes. `clear_mask`/`consume_mask_display`
  invalidate both keys (pre-existing). `.mas` persistence: the D-11 seam
  (`main_window.py:2823-2825`) packs the post-clear planes, so the
  destructive erase persists; old-save re-show is the documented, locked,
  release-noted semantic change.
- Minor latent asymmetry (no action): in `_dual_write_stroke` the manual clear
  and both-key invalidation sit inside the `plane is not None` (erase-plane)
  guard, so a null `_mask_erase` with a live `_mask_manual` would skip them —
  unreachable via production setters (both planes are always seeded/nulled
  together at `set_image:556-562`, `set_planes:858-859`,
  `_set_image_from_numpy:1283-1291`).

### (3) batch_runner `unpack_binary` fix ✓

Import correct: top-level `from manga_ai_studio.core.mask_planes import
pack_binary, unpack_binary` (`batch_runner.py:73`); `mask_planes` is
Qt-free at runtime by design (module docstring), safe for the headless batch
path (the Qt-dependent `mask_to_numpy_binary` import-with-stub at `:186-192`
is untouched and still serves the legacy QImage `page.mask` read at `:330`).
Graceful fallback genuinely graceful: `unpack_binary` raises `ValueError` on a
wrong-length blob (`mask_planes.py:75-80`) and the `except Exception → zeros`
degrades without crashing; `getattr(page, "mask_manual", None)` retains the
missing-attribute guard; zeros-initialized `manual_bin`/`erase_bin` locals
mean a None plane stays zeros. The old bug is real and correctly described —
`mask_to_numpy_binary` on a packed 1-D ndarray hits
`.convertToFormat` → AttributeError → silent zeros. See INFO-3 for the
swallow-breadth caveat.

### (4) Test honesty ✓

- **New pins genuinely pin**: the three repaint pins
  (`tests/test_gui_mask_planes.py:444/:468/:488`) each assert the erase leg
  worked FIRST (`composite[20,30] == 0` fixture-sanity — cannot false-pass on
  a broken erase fixture), then assert the repainted pixel survives the
  `_end_paint` recompose and non-erased auto stays. Pre-fix these fail on the
  formula alone. The dual-write pin (`:509`, parametrized brush/rect/lasso)
  seeds manual content and asserts all four legs: manual cleared in-region,
  manual intact OUTSIDE the region, ledger marked, composite empty —
  pre-fix leg (a) fails on every tool. The batch pin
  (`tests/test_core/test_batch_runner.py:1080`) uses PACKED `pack_binary`
  fixtures (the production read path), asserts the erased-over manual pixel
  reaches LaMa, ledger-marked auto stays out, AND full-array equality against
  an independently composed expected — pre-fix it fails twice over (packed
  read + old formula). No trivially-true assertions found.
- **Honest updates in-place**: the `:238` rename
  (`test_composite_is_manual_union_auto_gated_erase`) matches its new expected
  formula plus an added `[5,5]==255` hole-is-gone pin; round-trip expected at
  `:594-596`; the `:378` test's assertion body kept (its manual fixture is
  empty — clear-on-empty is empty) with docstring/message honestly explaining
  why, the real flipped coverage carried by the new parametrized pin; module
  docstring updated. `test_inpaint_flow.py` FLIPPED `:190-192` (`==0` →
  `==255`, rationale in-line) and STRENGTHENED the fake (`mask_copies`
  capture, `:218-228` full-array equality against the worker's mask) — a
  strict strengthening, previously shapes only.
- **Nothing weakened**: no test deleted/skipped/loosened; suite collects 1635
  = 1628 + 7 items (5 new functions; the parametrized pin collects 3) — the
  SUMMARY restates the arithmetic honestly against the plan's function-count
  1633. Verified independently (below).

### (5) numpy dtype/operator pitfalls ✓

`~erase_bin` on uint8 0/255 is the exact 0↔255 complement with no dtype
promotion (empirically re-verified this session: `~e.dtype == uint8`,
`~[[0,255]] == [[255,0]]`); `|`/`&` are closed on 0/255 uint8. All operand
sources threshold to strict 0/255 before the operators
(`mask_to_numpy_binary` alpha>0→255; `unpack_binary` bits×255;
`set_auto_binary`/`set_planes` `np.where` normalization), so the classic
non-binary hazard (`255 & ~160 == 95`) cannot reach any of the three sites.
The trailing `.astype(np.uint8)` calls are redundant no-op copies, harmless.
Canvas cache correctness holds: erase drops both keys before the commit
recompose re-derives both planes; paint drops only manual's, and the erase
binary is genuinely unchanged by a paint stroke.

### (6) Docstring/comment claims vs code — 10+ sites verified current, 4 stale (WARNING-1)

Verified accurate at HEAD: `canvas.py:634, :742-749, :989, :717-731,
:1926-1931, :1938-1942, :2226-2227, :2242-2243, :2256-2257`;
`mask_planes.py:10-13, :93-97`; `main_window.py:6954-6956, :7084-7086`;
`batch_runner.py:303-310, :321-323`; test module docstrings
(`test_gui_mask_planes.py:8`, `test_inpaint_flow.py:6`). Stale: the four sites
in WARNING-1.

## Security

No new exposure. No network/IPC/threads; all arrays are the user's own page
content behind existing loaders. The T-08-02 packed-blob length validation in
`unpack_binary` is retained and now actually exercised on the batch read path
(previously bypassed into silent zeros); the only posture note is INFO-3
(corrupt blob → silent zeros instead of a surfaced error — same as before,
single-user desktop context). No secrets, no injection surfaces, no format
changes.

## Verification performed (this review, pinned interpreter)

- `pytest --collect-only -q` → **1635 collected** (matches the ledger claim).
- `pytest tests/test_gui_mask_planes.py -q` → **41 passed** (33 pre-existing
  + 8 new items; matches SUMMARY's RED math 33+8=41).
- `pytest tests/test_core/test_batch_runner.py::test_batch_clean_reads_packed_planes_and_composes_manual_unconditionally
  tests/test_gui/test_inpaint_flow.py::test_worker_path_split_fill_vs_inpaint -q`
  → **2 passed** (the two mirror pins green at HEAD).
- numpy `~`/`&`/`|` uint8 semantics empirically confirmed (scratch
  interpreter, outside the repo).
- Working tree untouched except this file.

## Verdict

Land it. The behavioral change is correct, mirrored, and regression-pinned;
WARNING-1 is worth a follow-up doc-only commit (four one-line edits), INFO-1's
misleading `_effective_eraser` docstring should ride along whenever rect/lasso
erase reachability is decided.
