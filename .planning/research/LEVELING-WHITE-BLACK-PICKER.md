# Research — White/Black point picker (B&W "de-grey-cast" leveling)

*Status: RESEARCH ONLY — nothing built. Written 2026-11-02 after the gsd-fast
scope check routed this to a future /gsd-quick task. Question from Stella:
"select a white and a black in the page and the color correction applies to
make the rest less grey-cast and more white and black."*

## Verdict

**Yes — this has been done, it is THE canonical manga-cleaning technique, and
it will do exactly what you want.** In the scanlation world it's called
**"leveling"** and it is step one of every cleaning guide. The click-to-pick
interaction you describe is the standard **Levels eyedropper** that Photoshop
and GIMP have shipped for decades. PanelCleaner (our porting reference) does
**not** have it — it would be a differentiator, and the math is already in
our codebase.

## Evidence

### 1. It's the standard scanlation workflow ("leveling")

- **The Idiot's Guide to Editing Manga** (insidescanlation.com),
  *Cleaning → Leveling*: "Most scans that come to you will look like a **gray
  film is pasted on top** of them." → fixed by dragging the Levels black/white
  input arrows until "white is true white and black is true black".
  https://insidescanlation.com/etc/The-Idiots-Guide-to-Editing-Manga/guide/cleaning/level.html
- **Bakkin cleaning guide**: "ensure white areas appear as pure white (255) and
  black areas pure black (0)… drag the black and white points **just past the
  histogram peaks**… I don't like pushing further than 90% of the peaks since
  that loses midtone detail."
  https://bakkin.moe/cleaning-guide
- **Quicksandscans dusting guide**: level first, then dust; describes
  "hyperleveling" (253:1:255) as an inspection trick.
  https://quicksandscans.wordpress.com/dusting
- r/Scanlation & r/manga IAMA threads: cleaners describe leveling the same
  way, always with the same warning about over-leveling (below).

### 2. The exact pick-white/pick-black interaction exists in every major editor

- **Photoshop Levels** — three eyedroppers (black / gray / white). Adobe docs
  confirm the semantics: "moving the black point slider to level 5 maps all
  pixels at 5 and lower to level 0; white point at 243 maps all pixels at or
  above 243 to 255. The remaining levels are redistributed between 0 and 255."
  Alt-drag previews which pixels are being clipped.
  https://helpx.adobe.com/photoshop/using/levels-adjustment.html
- **GIMP Levels** — "Three eyedroppers… clicking on the image, the clicked
  pixel determines the white point, the black point or the mid point according
  to the eye-dropper you chose. Works on all channels." GIMP also has a
  **"Sample Average" radius** option ("averaged color value from nearby
  pixels") — validates sampling a small patch instead of one pixel — and an
  **Auto Input Levels** button.
  https://docs.gimp.org/3.0/en/gimp-tool-levels.html
- **darktable Levels** — three color pickers + an Auto button (black/white
  from histogram borders, gray at the mean); its automatic mode is literally
  percentile-based point setting.
  https://docs.darktable.org/usermanual/3.6/en/module-reference/processing-modules/levels

### 3. Manga-specific tools

- **PanelCleaner** (`pcleaner`, our reference checkout at C:\Src\PanelCleaner):
  grep shows **no levels/white-point/contrast-stretch op** anywhere — it does
  masking, inpainting, denoising only. Upstream roadmap: "Currently no new
  features planned." → nothing to port; a picker would be ours.
- **anohikari/MangaCleaner**: small tool for "quickly cleaning speechbubbles
  and leveling images" — leveling exists there in basic form.
  https://github.com/anohikari/MangaCleaner
- **NeTRuNNeRGLiTCH/manga-cleaner**: inpainting/cleaning only, no levels.
- **yellowdolphin/AutoLevels**: batch photo tool built around black/white
  point correction (sampling modes: Smooth / Histogram / Perceptive) — more
  validation for both manual picking and percentile auto.
  https://github.com/yellowdolphin/autolevels

### 4. Math — already in our codebase

A picked white `w` / black `b` stretch is the input-levels curve
`[(0,0), (b,0), (w,255), (255,255)]` — i.e. `image_ops.levels_lut(b, w,
gamma)` (core/image_ops.py:497), or equivalently master-curve points in
`curves_page`. **No new core algorithm is needed**; the feature is a picker UX
plus point injection into the existing Curves dialog.

## Will it work as you want? Yes — with 4 documented caveats

Every source agrees on the failure modes; all four have known mitigations:

1. **Over-leveling destroys screentones/midtones.** Guides say to stop where
   faint details "just barely start to disappear" / ~90% of histogram peaks.
   → Our mitigations already exist: the Curves dialog's live full-page preview
   + the D-08 luminance histogram behind the curve grid. Pick conservative
   points, watch the preview. (Possible later nicety: a clipping preview like
   Photoshop's Alt-drag.)
2. **Gutter shadow.** Paper near the spine is darker; picking white from the
   gutter (or leveling until the gutter is clean) over-levels everything else.
   Guides: level from *typical* paper, clean the gutter separately. → picking
   from a whole-page thumbnail actually nudges toward the right behavior.
3. **Leveling amplifies dust/JPEG noise** — that's why scanlation guides order
   it level → dust. → We have Denoise; pipeline order level → denoise matches
   both the guides and PanelCleaner's denoise-after-inpaint philosophy.
4. **Per-channel vs master.** Photoshop's eyedroppers can skew color when
   channels differ; for B&W manga the picker should drive the **RGB master
   curve only** (the Curves dialog already separates master from R/G/B — pick
   on master, done). Per-channel gray-point neutralization is a color-photo
   feature; not needed here.

## Design fork decided earlier this session (for the future /gsd-quick task)

- **A. Pick inside the Curves dialog** — modal flow untouched; page thumbnail
  (denoise-minimap pattern) + "Pick White"/"Pick Black" buttons; click samples
  a small patch (GIMP-style sample-average); injects `(b,0)`/`(w,255)` master
  points; live preview through the existing `_refresh` → `_preview` path.
- **B. Modeless dialog + canvas eyedropper** — best UX, but un-modals the
  whole apply/cancel gate flow (flagged in dialog-previews.md as its own
  architecture task).
- **C. Auto button** — percentile points from the histogram (darktable
  "automatic mode" precedent), one-click de-grey for most scans; composes
  with A.
- Recommended when this resumes: **A + C**.

## Sources index

- https://insidescanlation.com/etc/The-Idiots-Guide-to-Editing-Manga/guide/cleaning/level.html
- https://bakkin.moe/cleaning-guide
- https://quicksandscans.wordpress.com/dusting
- https://helpx.adobe.com/photoshop/using/levels-adjustment.html
- https://docs.gimp.org/3.0/en/gimp-tool-levels.html
- https://docs.darktable.org/usermanual/3.6/en/module-reference/processing-modules/levels
- https://github.com/anohikari/MangaCleaner
- https://github.com/yellowdolphin/autolevels
- https://github.com/VoxelCubes/PanelCleaner (no leveling; frozen roadmap)
