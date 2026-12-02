---
phase: 261201-w8z
plan: 01
subsystem: cli-tools
tags: [cli, masks, photoshop, affinity, project-io, headless, pillow, numpy]
status: complete

requires:
  - phase: 05-project-persistence-image-ops-export
    provides: ".mas container format (project_io.build_page_entries, save_project, save_project_incremental, load_project, sha256_file, verify_original)"
  - phase: 08-masker-selective-inpaint
    provides: "Three-plane mask model and 1-bit packed plane blobs (mask_planes.unpack_binary, composite = manual | (auto & ~erase))"
provides:
  - "Qt-free mask/image importer library and argparse CLI (`python -m manga_ai_studio.tools.import_masks`)"
  - "Windows launcher `import_masks.bat` pinning the project Python 3.14.2 interpreter"
  - "Unit and round-trip integration tests (`tests/test_core/test_import_masks.py`)"
affects: [project-import, cleaning-workflow]

tech-stack:
  added: []
  patterns:
    - "Headless Qt-free CLI reusing core/project_io and core/mask_planes directly"
    - "Auto alpha-vs-luma mask detection supporting transparent RGBA, palette tRNS, 8-bit/16-bit grayscale, and RGB exports"
    - "Non-destructive --merge recomposing manual | (auto & ~erase) via save_project_incremental"

key-files:
  created:
    - manga_ai_studio/tools/__init__.py
    - manga_ai_studio/tools/import_masks.py
    - import_masks.bat
    - tests/test_core/test_import_masks.py
  modified: []

key-decisions:
  - "Use case-insensitive natural sort (natsort alg=ns.IGNORECASE) in discover_images so mixed-case page names (e.g. Page_02.jpg alongside page_01.png) stay in natural page order and cannot misalign under --match-order"
  - "Scale 16-bit grayscale mask PNGs (mode I;16 / I) down to 8-bit via right-shift by 8 instead of Pillow's default clamping of values >255, avoiding false-solid masks from 16-bit Photoshop exports"
  - "In --merge mode, keep existing .mas files byte-identical on disk whenever an existing page has no matching incoming mask, and preserve extra pages already listed in manifest.json"

patterns-established:
  - "Standalone headless utilities live under manga_ai_studio/tools/ with zero Qt/torch imports and an optional root .bat launcher mirroring start.bat"

requirements-completed:
  - QUICK-261201-w8z

duration: 18min
completed: 2026-12-01
---

# Quick Task 261201-w8z: Mask-to-MAS Project Importer CLI Summary

**Headless Qt-free CLI (`manga_ai_studio.tools.import_masks` + `import_masks.bat`) that imports original manga pages and Photoshop/Affinity mask exports (transparent alpha or grayscale/RGB luma) into a ready-to-open `_mas_project/` with manual-plane masks, verified originals, and safe `--merge`/`--overwrite` guards.**

## Performance

- **Duration:** 18 min
- **Started:** 2026-12-02T04:29:19Z
- **Completed:** 2026-12-02T04:46:55Z
- **Tasks:** 2 (Task 1 tracer + Task 2 test suite)
- **Files created:** 4

## Accomplishments

- Built `manga_ai_studio/tools/import_masks.py` (strictly Qt-free: stdlib + numpy + Pillow + natsort + `core/project_io` + `core/mask_planes`) exporting `discover_images`, `match_masks`, `load_original_rgb`, `decode_mask_image`, `import_project`, `build_arg_parser`, and `main`.
- Supported Photoshop/Affinity mask workflows automatically: transparent RGBA / LA / palette-transparency PNGs decode via alpha channel in `auto` mode (so black or colored strokes on transparent background become foreground 255), while opaque grayscale/RGB/16-bit exports fall back to luminance (with `--mask-mode`, `--threshold`, `--invert`, and `--resize-masks` overrides).
- Wrote MAS projects directly to `<images>/_mas_project/` (or `-o/--out`) populating `mask.bin` composite, `manualmask.bin` (or `automask.bin` with `--plane auto`), embedded RGB `image.png`, and SHA-256 verified `original.json` so `File -> Open Folder` opens the chapter immediately with `Show Original` enabled.
- Added existing-project safety: refuses to clobber an existing `manifest.json` unless `--overwrite` or `--merge` is supplied; `--merge` preserves existing `PageBox` annotations, untouched mask planes (`raw`/`auto`/`manual`/`erase`), maskless existing `.mas` pages (byte-identical), and extra manifest pages while recomposing `composite = manual | (auto & ~erase)` via `project_io.save_project_incremental`.
- Added `import_masks.bat` at repo root pinning `C:\Users\Stella\.pyenv\pyenv-win\versions\3.14.2\python.exe` (mirroring `start.bat`).
- Added 18 headless unit and round-trip integration tests in `tests/test_core/test_import_masks.py`; full headless pytest suite passes (`1758 passed, 9 skipped`, 0 failed; 1767 = 1749 baseline + 18 new).

