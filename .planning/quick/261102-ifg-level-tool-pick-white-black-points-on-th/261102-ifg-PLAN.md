---
task: 261102-ifg
title: "Level tool — pick white/black points on the page (in-dialog thumbnail picker + percentile Auto) to de-grey-cast B&W manga through the Curves dialog's RGB master curve"
mode: quick
validated: false
interpreter: C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe
suite_baseline: 1644  # derived from STATE.md's latest row (261005-jg0: 1644 = 1635 + 9) and verified LIVE this session: `pytest --collect-only -q` = 1644 collected in 2.01s
must_haves:
  truths:
    - "Pick surface: a static whole-page thumbnail built ONCE from CurvesDialog._page_image at open (denoise _Minimap pattern); the stored scale is the single source for pick markers and the inverse click map; a click maps widget pos -> FULL-RES page coords (clamped) and the patch statistic is read from _page_image, NEVER from the downscaled thumbnail pixels."
    - "Patch statistic: MEDIAN of luminance (0.299/0.587/0.114 — the same weights _histograms['RGB'] uses) over a fixed 5x5 odd square (radius 2, IMAGE pixels, edge-clipped at page bounds) — a documented deliberate deviation from the canonical GIMP/darktable MEAN for JPEG-halo robustness; pinned by a test on a fixture where median != mean."
    - "A pick injects/updates the INTERIOR master point (b,0) or (w,255) into _channel_points['RGB'] (CurveWidget._add_point last-wins semantics; RGB forced current first; endpoints stay (0,0)/(255,255) — the dialog's black/white rows are endpoint OUTPUTS, not input levels, and are left alone), then ONE _refresh() — preview fires through the existing single driver. No debounce, no async, no worker."
    - "Invert guard: a white pick whose value <= the current picked black x is REFUSED, and vice versa (darktable refuse-to-invert precedent) — no injection, no _refresh; _refresh's endpoint cross-clamp does NOT cover interior points, so the guard is load-bearing."
    - "Auto: pure headless image_ops.auto_levels_points(hist, clip=0.005) -> (b, w) — CDF walk on the already-computed _histograms['RGB'] float64 array (never recomputed, never mutated; white >= black+1 enforced; total==0 -> (0,255)); the Auto button injects (b,0),(w,255) through the same pick path."
    - "Pick correctness is pinned against curve_lut's OWN contract (0 for v<=b, 255 for v>=w, np.interp+round between, endpoints intact); NEVER against levels_lut equality — the research's 32,640-pair battery measured +/-1 divergence at half-boundaries on 4.1% of (b,w) pairs (e.g. b=0,w=100,v=50: curve 127, levels 128); any cross-check bounds max|delta| <= 1."
    - "main_window._on_curves: ZERO changes (result_values already carries the interior master points; curves_page/preview/Cancel/Apply paths untouched) — proven by the existing 06-05 lifecycle tests passing green UNMODIFIED."
    - "Theme: zero new QSS rules (the existing QPushButton / QToolButton blocks incl. :checked accent already style Pick White/Pick Black/Auto); the only non-QSS color is pick markers painted with the existing accent #00d4ff; if a QSS rule is nonetheless added, the 260927-gde theme-contract test pattern applies."
    - "Suite ledger honesty: +23 collected items (14 core + 9 GUI) -> expected 1667 = 1644 + 23; known order-dependent flake test_on_denoise_apply_passes_result_values_to_denoise_page (passes in isolation; proven pre-existing at baseline c79cc32) plus the clipboard/COM environmental family may fail in the full run — triage by re-running the failing file ALONE before classifying a regression (baseline-worktree control per STATE.md); never weaken or skip a test to make the ledger add up."
  artifacts:
    - ".planning/quick/261102-ifg-level-tool-pick-white-black-points-on-th/261102-ifg-PLAN.md (this file; committed by the orchestrator, never the executor)"
    - "manga_ai_studio/core/image_ops.py (auto_levels_points + patch_level pure helpers; no other core changes)"
    - "manga_ai_studio/gui/curves_dialog.py (_PickSurface widget + Pick White/Pick Black/Auto controls + pick/auto handlers)"
    - "tests/test_core/test_image_ops.py (7 new test functions — 6 single + the parametrized battery; 6 + 8 parametrized cases -> 14 items)"
    - "tests/test_gui_curves_dialog.py (9 new GUI tests)"
  key_links:
    - "manga_ai_studio/core/image_ops.py:497-516 (levels_lut — the read-only reference for the bounded +/-1 cross-check), :544-571 (curve_lut — sort/last-wins/np.interp/np.round; the pick path's actual math), :574-599 (curves_page — untouched)"
    - "manga_ai_studio/gui/curves_dialog.py:440-457 (_histograms D-08: luminance weights 0.299/0.587/0.114 at :445-452 — patch_level must use the SAME weights), :460-462 (_channel_points dict), :528-533 (widget holds the current channel's list BY REFERENCE)"
    - "manga_ai_studio/gui/curves_dialog.py:261-283 (CurveWidget._add_point — last-wins at existing x, no signal; the injection primitive), :635-643 (_on_black_changed/_on_white_changed drive endpoint OUTPUT y — the semantic trap this feature must NOT fall into), :721-792 (_refresh single guarded pass; endpoint cross-clamp covers endpoint y ONLY), :806-821 (_preview single driver), :823-829 (_on_apply result_values)"
    - "manga_ai_studio/gui/curves_dialog.py:62-103 (_DIALOG_QSS — QPushButton :85-93 and QToolButton :94-102 blocks incl. :checked accent; zero additions needed)"
    - "manga_ai_studio/gui/denoise_dialog.py:171-277 (_Minimap — the pattern to mirror: set_page builds the thumbnail ONCE :194-213 with stored scale, _rect_for pure math :215-228, _page_pos clamped inverse map :250-261, press/move/release report page coords :263-277, holds no dialog state)"
    - "manga_ai_studio/gui/main_window.py:2070-2128 (_on_curves — UNCHANGED consumer; result_values -> curves_page; the zero-changes done-criterion is proven by the existing lifecycle tests)"
    - "tests/test_gui_curves_dialog.py:90-93 (_make_dialog(qtbot, img, callback) helper — all new GUI tests use it), :396-410 (Apply/accept monkeypatch + result_values detach pattern), :647-654 (exec monkeypatch pattern — no test enters a native modal loop)"
    - "tests/test_core/test_image_ops.py:465-521 (existing curve_lut/curves_page test block — the new core tests append after it; @pytest.mark.unit, pure numpy, no Qt)"
    - ".planning/quick/261102-ifg-level-tool-pick-white-black-points-on-th/261102-ifg-RESEARCH.md (canonical semantics + integration map + the CORRECTED curve_lut-vs-levels_lut finding — §3)"
