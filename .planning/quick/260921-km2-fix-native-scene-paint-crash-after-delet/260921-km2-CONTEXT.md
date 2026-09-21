# Quick Task 260921-km2: fix native scene-paint crash after deleting a detected box (drawItems UAF) - Context

**Gathered:** 2026-09-21
**Status:** Ready for planning

<domain>
## Task Boundary

Fix the recurring native crash (Windows ACCESS_VIOLATION / SIGABRT) that kills
the app after a detected box is deleted. Crash evidence (from
`~/.manga_ai_studio/logs/mas.log` + `mas-hang.log`):

- 2026-09-21 01:10:01 — `0xC0000005` ACCESS_VIOLATION, read from `0x90`, at
  `Qt6Widgets.dll!+0x003C22B3` (PySide6 6.10.1). Native stack resolved via
  export table: `QGraphicsScene::drawItems+0x43F` → scene-private draw helpers
  → `QGraphicsView::paintEvent+0x27E`, dispatched from
  `QCoreApplicationPrivate::sendPostedEvents` (a QUEUED repaint, not a
  synchronous paint). Session trail: `delete_key: selected=1` 01:08:32 →
  `graveyard_release: held=1` 01:08:32 → copy-text events →
  `graveyard_release: held=10` 01:09:34 → crash 01:10:01.
- 2026-09-11 00:25:13 — IDENTICAL offset `+0x003C22B3`, read from `0x98`,
  **12 ms after** `graveyard_release: held=5`. Same session had repeated
  box-layer rebuilds (`held=6/11/11/11/11/8`).
- 2026-09-18 15:56:00 — SIGABRT (ucrtbase abort via VCRUNTIME — pure-virtual
  call or assert) ~1.7 s after the third `delete_key: selected=1` of the
  session, in the QGraphicsScene paint/prepare region
  (`Qt6Widgets+0x3C9xxx`), with the aborting frame reached from
  `canvas.py:1820 mouseMoveEvent` (box-move handler).
- Same crash class was diagnosed in plan 07-02 (paint dispatch on freed
  BoxItem/TypesetOverlayItem during queued scene flush) and addressed by the
  plan 07-06 "graveyard" (deferred wrapper release, `canvas.py:2644-2679`).
  The graveyard is firing correctly; the crash class is back through a
  different window.

Suspected mechanism (to be confirmed by research): a deleted box's C++ item
(or its TypesetOverlayItem child) remains referenced by a Qt-side structure —
scene index/BSP, a pending UpdateRequest painted via drawItems' item list, an
event filter, an animation/timer, or a Python-side holder (selection order,
primary box, group-move map, inline editor, cursor hover state) — and a queued
scene paint dereferences it after Shiboken deletes it.

</domain>

<decisions>
## Implementation Decisions

### Fix strategy
- **Root cause + hardening** (user-selected). Research must pin the ACTUAL
  dangling reference (which structure holds the freed item through the queued
  paint), the fix targets that cause, AND the box-removal seam gets hardened
  so every removal site (single delete, group delete, set_boxes rebuild,
  undo) is safe by construction — not just the diagnosed instance.
- Do NOT merely lengthen timers or add sleeps; timing-based mitigation is not
  a fix.

### Claude's Discretion
- **Instrumentation:** permitted but light-touch — if the diagnosis retains
  residual uncertainty, add cheap DEBUG breadcrumbs (gui namespace → file
  sink) at the retirement/paint-guard seams so a recurrence is conclusive.
  No heavyweight always-on tracing.
- **Repro & testing posture:** do NOT add a test that deliberately crashes
  natively (a native AV in pytest can poison the whole suite run on Windows).
  Use invariant tests (retirement/deferred-release behavior, no-live-wrapper
  assertions, guard unit tests) + full existing suite.
- **PySide6 angle:** research SHOULD check whether this QGraphicsScene
  drawItems AV is a known Qt 6.10.1 defect fixed in a later patch release,
  but a PySide6 upgrade is OUT OF SCOPE for this task unless research finds
  the crash is purely an upstream bug with no code-side defense.

</decisions>

<specifics>
## Specific Ideas

- Code seams already implicated by prior plans: `canvas.py` `_retire_boxes` /
  `_release_graveyard` (2644-2679), `_remove_box` (~3687), group-delete branch
  (~2411-2427), `set_boxes` rebuild (~2681+, retires at 2719), undo retire
  (3704); `box_item.py` `TypesetOverlayItem` (paint has a `Shiboken.isValid`
  guard at 691) and its `set_content`-queued updates.
- The 09-18 aborting frame in `mouseMoveEvent` (box-move) suggests the
  dangling access may not be paint-only: a move/commit path touching a
  retired wrapper is also in scope for research.
- Prior art in repo: `.planning/milestones/v1.2-phases/07-*/07-02-DIAGNOSTIC.md`
  (original crash class), plan 07-06 graveyard design notes in canvas.py
  comments, `260920-wkm` stale-mask task (most recent detection-flow change —
  regression suspect for interaction changes).

</specifics>

<canonical_refs>
## Canonical References

- `C:/Users/Stella/.manga_ai_studio/logs/mas.log` (sessions 09-11, 09-18,
  09-20/21) and `mas-hang.log` (faulthandler dumps incl. the aborting-frame
  capture in `canvas.py:1820 mouseMoveEvent`)
- `.planning/milestones/v1.2-phases/07-typesetting-tran-02-render-translated-text-into-the-page/07-02-DIAGNOSTIC.md`
  and `deferred-items.md` (same crash class, prior diagnosis)
- Repo AGENTS.md (pinned interpreter, suite ledger rules)

</canonical_refs>
