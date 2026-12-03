---
phase: quick-261202-uvy
plan: 01
status: complete
subsystem: standalone-flux3-klein-smoke
tags: [flux3-klein, stable-diffusion-cpp, cuda12, manga-cleaning, inpainting, web-ui, 8gb-vram]
requires: []
provides:
  - "Standalone FLUX.3 Image Klein manga-cleaning workspace in C:/Src/flux3-klein-smoke/"
  - "Idempotent CUDA 12 binary & ungated GGUF weight downloader (setup.py)"
  - "Shared crop/mask-hint/sd-cli/feathered-composite engine with live free-VRAM segmentation (clean_core.py)"
  - "Zero-dependency localhost IOPaint-style brush-mask web UI (clean_ui.py + start_ui.bat)"
  - "CLI batch smoke test & labeled comparison strip generator (smoke_test.py)"
  - "Verified RTX 4070 Laptop 8 GB GPU cleaning artifacts and measured benchmarks (out/ + README.md)"
affects: []
tech-stack:
  added:
    - "stable-diffusion.cpp master-1173-95bb623 (Windows CUDA 12 x64 + cudart64_12/cublas64_12/cublasLt64_12)"
    - "FLUX-3-Image-Klein-AD-Q4_K.gguf (3.40 GiB, AtomicChat/FLUX-3-Image-Klein-GGUF)"
    - "Qwen3-VL-4B-Instruct-AD-Q4_K.gguf (2.32 GiB text encoder)"
    - "ae.safetensors (320.6 MiB FLUX VAE)"
  patterns:
    - "Live free-VRAM --max-vram auto-budgeting to trigger sd-cli ggml_graph_cut segmentation on shared 8 GB Windows GPUs"
    - "Mask-centered padded 768x768 crop inference feathered back onto full-res page with bit-exact preservation outside mask"
    - "Translucent magenta (45% opacity) mask-hint reference crop preserving underlying linework/screentone cues"
key-files:
  created:
    - "C:/Src/flux3-klein-smoke/setup.py"
    - "C:/Src/flux3-klein-smoke/clean_core.py"
    - "C:/Src/flux3-klein-smoke/clean_ui.py"
    - "C:/Src/flux3-klein-smoke/start_ui.bat"
    - "C:/Src/flux3-klein-smoke/smoke_test.py"
    - "C:/Src/flux3-klein-smoke/README.md"
  modified: []
key-decisions:
  - "Auto-compute --max-vram from live nvidia-smi free VRAM (free_gb - 0.75, clamped 2.2..6.0) whenever <6.4 GiB is free so sd-cli segments FLUX.3 via ggml_graph_cut instead of failing workspace capacity checks or spilling to WDDM shared memory"
  - "Default mask_hint set to highlight (45% magenta tint) after visual A/B/C testing showed it removes Japanese text and magenta cleanly while preserving underlying screentone density and ink contours better than solid erase"
  - "Recommend 8 steps (~40s/crop) for interactive cleaning since FLUX.3 Klein uses flow_map=true and produces crisp screentone/line reconstruction at 8 steps vs 72s at 16 steps"
duration: 14m
completed: 2026-12-02
---

# Quick Task 261202-uvy: Standalone FLUX.3 Image Klein Smoke Test & Brush-Mask UI Summary

**Standalone FLUX.3 Image Klein (`AD-Q4_K` via `stable-diffusion.cpp` CUDA 12) manga-cleaning CLI and IOPaint-style brush-mask web UI in `C:/Src/flux3-klein-smoke/`, verified live on RTX 4070 Laptop 8 GB with visually inspected speech-bubble and SFX-over-screentone cleans.**

## Performance

- **Duration:** ~14 min (including ~7.5 GB download/extraction + 4 live GPU inference runs)
- **Tasks completed:** 3 / 3
- **Extra pip packages installed:** 0 (pinned Python 3.14.2 stdlib + Pillow + numpy only)
- **Repo impact (`C:/Src/Manga AI Studio`):** Zero source files modified, staged, or committed; ComfyUI untouched

