# Quick Task 260917-x3j: Reusable SFX/text stamp library (global + per-project) - Context

**Gathered:** 2026-09-17
**Status:** Ready for planning

<domain>
## Task Boundary

Add a reusable stamp library to the app: a gallery of SFX/text stamps (e.g. a heart
in a specific font, an "Ah" in a specific font, a "BOOM" with outline + glow) that
the user drags from the gallery onto the manga page. Dropping a stamp creates ONE
text box at the drop location pre-filled with the stamp's text and full style; the
box is then freely resizable with the existing handles. Two libraries: GLOBAL
(available in every project) and PER-PROJECT (rides with the loaded project). The
UI lives at the bottom of the right side bar as two collapsed-by-default sections.

</domain>

<decisions>
## Implementation Decisions

### Section layout (user-locked)
- TWO stacked `CollapsibleSection`s at the bottom of the right SidePanel:
  **Global Stamps** on top, **Project Stamps** below — otherwise identical
  widgets (same list widget, same item look, same context menu).
- Both sections COLLAPSED by default (the right bar is already a tall
  workflow stack — Detection, Brush, Edit sections above).

### Stamp content = "basically a clipboard" (user-locked)
- A stamp captures the **text + the FULL `TextStyle`** — font family,
  bold/italic, size/auto-fit, color (incl. alpha), alignment H/V, vertical,
  rotation, char/line spacing, outline, glow, shadow, fill framework
  (solid/gradient/pattern) — everything the Inspector edits today.
- Box GEOMETRY is NOT captured: after a drop the user resizes (auto-fit
  governs the initial size, per the original request "resized to size").
- Creation is clipboard-style: **save the currently selected box as a stamp**
  (pick a name, done). No from-scratch editor UI.
- Lightweight management must exist: rename + delete per stamp (context menu
  on the gallery item or equivalent minimal affordance).

### Storage (user accepted the proposed shape; details settled by research)
- **Global library:** one JSON file owned by the app in the app's own config
  directory (`~/.manga_ai_studio/stamps.json`) — loaded once per session,
  shared across all projects.
- **Project library:** a stamps JSON stored WITH the project (alongside
  `manifest.json` or as a project entry — research picks the lowest-risk seam
  through `project_io`/the session load/save path).
- **Stamp schema:** `{ name, text, style: <TextStyle.to_dict()> }` — reuse
  `TextStyle.from_dict` verbatim as the load boundary (V5 tolerance, legacy
  fallback) so there is exactly ONE serialization spelling (D-07 discipline).
  Schema versioning field from day one; unknown keys ignored on load.

### Gallery previews (user-locked rendering approach)
- Each stamp is rendered with the REAL text renderer (font + outline/glow/
  shadow/fill effects) as a small thumbnail, "like a regular text bubble".
- Background is contrast-aware: default gray; when the text's effective fill
  color is too close to the background gray, that item's background flips to
  white or black — whichever contrasts more. Exact luminance threshold =
  implementer's discretion.

### Claude's Discretion
- Contrast threshold + gray tone for thumbnails.
- Exact placement of the "Save selection as stamp" affordance (Inspector
  button vs section-header button — pick what matches existing patterns).
- Drag implementation details (Qt drag MIME, event handling) per research.
- Degenerate cases: empty-text stamps allowed (a pure-glyph style? no — text
  is the point; empty text rejected at save), very long text (thumbnail
  scales to fit), missing font at render time (Qt fallback, never crash).

</decisions>

<specifics>
## Specific Ideas

- The drag interaction is the core ask: "grab the item from the gallery and
  just drag it onto the manga page". Click-to-place is NOT a substitute.
- Dropping must feel like the existing box creation: the new box participates
  in BOXES undo (one push), `boxes_modified`, selection, and the Inspector —
  exactly like a user-drawn box, just with text + style pre-filled.
- The Project Stamps section must follow the project session lifecycle:
  empty (or hidden-empty) when no project is open, loaded on project open,
  saved with the project, cleared on session swap (cross-session bleed is a
  known bug class in this codebase — see 260826-1by).

</specifics>

<canonical_refs>
## Canonical References

- `manga_ai_studio/core/text_style.py` — TextStyle + to_dict/from_dict (the
  serialization spelling a stamp's style block must reuse verbatim).
- `manga_ai_studio/gui/side_panel.py` — CollapsibleSection chrome + SidePanel.
- `manga_ai_studio/gui/tools_panel.py` — section body widgets precedent.
- `manga_ai_studio/gui/text_renderer.py` — the render path thumbnails reuse.
- `manga_ai_studio/core/project_io.py` — project save/load (manifest +
  per-page .mas; atomic-write helper `_atomic_write_bytes`).
- Prior art in quick tasks: 260824-viq (rotation/spacing Inspector fields),
  260909-nj9 (alpha color), 260910-vej (fill framework), 260826-1by
  (cross-session bleed discipline).

</canonical_refs>