## Task Commits

1. **Task 1: Implement headless mask-to-MAS importer CLI and Windows launcher** — `87f7c51` (feat)
2. **Rule 1 Auto-fix: Case-insensitive natural sort in `discover_images`** — `fdf59ef` (fix)
3. **Task 2: Add unit and round-trip tests covering Photoshop/Affinity masks and MAS project loading** — `c18ebd0` (test)

## Files Created/Modified

- `manga_ai_studio/tools/__init__.py` — Tools subpackage marker documenting the headless Qt-free contract.
- `manga_ai_studio/tools/import_masks.py` — Importer library and argparse CLI (`python -m manga_ai_studio.tools.import_masks`).
- `import_masks.bat` — Windows CLI wrapper pinning the project Python 3.14.2 interpreter.
- `tests/test_core/test_import_masks.py` — 18 `@pytest.mark.unit` tests covering alpha/luma/palette/16-bit decoding, thresholds, resizing, security bounds (T-QKN-01..03), matching modes, full `project_io` round-trip, `--overwrite`/`--merge`/`--dry-run`, and CLI exit codes.

## Decisions Made

- Used `natsort.ns.IGNORECASE` in `discover_images` so mixed-case page names maintain Windows-Explorer natural order and cannot misalign under `--match-order`.
- Scaled 16-bit grayscale mask exports (`mode == "I;16*"` / `"I"`) by `>> 8` before thresholding so 16-bit Photoshop grayscale masks threshold accurately instead of clamping values >255 to 255.
- Preserved existing `manifest.json` project name during `--merge` when `--name` is not explicitly provided, and matched incoming masks against existing `.mas` page dimensions during `--merge` so geometry-altered pages validate cleanly.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 1 - Bug] Case-sensitive natural sort reordered mixed-case page names**
- **Found during:** Task 2 (`test_match_masks_stems_suffixes_custom_and_unmatched`)
- **Issue:** `natsorted(found, key=lambda p: p.name)` sorted ASCII uppercase before lowercase (`Page_02.jpg` before `page_01.png`), breaking natural page order and risking silent misalignment under `--match-order`.
- **Fix:** Switched `discover_images` to `natsorted(found, key=lambda p: p.name, alg=ns.IGNORECASE)`.
- **Files modified:** `manga_ai_studio/tools/import_masks.py`
- **Verification:** Re-ran `tests/test_core/test_import_masks.py` (all 18 tests passed) and full headless suite (1758 passed, 9 skipped).
- **Commit:** `fdf59ef`

## Issues Encountered

None beyond the Rule 1 sorting fix above.

## User Setup Required

None. Usage:

```powershell
# Basic import (creates <images_dir>\_mas_project\manifest.json + *.mas)
.\import_masks.bat "C:\path\to\originals" "C:\path\to\masks"

# Preview matches and detected alpha/luma modes without writing files
.\import_masks.bat "C:\path\to\originals" "C:\path\to\masks" --dry-run

# Merge updated masks into an existing MAS project (preserves boxes & untouched planes)
.\import_masks.bat "C:\path\to\originals" "C:\path\to\masks" --merge
```

## Self-Check: PASSED

- Verified files exist: `manga_ai_studio/tools/__init__.py`, `manga_ai_studio/tools/import_masks.py`, `import_masks.bat`, `tests/test_core/test_import_masks.py`.
- Verified commits exist: `87f7c51`, `fdf59ef`, `c18ebd0`.
- Verified `python -m manga_ai_studio.tools.import_masks --help` and `import_masks.bat --help` exit 0.
- Verified `tests/test_core/test_import_masks.py`: 18 passed in 1.60s.
- Verified full headless suite (`-q -n 2 --dist loadfile`): 1758 passed, 9 skipped, 0 failed.
- Stub scan: zero stubs/TODOs found.
- Threat surface scan: all mitigations T-QKN-01, T-QKN-02, and T-QKN-03 implemented and covered by tests; no unmodeled attack surface introduced.