## Deliverables Built (`C:/Src/flux3-klein-smoke/`)

1. **`C:/Src/flux3-klein-smoke/setup.py`** — Idempotent downloader/extractor for `stable-diffusion.cpp` `master-1173-95bb623` CUDA 12 + `cudart` DLLs (extracted flat into `bin/` with strict zip path-traversal validation, T-uvy-01) and ungated `FLUX-3-Image-Klein-AD-Q4_K.gguf` (plus optional `q5`/`q8`), `Qwen3-VL-4B-Instruct-AD-Q4_K.gguf`, and `ae.safetensors` into `models/`. Atomic `.part` downloads, `--check`, `--quant`, `--force`, and `--keep-zips`.
2. **`C:/Src/flux3-klein-smoke/clean_core.py`** — Shared mask-centered padded crop (`compute_padded_crop_box`), 16-aligned FLUX latent sizing (`compute_infer_dimensions`), 3 mask-hint modes (`highlight`, `erase`, `none`), list-form `subprocess.Popen` (`shell=False`, T-uvy-03) runner for `bin/sd-cli.exe` with `nvidia-smi` peak VRAM polling (`VramMonitor`), live free-VRAM `--max-vram` auto-segmentation + auto `--vae-tiling`, dilated/Gaussian-feathered alpha compositing (`feather_composite`) preserving exact bit-identity outside the mask, and labeled 3-panel comparison strip builder (`make_comparison_strip`).
3. **`C:/Src/flux3-klein-smoke/clean_ui.py` & `C:/Src/flux3-klein-smoke/start_ui.bat`** — Zero-dependency localhost (`127.0.0.1:7865`) dark-mode HTML5 Canvas IOPaint-style brush-mask editor with image upload/drag-drop, `C:\Src\chandra-smoke\test_pages\` quick-loader (path-traversal guarded, T-uvy-02), 40 MiB POST cap + non-blocking GPU lock returning HTTP 409 when busy (T-uvy-04), Brush (`B`) / Eraser (`E`) / Pan (`H`), `[` / `]` brush resize, wheel zoom around cursor, 20-step mask + clean-result `Ctrl+Z` undo, hold-`Space` compare, prompt presets, parameter controls, before/after crop thumbnails, log tail viewer, PNG download, and 1-click Save to `out/`.
4. **`C:/Src/flux3-klein-smoke/smoke_test.py`** — CLI batch runner supporting `--box` (pixel or normalized 0..1), `--mask`, `--mask-hint`, `--compare-hints`, `--steps`, `--crop-size`, `--seed`, `--quant`, saving `.cleaned.png`, `.compare.png`, `.crop_{before,ref,after}.png`, `.summary.json`, and `.sd.log` into `out/`.
5. **`C:/Src/flux3-klein-smoke/README.md`** — Standalone runbook with measured GPU timings, peak VRAM, visual A/B/C comparison table, recommended settings, hard-won gotchas, and disk reclaim guide.

## Live GPU Smoke Test Results (RTX 4070 Laptop 8 GB)

Tested on `C:/Src/chandra-smoke/test_pages/006.jpg` (`1200x1744`, `768x768` padded crop, `q4`, `cfg_scale=1.0`, `euler`, `seed=42`, with ~4.0–4.2 GiB desktop VRAM baseline active):

| Run | Target | Hint | Steps | Time | Peak VRAM (total GPU) | Visual Inspection Verdict | Artifact |
|---|---|---|---:|---:|---:|---|---|
| 1 | Speech bubble `ううっ…！でるっ!!!` (`408,506,540,715`) | `highlight` | 16 | 72.38s | 7.33 GiB (7507 MiB) | Clean white bubble interior, zero text/magenta residue, bubble border & intersecting hair strands seamlessly reconstructed, outside pixels bit-exact (`outside_exact=True`). | `C:/Src/flux3-klein-smoke/out/006_highlight.compare.png` |
| 2 | SFX/text `イってる…!?` over dark gradient screentone (`576,488,660,767`) | `highlight` | 8 | 41.61s | 6.53 GiB (6691 MiB) | **Best.** Text + magenta 100% gone; exact gradient screentone & vertical ink contour preserved through translucent mask; adjacent bubbles untouched. | `C:/Src/flux3-klein-smoke/out/sfx_ab/006_highlight.compare.png` |
| 3 | Same SFX/screentone region | `erase` | 8 | 39.65s | 6.64 GiB (6803 MiB) | Clean, zero magenta residue; slightly softer line reconstruction where opaque magenta hid underlying contour. | `C:/Src/flux3-klein-smoke/out/sfx_ab/006_erase.compare.png` |
| 4 | Same SFX/screentone region | `none` | 8 | 39.86s | 6.62 GiB (6776 MiB) | Cleaned all text in crop; feathered composite pasted only the masked region cleanly with zero magenta risk. | `C:/Src/flux3-klein-smoke/out/sfx_ab/006_none.compare.png` |

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 1 - Bug] Fixed `sd-cli.exe` minimum size sanity threshold for dynamically linked release binary**
- **Found during:** Task 3 (`setup.py` verification after download)
- **Issue:** In `stable-diffusion.cpp` `master-1173-95bb623`, `sd-cli.exe` is dynamically linked against `stable-diffusion.dll` (157 MiB) and `ggml-cuda.dll` (365 MiB), making `sd-cli.exe` 465.5 KiB — below the initial 1 MiB threshold in `setup.py` and `clean_core.py`, causing `setup.py --check` to report `[MISSING] bin/sd-cli.exe` even after `sd-cli.exe --version` succeeded.
- **Fix:** Lowered `SD_CLI_MIN_BYTES` to `100_000` in `setup.py` and updated `clean_core.check_environment()` to verify `sd-cli.exe >= 100_000` plus `stable-diffusion.dll` and `ggml-cuda.dll`.
- **Files modified:** `C:/Src/flux3-klein-smoke/setup.py`, `C:/Src/flux3-klein-smoke/clean_core.py`

**2. [Rule 2 - Missing Critical Functionality] Added live free-VRAM `--max-vram` auto-segmentation safeguard**
- **Found during:** Task 3 (multi-run SFX A/B comparison while desktop apps occupied ~4.0 GiB VRAM)
- **Issue:** Without `--max-vram`, `sd-cli.exe` assumed an unlimited/6.4 GiB budget and tried to stage the full 3.48 GiB FLUX.3 DiT in 1 segment, leaving only ~400–600 MiB free VRAM on the 8 GB card and failing `execution engine cannot make enough memory available on CUDA0: need 1808.44 MB device`.
- **Fix:** Added `query_free_vram_mb()` and `compute_auto_max_vram_gb()` in `clean_core.py` to pass `--max-vram <free_gb - 0.75>` (when `< 6.4 GiB` is free) plus `--vae-tiling` for crops `> 768` px or tight VRAM (`< 2.6 GiB`). This activates `ggml_graph_cut` automatic segmentation (`44 segments`), cuts peak total GPU VRAM from 7.33 GiB to 6.53–6.64 GiB, improves speed (~40s at 8 steps vs WDDM spill), and passed 3/3 consecutive runs with zero failures.
- **Files modified:** `C:/Src/flux3-klein-smoke/clean_core.py`, `C:/Src/flux3-klein-smoke/README.md`

## Post-Completion Fix (2026-12-03 — user-reported UI clean failure)

**Symptom:** UI clean failed at `vae encode` with `graph capacity exceeded. Requested 11888016 bytes, 0 bytes available … pending device commit is 760872596 bytes`. Root cause: the old `free_gb - 0.75` auto-`--max-vram` margin was too tight under WDDM device-commit noise when desktop VRAM usage was higher than during the original test runs.

**Fixes (all in `C:/Src/flux3-klein-smoke/`, zero MAS repo changes):**
- `clean_core.py`: margin raised 0.75 → **1.25 GiB**; new memory-failure **retry ladder** (`is_memory_failure` heuristic + `compute_retry_max_vram_gb`) — retries with forced `--vae-tiling` and progressively tighter budgets (`free - 2.0`, then `free - 2.75` **+ `--mmap`**, clamped ≥ 2.2, live free VRAM re-queried per attempt). The mmap rung covers the host-side twin failure observed live during verification (`RAM graph capacity exceeded … flux3 segment 32/44 failed`), which tightening alone cannot fix — disk-backed weights bypass the RAM staging graph at no speed cost.
- Every run (success or failure) now persists full command + log to `out\last_run.log`; errors cite that path.
- `clean_ui.py`: failed cleans dump the full copyable error into the log panel (auto-opened) + **Copy Log** button (clipboard API with fallback); error toast lasts 12s and points at the panel.
- Ladder verified live: it fired 3/3 attempts correctly under a real contention window; exact previously-failing smoke run then passed at 18.8–19.1s (peak 6.25–6.42 GiB, `outside_exact=True`); mmap probe green at the same tight budget.

## Post-Completion Fix 2 (2026-12-03 — user-reported composite shadow + paint input lag)

- **Shadow around cleaned mask:** the model regenerates the whole inference crop and often erases beyond the painted mask; the old dilate 6px + feather 8px composite band (~30px soft ring) blended that wider regeneration into the result as a dark halo. Defaults tightened to **dilate 2 / feather 3** everywhere (`clean_core`, `smoke_test`, UI inputs + server clamps); verified live with a mask-boundary zoom strip (`out/boundary_check.png`) — SFX gone, screentone seamless, no halo.
- **Paint input lag on huge pages:** undo snapshots were full-canvas `getImageData` GPU→CPU readbacks on every mousedown, plus a full mask-canvas mutation + re-render per mousemove. Now: snapshots are GPU-side canvas copies (`drawImage` canvas→canvas), renders are rAF-coalesced (`scheduleRender`), and stroke segments are rAF-batched (`queueStrokeSegment`/`flushPendingSegments`, flushed synchronously on mouseup); `MAX_HISTORY` 20 → 12 (snapshot byte-cost is unchanged per entry, canvases vs ImageData).
- Python `py_compile` + embedded-JS `node --check` both green; live GPU run 31.0s, peak 6.09 GiB, `outside_exact=True`.

## Self-Check: PASSED

- Verified all 6 files exist in `C:/Src/flux3-klein-smoke/` (`setup.py`, `clean_core.py`, `clean_ui.py`, `start_ui.bat`, `smoke_test.py`, `README.md`).
- Verified `setup.py --check` reports `Status: READY` (`bin/sd-cli.exe`, CUDA 12 DLLs, `FLUX-3-Image-Klein-AD-Q4_K.gguf`, `Qwen3-VL-4B-Instruct-AD-Q4_K.gguf`, `ae.safetensors`).
- Verified `clean_ui.py` ephemeral server returns `GET /`, `GET /api/status` (`ready: true`, `quants: ['q4']`), `GET /api/test-pages` (15 pages), `GET /api/test-page/<file>`, and blocks path traversal (`HTTP 400`).
- Verified live GPU smoke-test artifacts exist in `C:/Src/flux3-klein-smoke/out/` and `C:/Src/flux3-klein-smoke/out/sfx_ab/`, visually inspected all 4 `.compare.png` strips via Read.
- Verified `git -C "C:/Src/Manga AI Studio" status --short` shows zero new modifications or staged files in the repo source tree.