---

# Quick Task 261102-ifg: Level tool — white/black point picker + Auto in the Curves dialog

## Objective

Give the Curves dialog the scanlation "leveling" interaction (Photoshop/GIMP Levels
eyedroppers): the user clicks a white point and a black point on a whole-page
thumbnail, and the tool injects the input-levels map `[(0,0),(b,0),(w,255),(255,255)]`
into the RGB master curve — de-grey-casting B&W manga through the exact preview /
Apply / Cancel machinery that already exists. One **Auto** button derives `(b, w)`
from the dialog's precomputed luminance histogram (0.5% percentile clip per end,
Adobe's default) and injects through the same path.

Design is LOCKED by `261102-ifg-RESEARCH.md` (canonical GIMP/darktable semantics,
integration map, corrected LUT finding) and `.planning/research/LEVELING-WHITE-BLACK-PICKER.md`
(fork A+C: in-dialog thumbnail picker + percentile Auto, RGB master only). Plan
within it; do not reopen settled decisions. Out of scope (recorded, not spec'd):
per-channel auto, gray dropper, Alt-drag clipping preview, modeless loupe.

## Context (verified anchors — all read at HEAD 1f7881b this session)

- **The dialog (`gui/curves_dialog.py`, 829 lines):** modal collector; `_histograms`
  computed ONCE at open (:440-457, luminance = 0.299R+0.587G+0.114B float64, 256
  bins); `_channel_points` per-channel lists (:460-462) with `curve_widget._points`
  holding the CURRENT channel's list by reference (:531); every control change
  funnels into ONE `_updating`-guarded `_refresh` (:721-792) that cross-clamps the
  ENDPOINTS' y (black max = white−1 — an OUTPUT clamp, NOT an input-levels clamp)
  and fires the single `_preview` driver (:806-821, the only `preview_callback`
  call site). `_on_apply` stores `result_values = (master, channels)` (:823-829).
  `CurveWidget._add_point` (:261-283): existing x updates y (last-wins), in-order
  insert otherwise, emits NO signal — the perfect injection primitive (the single
  `_refresh()` after injection stays the only driver).
- **The semantic trap (RESEARCH §3):** the dialog's black/white quick-access rows
  drive the curve endpoints' **y** (output at input 0/255) via
  `_on_black_changed`/`_on_white_changed` (:635-643). A Levels pick `b`/`w` is an
  INPUT value: it must become interior points `(b,0)`/`(w,255)`, never a row edit.
  `_refresh`'s endpoint clamp never touches interior points — hence the explicit
  refuse-to-invert guard in the pick handler.
- **The minimap precedent (`gui/denoise_dialog.py:171-277`):** `_Minimap(QLabel)`
  — `set_page` builds the static thumbnail ONCE (fit scale, cap 1.0, `.copy()`
  detach), stores `_scale` as the single source for rect + inverse map,
  `_page_pos` (:250-261) maps widget pos → clamped page coords, mouse
  press/move/release report `on_locate(px, py)`, holds no dialog state, never
  renders. The Curves pick surface mirrors this discipline with pick markers
  instead of a region rect.
- **Core math (`core/image_ops.py`):** `curve_lut` (:544-571) sorts, dedupes
  last-wins, `np.interp` + `np.round`; `levels_lut` (:497-516) is the read-only
  cross-check reference. **CORRECTED finding (RESEARCH §3):** `curve_lut`
  `[(0,0),(b,0),(w,255),(255,255)]` is NOT byte-identical to `levels_lut(b,w,1.0)`
  — 4.1% of the 32,640 (b,w) pairs differ by exactly ±1 at half-boundary inputs.
  Tests pin `curve_lut`'s own contract; cross-checks bound |Δ| ≤ 1, never equality.
- **`main_window._on_curves` (:2070-2128):** already consumes `result_values`
  (master list incl. interior points) through `curves_page`; preview/Cancel/Apply
  restore paths are channel-agnostic. ZERO changes needed — held as an explicit
  done-criterion (Task 2).
- **Test files:** `tests/test_gui_curves_dialog.py` (865 lines) — `_make_dialog`
  helper :90-93, Apply/accept monkeypatch :396-410, exec monkeypatch :647-654
  (no native modal loops, ever). `tests/test_core/test_image_ops.py` — pure
  numpy `@pytest.mark.unit` tests; the curve block sits at :465-521.
- **Baseline (live-verified):** `pytest --collect-only -q` with the pinned
  interpreter = **1644 collected** (STATE.md latest row 261005-jg0 = 1644; git HEAD
  1f7881b). Known full-suite noise: `test_on_denoise_apply_passes_result_values_to_denoise_page`
  (order-dependent debounce leak between two tests in that file — passes in
  isolation; pre-existing at baseline c79cc32, flagged for follow-up) + the
  clipboard/COM environmental family (membership churns with machine state).
  Triage law: re-run the failing FILE alone before calling anything a regression;
  baseline-worktree control per STATE.md. Pinned interpreter for ALL pytest
  (AGENTS.md) — bare `python` is forbidden (resolves to an unrelated venv).
  Broken UNTRACKED symlink `pancleaner` at repo root — never touch it.

## Design decisions (locked per RESEARCH + research fork A+C)

**Task shape — 2 tasks, strictly ordered:** Task 1 lands the pure, Qt-free math
(`auto_levels_points` + `patch_level`) with its headless tests — it is
unit-testable without Qt and the GUI layer must import it, not restate it (house
rule: core math in `core/image_ops.py`, GUI owns interaction only). Task 2 lands
the dialog surface (pick widget + buttons + handlers) and GUI tests against the
Task-1 helpers. No third task: the feature is deliberately dialog-local
(`main_window._on_curves` untouched), so there is no wiring task.

**Task 1 helpers (numpy only, module `core/image_ops.py`):**

- `auto_levels_points(hist, clip: float = 0.005) -> tuple[int, int]`:
  `hist` = any numeric 256-bin array (the dialog passes the float64 D-08 array).
  `total = float(np.sum(hist))`; **total == 0 → return (0, 255)** (the identity —
  a null histogram must level nothing, and must not divide by zero). Otherwise
  `cdf = np.cumsum(hist.astype(np.float64))`; `black = int(np.searchsorted(cdf,
  clip * total))` (first bin with cdf ≥ clip·total — the "nearest-bin-above"
  form); `white = int(np.searchsorted(cdf, (1.0 - clip) * total))`; guard
  `black = min(black, 254)`, `white = min(max(white, black + 1), 255)` (white ≥
  black+1 always; a single-spike-at-255 histogram degenerates to (254,255), a
  single mid spike to (v, v+1) — legal maps, pinned as the degenerate contract).
  Pure function: never mutates `hist`. Docstring documents the 0.5% choice
  (Adobe default; GIMP's 0.6% noted) and the CDF form.
- `patch_level(page_rgb, x, y, radius: int = 2) -> int`: validates `(H,W,3)`
  uint8 (the `levels_page` ValueError message) and `0 <= x < W`, `0 <= y < H`
  (ValueError otherwise — the GUI's inverse map already clamps, so an OOB call
  is a programming error that must fail loudly). Patch = the odd square of side
  `2*radius+1` in IMAGE pixels, edge-clipped:
  `page[max(0,y-r):min(H,y+r+1), max(0,x-r):min(W,x+r+1)]` (a corner click yields
  a valid 3×3 — pinned). Luminance with the SAME 0.299/0.587/0.114 float64
  weights as the histogram (pick values live in the curve's x-space), statistic
  = **MEDIAN** (`np.median`), return `int(round(median))` clamped to [0,255].
  Docstring documents the deliberate median-over-canonical-mean deviation
  (JPEG-halo/dust robustness; GIMP/darktable use mean) — the deviation is the
  feature, not an accident. `x` = column, `y` = row (the `_rotate_point`
  convention; the test battery includes a transpose trap).

**Task 2 dialog surface (`gui/curves_dialog.py`):**

- `_PickSurface(QLabel)` — module-private, the `_Minimap` discipline mirrored:
  `__init__(on_pick, parent)` holds NO dialog state, NO timer; `set_page(page)`
  builds the static thumbnail ONCE (`scale = min(_PICK_THUMB_MAX_W/pw,
  _PICK_THUMB_MAX_H/ph, 1.0)` with `_PICK_THUMB_MAX_W = 180`,
  `_PICK_THUMB_MAX_H = 240`; QImage `.copy()` detach; `setFixedSize`), stored
  `_scale` is the single source for markers + inverse map; `_page_pos(event)`
  = the `_Minimap` clamped inverse map (:250-261 verbatim shape); left-click →
  `on_pick(px, py)` with page coords (press only — a pick is one click, no
  drag-picking); `set_marks(black_xy, white_xy)` stores page-coord tuples
  (test-visible) + repaint; `paintEvent` draws the pixmap + at most two
  markers mapped by scale — black pick = 6px FILLED `#00d4ff` square, white
  pick = 6px OUTLINED `#00d4ff` square (the accent is the only color; zero new
  hex, zero QSS rules); `PointingHandCursor`; page-less (no `set_page`) →
  paints nothing, click no-ops (bare-ctor lawful, the `_Minimap` rule).
- Dialog ctor additions: state `self._pick_mode: str | None = None`,
  `self._picked_black_x: int | None = None`, `self._picked_white_x: int | None = None`;
  build `self.pick_surface = _PickSurface(self._on_pick, self)` and `set_page`
  when `page_image is not None`. One new row inserted between the black/white
  form (:525) and the curve widget (:528-533): `[pick_surface][vbox: "Pick White"
  QToolButton, "Pick Black" QToolButton, "Auto" QPushButton]`. The two pick
  buttons are checkable in an exclusive `QButtonGroup` (the channel-switcher
  pattern :494-504), NEITHER checked at birth; `group.buttonClicked` sets
  `_pick_mode` from the button ("white"/"black" via a text→mode map or
  `setProperty`). `self.auto_btn = QPushButton("Auto")`, disabled at birth when
  `self._histograms["RGB"] is None`; `clicked → self._on_auto`. All three ride
  the existing QSS blocks — **zero new QSS rules**.
- `CurvesDialog._on_pick(px, py)`: no-op when `_page_image is None` or
  `_pick_mode is None`. `v = image_ops.patch_level(self._page_image, px, py)`
  (radius 2 default). Guard (darktable refuse-to-invert): mode "white" and
  `_picked_black_x is not None and v <= _picked_black_x` → RETURN (no injection,
  no refresh); mode "black" and `_picked_white_x is not None and v >=
  _picked_white_x` → RETURN. Then: if `_current_channel != "RGB"`, switch first
  (mirror the `_on_channel_clicked` body :702-718: set `_current_channel`,
  re-point `curve_widget._points`/`_histogram`, `channel_buttons["RGB"].setChecked(True)`)
  — picks force the RGB master list regardless of the viewed channel (locked
  "RGB master only"). Inject via `self.curve_widget._add_point(v, 0)` for black /
  `(v, 255)` for white — the widget now holds the RGB list; last-wins updates a
  previous pick at the same value; no signal fires. Record
  `_picked_black_x`/`_picked_white_x` + the marker page-pos; `set_marks`; ONE
  `self._refresh()` (preview fires once through the existing driver; the
  black/white/gamma rows resync themselves). Endpoint-x collisions are benign
  and documented: `v == 0` rewrites endpoint (0,0), `v == 255` rewrites (255,255)
  — the endpoint VALUES are unchanged, so "endpoints kept" holds trivially.
- `CurvesDialog._on_auto()`: no-op when `_histograms["RGB"] is None`.
  `b, w = image_ops.auto_levels_points(self._histograms["RGB"], clip=0.005)`
  (the precomputed array — never recomputed, D-08; never mutated); then the
  exact `_on_pick` injection sequence with BOTH points (`_add_point(b, 0)`,
  `_add_point(w, 255)` after the RGB switch), record both picked-x + marks,
  ONE `_refresh()`. The white ≥ black+1 guard holds by construction
  (`auto_levels_points` enforces it) — no refusal path.
- **`main_window.py` is NOT in any task's files list.** The zero-changes
  criterion is proven by the existing 06-05 lifecycle tests
  (apply-one-entry, cancel-restores-exactly, no-baseline-poison, fresh-page)
  passing green UNMODIFIED — the interior points ride `result_values` opaquely.

<threat_model>
ASVS Level 1, block threshold high. Code-internal desktop GUI change: two pure
numpy helpers in an existing core module + new controls on one existing modal
dialog. No external service, no network, no untrusted input — the pick derives
entirely from the caller's own already-mediated page image and a histogram
already computed at dialog open. No new persistence, no IPC, no worker bodies,
no threads (a pick is a synchronous 5×5 median — microseconds on the GUI
thread). `patch_level` validates its inputs and raises ValueError on OOB/shape
abuse; `auto_levels_points` guards the zero-total divide. Threat model N/A
beyond existing boundaries.
</threat_model>

## Test ledger (precise)

- **Task 1 — 7 new test functions in `tests/test_core/test_image_ops.py`,
  collecting 14 items** (6 single + the LUT battery parametrized over 8 (b,w)
  pairs; parametrized cases each collect one item): 4 auto tests + 2 patch
  tests + the 8-case battery.
- **Task 2 — 9 new test functions in `tests/test_gui_curves_dialog.py`,
  collecting 9 items.**
- **Total: +23 items. Expected full suite: 1667 collected = 1644 + 23.**
- **Honest reworks: 0 test changes.** Module-docstring updates only (the
  `curves_dialog.py` class/module docstring gains two sentences on the picker +
  Auto; the test-file header gains its Task-4 line) — documentation, not test
  edits. The 30 pre-existing Curves dialog tests and the 06-05 lifecycle tests
  stay green UNCHANGED (that is the `_on_curves` zero-changes proof).
- Full-suite honesty: the final number must equal live-baseline + 23. Known
  acceptable full-run failures (never weakened, never skipped): the denoise
  order-dependent flake (passes in isolation) + the clipboard/COM environmental
  family — triage = re-run the failing file alone, then the STATE.md
  baseline-worktree control if the fingerprint is new.

## Ordering constraints

- **Task 1 → Task 2 strictly**: Task 2 imports `patch_level`/`auto_levels_points`
  from Task 1. Test-first within each task: write the tests, run them RED
  (ImportError/AttributeError/failed assert), implement, run GREEN.
- One code-only commit per task on main, tests riding in the same commit:
  Task 1 `feat(quick-261102-ifg): core level-pick math — patch_level median sampler + auto_levels_points percentile helper`,
  Task 2 `feat(quick-261102-ifg): Curves dialog white/black point picker (thumbnail pick surface) + Auto levels`.
  Pure-test follow-ups, if any, use `test(quick-261102-ifg): ...`. Worktrees OFF
  for these commits; NO `.planning/` files in any executor commit (the
  orchestrator commits planning docs).

---

## Task 1 — Core level-pick math: `auto_levels_points` + `patch_level` (+ pick-path LUT battery)

**Files**
- `manga_ai_studio/core/image_ops.py` (modify — two new pure functions after the
  curves block :544-599; nothing else in the module changes)
- `tests/test_core/test_image_ops.py` (modify — 6 new test functions after the
  curve block :465-521; `@pytest.mark.unit`, numpy-only, no Qt)

**Action**
1. Implement `auto_levels_points(hist, clip=0.005)` and `patch_level(page_rgb,
   x, y, radius=2)` exactly per Design decisions (searchsorted CDF form; total==0
   → (0,255); black=min(b,254), white=min(max(w,b+1),255); median luminance with
   the 0.299/0.587/0.114 float64 weights over the edge-clipped odd square;
   ValueError contracts). Docstrings document the 0.5% clip choice and the
   deliberate median-over-mean deviation.
2. Tests (RED first, all pure numpy):
   - `test_auto_levels_points_dust_and_bulk_percentiles` — hist with
     `hist[0]=4, hist[40]=496, hist[200]=496, hist[255]=4` (total 1000):
     thresholds 5.0/995.0 → cdf jumps 4→500 at bin 40 and →996 at bin 200 →
     **(40, 200)** (the 0.4% dust at each end is skipped). Also assert `hist`
     is byte-identical after the call (never mutated).
   - `test_auto_levels_points_clip_fraction_honored` — uniform ramp
     `hist[i]=1` (total 256): clip 0.005 → cdf(i)=i+1 → **(1, 254)**;
     clip 0.10 → thresholds 25.6/230.4 → **(25, 230)**. The clip parameter
     demonstrably moves both points inward.
   - `test_auto_levels_points_degenerate_histograms` — all-zeros → **(0, 255)**
     (identity, no ZeroDivisionError); single spike `hist[128]=10` → **(128,
     129)**; spike at 255 `hist[255]=1` → **(254, 255)**.
   - `test_auto_levels_points_always_white_at_least_black_plus_1` — property
     over adversarial hists (both spikes at one end, all mass below clip·total,
     all mass above (1−clip)·total, alternating dust): `0 <= b <= 254`,
     `1 <= w <= 255`, `w >= b + 1` on every return.
   - `test_patch_level_median_statistic_pinned_where_mean_differs` — fixture:
     a page region whose 5×5 window holds 12 pixels at 200 and 13 at 240 →
     median **240** while mean = (12·200+13·240)/25 = **220.8** → the function
     returns 240 (the deviation is the contract; state both numbers in the
     docstring/assert message). Transpose trap on the same test: horizontal
     stripe rows 40..60 at value 100 on a 240 field, sample at (x=10, y=50) →
     **100** (a row/col swap reads rows 8..12 → 240 and fails).
   - `test_patch_level_edge_clipped_patches_and_validation` — corner sample at
     (0,0) on a quadrant page reads the 3×3 corner patch median (no IndexError,
     valid value); (W−1,H−1) symmetric; `patch_level` raises ValueError on
     x=−1/x=W/y=H and on a (H,W,4)/float page (the shape contract).
   - `test_pick_path_curve_lut_battery` — `@pytest.mark.parametrize("b,w",
     [(0,255),(0,100),(50,255),(32,224),(10,11),(127,128),(200,250),(1,254)])`
     (8 items; includes b=0, w=255, adjacent w=b+1 pairs, and the research's
     measured-divergence pair (0,100)): `lut = image_ops.curve_lut([(0,0),(b,0),
     (w,255),(255,255)])` — own-contract pins: `lut[:b+1] == 0`, `lut[w:] ==
     255`, `lut[0] == 0 and lut[255] == 255`, monotone non-decreasing, and
     `np.array_equal(lut, np.clip(np.round(np.interp(np.arange(256), [0,b,w,255],
     [0,0,255,255])),0,255))` (the documented math). Cross-check vs
     `image_ops.levels_lut(b, w, 1.0)`: `int(np.max(np.abs(lut.astype(int) -
     ref.astype(int)))) <= 1` — **bounded, NEVER equality** (the 4.1% ±1
     half-boundary divergence; a comment cites the b=0,w=100,v=50 → 127/128
     example from the research).

**Verify** (pinned interpreter, RED → GREEN)
```
"C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe" -m pytest tests/test_core/test_image_ops.py -q
```
**Done:** 14 new items GREEN (7 functions), every pre-existing test in the file
unchanged-green, no Qt import added to `image_ops.py`, commit
`feat(quick-261102-ifg): core level-pick math — patch_level median sampler + auto_levels_points percentile helper`.

---

## Task 2 — Curves dialog: thumbnail pick surface + Pick White/Pick Black + Auto

**Files**
- `manga_ai_studio/gui/curves_dialog.py` (modify — `_PickSurface` class after
  `CurveWidget`, ctor state + controls row, `_on_pick`/`_on_auto` handlers; no
  changes to `_refresh`/`_preview`/`_on_apply` bodies, no QSS additions)
- `tests/test_gui_curves_dialog.py` (modify — 9 new tests; reuse `_make_dialog`
  :90-93 and the accept-monkeypatch pattern :396-410; NO exec()/native modal
  loops anywhere)

**Action**
1. Add `_PICK_THUMB_MAX_W = 180` / `_PICK_THUMB_MAX_H = 240` beside the widget
   constants (:52-57) and the `_PickSurface(QLabel)` class after `CurveWidget`
   (:373) per Design decisions (set_page once + stored scale, clamped
   `_page_pos` inverse map, press-only `on_pick(px, py)` page-coord report,
   `set_marks` + accent-only markers, no dialog state, page-less no-op).
2. Dialog ctor: new pick state (`_pick_mode`, `_picked_black_x`,
   `_picked_white_x`, all None); build `self.pick_surface` (+`set_page` when a
   page is held); insert the pick row between the black/white form (:525) and
   the curve widget (:528-533) — thumbnail left, vbox of "Pick White" /
   "Pick Black" (checkable QToolButtons, exclusive QButtonGroup, none checked
   at birth) + "Auto" QPushButton (disabled when `_histograms["RGB"] is None`).
   Wire `buttonClicked → _pick_mode` and `auto_btn.clicked → _on_auto`.
3. Implement `_on_pick(px, py)` and `_on_auto()` exactly per Design decisions:
   `patch_level` value → refuse-to-invert guard → force RGB current (mirror
   `_on_channel_clicked`) → `curve_widget._add_point(v, 0|255)` (black/white;
   Auto does both `(b,0)` and `(w,255)`) → record picked-x + marks → ONE
   `_refresh()`. No debounce, no worker, no QImage conversion (a pure numpy
   read off `_page_image`).
4. Tests (9, RED first; fixture pages are gray r=g=b so luminance == value):
   - `test_pick_surface_static_thumbnail_and_inverse_map` — dialog over a
     1200×1600 page: `pick_surface` fixed-size thumbnail = 180×240 (scale
     0.15, no upscale path), `_page_pos`-style inverse math exact at a
     fabricated event pos (the `_Minimap` test style), clamped at widget
     edges; the pixmap object is identity-stable across two `_refresh()`
     calls (thumbnail built ONCE — static content).
   - `test_pick_black_then_white_injects_interior_master_points_and_fires_preview_once_per_pick`
     — 200×200 page, left half value 30, right half 220; arm Pick Black
     (QTest.mouseClick on the button), click the thumbnail at the mapped pos
     for page (50,100) → master == `[(0,0),(30,0),(255,255)]`, preview count
     +1; arm Pick White, click at (150,100) → master == `[(0,0),(30,0),
     (220,255),(255,255)]`, endpoints intact, preview +1 again (exactly one
     fire per pick); black/white ROW spins still read 0/255 (the trap: rows
     are outputs and untouched by picks).
   - `test_pick_reads_full_res_patch_not_thumbnail_pixels` — 1000×1000 page
     at value 200 with a 20×20 block of exactly 100 centered (500,500);
     `pick_surface._scale < 1` (precondition); a white pick at the block
     center yields the picked value **100** = the full-res 5×5 median (the
     SmoothTransformation thumbnail would interpolate ~mixed values — the
     fidelity rule pinned).
   - `test_inverting_pick_refused` — pick black at 100, then a white pick
     whose patch value ≤ 100 (click the same dark region): refused — master
     list unchanged, `_picked_white_x` stays None, preview count unchanged.
     Symmetric: white first at 220, black pick at ≥ 220 refused.
   - `test_repick_updates_same_interior_point_last_wins` — two black picks
     (30-region then a 60-region) → ONE interior black point at (60,0), no
     duplicate x, two preview fires total.
   - `test_auto_button_injects_percentile_points_from_precomputed_histogram` —
     30×30 gray page: 4 px @10, 300 @100, 292 @150, 300 @200, 4 @250 (total
     900; thresholds 4.5/895.5) → Auto click injects `(100,0),(200,255)` with
     endpoints intact and ONE preview fire; ALSO equals
     `image_ops.auto_levels_points(dlg._histograms["RGB"], 0.005)` computed
     in-test (same helper, same input), and the histogram array object is
     identity-unchanged after Auto (D-08: read, never recomputed/mutated).
   - `test_pick_and_auto_inert_without_page_image` — bare `_make_dialog(qtbot)`:
     the three buttons exist, `auto_btn` is disabled, `_on_pick(0, 0)` and a
     real thumbnail click are no-ops (no crash) — the bare-ctor law.
   - `test_pick_forces_rgb_master_channel` — switch to the R channel
     (QTest.click), then a black pick: `_current_channel == "RGB"`, the
     injected point is in `_channel_points["RGB"]`, and
     `_channel_points["R"] == [(0,0),(255,255)]` (per-channel lists
     untouched — master only).
   - `test_apply_after_picks_carries_interior_points_in_result_values` — two
     picks, then the :396-410 accept-monkeypatch + apply click: `result_values[0]`
     holds the interior points, `channels["R"]` untouched, and the payload is a
     detached copy (`is not _channel_points["RGB"]`); a second dialog: pick,
     then Cancel (the :414-420 shape) → `result_values` still the untouched
     default.
5. Update the module/class docstrings honestly (two sentences each: the pick
   surface + Auto ride the existing `_refresh` driver; median-over-mean
   deviation noted). Zero QSS edits expected — if one proves unavoidable,
   mirror the `QLabel#zoom_banner` precedent and check the theme-contract
   substring pins still pass.

**Verify** (pinned interpreter, RED → GREEN, then the full suite)
```
"C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe" -m pytest tests/test_gui_curves_dialog.py -q
"C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe" -m pytest -q
```
**Done:** 9 new tests GREEN and ALL 30 pre-existing dialog tests + the 06-05
lifecycle tests green UNMODIFIED (the `main_window._on_curves` zero-changes
proof — `git diff --stat` shows no `main_window.py` in the task's commits);
full suite collects **1667 = 1644 + 23** with at most the known noise (denoise
order-dependent flake — re-run `tests/test_gui_denoise_dialog.py` alone to
confirm it passes in isolation — + clipboard/COM family; nothing weakened);
no `.planning/` files committed; commit
`feat(quick-261102-ifg): Curves dialog white/black point picker (thumbnail pick surface) + Auto levels`.

## Risks

- **Pick-vs-rows confusion (the semantic trap):** a reviewer/user may expect the
  pick to move the black/white ROWS. The rows are endpoint outputs (:635-643);
  the plan pins the rows still reading 0/255 after picks (Task 2 test 2) and
  keeps `_refresh` resyncing them — do not "fix" the rows to mirror picks.
- **Levels byte-equivalence regression bait:** someone will re-assert
  `curve_lut == levels_lut` and hit the 4.1% ±1 divergence. The battery pins
  curve_lut's own contract with a bounded ≤1 cross-check and a comment citing
  the mechanism (exact .5 halves vs np.interp slope accumulation) — never
  loosen to equality, never tighten to 0.
- **Invert guard gaps:** `_refresh`'s endpoint clamp does NOT cover interior
  points; the ONLY protection is the `_on_pick` guard. If a future refactor
  adds another injection path, it must route through the same guard — the
  refusal test (Task 2 test 4) is the regression net.
- **Thumbnail fidelity:** any temptation to read patch stats from the
  downscaled QPixmap buffer breaks silently at scale<1 (interpolated pixels).
  Test 3 pins the full-res read; the rule is stated in `_PickSurface`'s
  docstring.
- **Modal-law violation in tests:** driving the real `exec()` loop would hang
  the suite. All new GUI tests use `_make_dialog` + QTest clicks +
  accept-monkeypatch — the established patterns; no drag loops (press-only
  picks make this easy).
- **Suite-ledger drift:** if any test is added/removed beyond the +23 (or a
  parametrize case count changes), the final number will not equal
  live-baseline + growth — reconcile the ledger honestly (STATE.md rules);
  never delete/weaken a test to force the arithmetic.
- **Full-suite environmental noise:** a fresh failure in the clipboard/COM or
  viewport-ghost family is triaged by (1) re-running the failing file alone,
  (2) the STATE.md baseline-worktree control (copy the gitignored vendored
  `models/` into any worktree or 3 modules cannot collect) — only a
  byte-identical failure at baseline downgrades to environmental.

## PLANNING COMPLETE
Plan: C:\Src\Manga AI Studio\.planning\quick\261102-ifg-level-tool-pick-white-black-points-on-th\261102-ifg-PLAN.md
