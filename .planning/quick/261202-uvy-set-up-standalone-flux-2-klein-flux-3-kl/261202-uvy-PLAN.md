---
phase: quick-261202-uvy
plan: 01
type: execute
wave: 1
depends_on: []
files_modified:
  - C:/Src/flux3-klein-smoke/setup.py
  - C:/Src/flux3-klein-smoke/clean_core.py
  - C:/Src/flux3-klein-smoke/clean_ui.py
  - C:/Src/flux3-klein-smoke/start_ui.bat
  - C:/Src/flux3-klein-smoke/smoke_test.py
  - C:/Src/flux3-klein-smoke/README.md
autonomous: true
requirements:
  - QUICK-FLUX3-SMOKE-01
  - QUICK-FLUX3-SMOKE-02
  - QUICK-FLUX3-SMOKE-03

must_haves:
  truths:
    - "Running setup.py idempotently downloads stable-diffusion.cpp CUDA 12 binaries, cudart DLLs, FLUX-3-Image-Klein-AD-Q4_K.gguf, Qwen3-VL-4B-Instruct-AD-Q4_K.gguf, and ae.safetensors into C:/Src/flux3-klein-smoke/bin and models without modifying ComfyUI or Manga AI Studio."
    - "Running smoke_test.py on a real manga page from C:/Src/chandra-smoke/test_pages/ executes FLUX.3 Image Klein via sd-cli.exe on the RTX 4070 Laptop 8 GB GPU, produces a feathered full-res cleaned PNG, a labeled side-by-side comparison PNG, and a JSON summary with timing and peak VRAM."
    - "Launching clean_ui.py (or start_ui.bat) serves a localhost IOPaint-style brush-mask web editor with zero extra pip dependencies, supporting image upload, quick-loading from C:/Src/chandra-smoke/test_pages/, brush/erase/undo/zoom-pan, before/after comparison, editable cleaning prompt and parameters, and 1-click FLUX.3 Klein cleaning."
    - "No files inside C:/Src/Manga AI Studio source tree (including unrelated uncommitted edits in manga_ai_studio/gui/main_window.py and tests/test_gui_project.py) are modified or staged."
  artifacts:
    - path: "C:/Src/flux3-klein-smoke/setup.py"
      provides: "Idempotent downloader/extractor for sd.cpp CUDA 12 binaries, cudart, and ungated FLUX.3 Klein GGUF + Qwen3-VL-4B + VAE weights"
    - path: "C:/Src/flux3-klein-smoke/clean_core.py"
      provides: "Shared mask-centered padded crop, mask-hint reference builder, sd-cli.exe runner with nvidia-smi peak VRAM polling, feathered alpha composite, and comparison strip helper"
    - path: "C:/Src/flux3-klein-smoke/clean_ui.py"
      provides: "Self-contained localhost HTTP server + single-page dark-mode HTML5 canvas IOPaint-style brush-mask editor"
    - path: "C:/Src/flux3-klein-smoke/start_ui.bat"
      provides: "Double-click Windows launcher pinned to C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe"
    - path: "C:/Src/flux3-klein-smoke/smoke_test.py"
      provides: "CLI batch smoke test and side-by-side comparison generator matching chandra-smoke and mangallm-try conventions"
    - path: "C:/Src/flux3-klein-smoke/README.md"
      provides: "Standalone runbook with measured GPU timings, peak VRAM, CLI/UI usage, hard-won gotchas, and disk reclaim guide"
  key_links:
    - from: "C:/Src/flux3-klein-smoke/clean_ui.py"
      to: "C:/Src/flux3-klein-smoke/clean_core.py"
      via: "imports clean_masked_region, check_environment, list_installed_quants, DEFAULT_PROMPT"
    - from: "C:/Src/flux3-klein-smoke/smoke_test.py"
      to: "C:/Src/flux3-klein-smoke/clean_core.py"
      via: "imports clean_masked_region, make_comparison_strip, check_environment"
    - from: "C:/Src/flux3-klein-smoke/clean_core.py"
      to: "C:/Src/flux3-klein-smoke/bin/sd-cli.exe"
      via: "subprocess.Popen list-form invocation with --diffusion-model, --vae, --llm, -r, -p, -W, -H, --offload-to-cpu"
---

<objective>
Set up a standalone FLUX.3 Image Klein manga-cleaning smoke test and IOPaint-style brush-mask web UI in `C:\Src\flux3-klein-smoke\` sized for the host's RTX 4070 Laptop 8 GB VRAM GPU, matching the sibling conventions of `C:\Src\chandra-smoke` and `C:\Src\mangallm-try`, and verify end-to-end GPU inference on a real manga test page.

Purpose: Let the user interactively evaluate FLUX.3 Image Klein (4-bit GGUF via `stable-diffusion.cpp` with `--offload-to-cpu`) for manga text/SFX cleaning and art reconstruction on real pages without touching their existing ComfyUI install or the `Manga AI Studio` codebase.
Output: Complete standalone workspace in `C:\Src\flux3-klein-smoke\` (`setup.py`, `clean_core.py`, `clean_ui.py`, `start_ui.bat`, `smoke_test.py`, `README.md`), downloaded CUDA 12 `sd-cli.exe` + weights in `bin/` and `models/`, and verified GPU smoke-test artifacts in `out/`.
</objective>

<execution_context>
@$HOME/.zcode/gsd-core/workflows/execute-plan.md
@$HOME/.zcode/gsd-core/templates/summary.md
</execution_context>

<context>
@C:/Src/Manga AI Studio/AGENTS.md
@C:/Src/chandra-smoke/README.md
@C:/Src/mangallm-try/README.md

CRITICAL EXECUTION RULES:
1. Always invoke the pinned Python interpreter `C:\Users\Stella\.pyenv\pyenv-win\versions\3.14.2\python.exe` — NEVER bare `python` (which resolves to an unrelated hermes venv).
2. All deliverables live in `C:\Src\flux3-klein-smoke\` (a standalone directory OUTSIDE `C:\Src\Manga AI Studio`).
3. Do NOT modify, stage, or commit any files inside `C:\Src\Manga AI Studio` (there are unrelated uncommitted edits in `manga_ai_studio/gui/main_window.py` and `tests/test_gui_project.py` — leave them completely untouched). Do NOT create a git commit in `C:\Src\Manga AI Studio` for `C:\Src\flux3-klein-smoke\` work; the orchestrator handles `.planning/` commits separately.
4. Do NOT touch or upgrade `C:\Users\Stella\ComfyUI-Installs\ComfyUI\ComfyUI`.
5. Zero extra `pip install` packages required: use Python stdlib plus `Pillow` and `numpy` already present in the pinned 3.14.2 environment.
</context>

<tasks>

<task type="auto">
  <name>Task 1: Create standalone scaffold, idempotent setup.py, shared clean_core.py, and README.md</name>
  <files>
    C:/Src/flux3-klein-smoke/setup.py
    C:/Src/flux3-klein-smoke/clean_core.py
    C:/Src/flux3-klein-smoke/README.md
  </files>
  <action>
Create the directory `C:\Src\flux3-klein-smoke\` (along with `bin/`, `models/`, and `out/` subdirectories created on demand) and write three self-contained files using only Python stdlib + Pillow + numpy:

1. `C:/Src/flux3-klein-smoke/setup.py`:
   - Downloads and verifies all required runtime binaries and model weights idempotently using `urllib.request` with a custom `User-Agent`, streaming 4 MiB chunks to a `.part` temporary file and atomically renaming (`os.replace`) upon completion so partial downloads never masquerade as complete files. Print progress percentage, downloaded MB, and transfer rate every ~1 second.
   - Skip downloading any target file that already exists with size above a minimum sanity threshold unless `--force` is passed. Support `--check` (prints installed/missing status and sizes without downloading) and `--quant` accepting `q4` (default), `q5`, or `q8`.
   - Exact pinned URLs:
     - `sd.cpp` Windows CUDA 12 zip: `https://github.com/leejet/stable-diffusion.cpp/releases/download/master-1173-95bb623/sd-master-95bb623-bin-win-cuda12-x64.zip`
     - `cudart` Windows CUDA 12 zip: `https://github.com/leejet/stable-diffusion.cpp/releases/download/master-1173-95bb623/cudart-sd-bin-win-cu12-x64.zip`
     - Diffusion GGUF map from `https://huggingface.co/AtomicChat/FLUX-3-Image-Klein-GGUF/resolve/main/`:
       - `q4`: `FLUX-3-Image-Klein-AD-Q4_K.gguf`
       - `q5`: `FLUX-3-Image-Klein-AD-Q5_K.gguf`
       - `q8`: `FLUX-3-Image-Klein-Q8_0.gguf`
     - Text encoder: `https://huggingface.co/AtomicChat/FLUX-3-Image-Klein-GGUF/resolve/main/text_encoders/Qwen3-VL-4B-Instruct-AD-Q4_K.gguf` saved to `models/Qwen3-VL-4B-Instruct-AD-Q4_K.gguf`
     - VAE: `https://huggingface.co/AtomicChat/FLUX-3-Image-Klein-GGUF/resolve/main/vae/ae.safetensors` saved to `models/ae.safetensors`
   - Safe zip extraction into `bin/`: download zips into a temporary `_downloads/` folder (cleaned up after extraction unless `--keep-zips`), validate each zip member name against path traversal (`..` or drive/rooted paths), and extract all `.exe` and `.dll` files flat directly into `bin/` so Windows locates `cudart64_*.dll` and `cublas64_*.dll` right beside `sd-cli.exe`. Print the list of extracted executables/DLLs and run `bin/sd-cli.exe --version` (or `--help` fallback) as a final sanity check.

2. `C:/Src/flux3-klein-smoke/clean_core.py`:
   - Defines paths (`SMOKE_DIR`, `BIN_DIR`, `MODELS_DIR`, `OUT_DIR`, `DEFAULT_TEST_PAGES_DIR = r"C:\Src\chandra-smoke\test_pages"`), quant registry (`QUANT_FILES`), and default prompts keyed by `mask_hint` mode (`highlight`, `erase`, `none`):
     - `highlight` (default): blends bright magenta `(255, 0, 220)` at 45% opacity over masked pixels in the reference crop; default prompt instructs FLUX.3 Klein to remove all Japanese text, dialogue lettering, and sound effects inside the bright magenta highlighted region and seamlessly reconstruct the underlying manga linework, screentones, and background while keeping everything outside the highlighted region completely unchanged.
     - `erase`: fills masked pixels with solid magenta `(255, 0, 220)` in the reference crop; default prompt instructs FLUX.3 Klein to seamlessly inpaint and reconstruct the solid magenta masked region with matching manga linework, screentones, and shading while keeping unmasked areas identical.
     - `none`: passes the unmodified crop as `-r`; default prompt instructs FLUX.3 Klein to remove all Japanese text, speech bubble lettering, and sound effects in the panel crop and cleanly reconstruct underlying manga artwork while preserving character art and panel borders.
   - Implements `check_environment(quant="q4")` returning dict with binary path, model paths, missing list, and `ready: bool`, plus `list_installed_quants()`.
   - Implements `compute_padded_crop_box(img_w, img_h, mask_bbox, min_side, context_pad_ratio=0.55)` that centers a padded crop around the mask bounding box, ensures generous surrounding manga context (at least `max(96, int(max(bw, bh) * context_pad_ratio))` pixels per side when image allows), enforces minimum side up to `min(min_side, img_dim)`, and clamps cleanly within `(0, 0, img_w, img_h)`.
   - Implements `compute_infer_dimensions(crop_w, crop_h, max_side=768, multiple=16)` scaling down proportionally if `max(crop_w, crop_h) > max_side` (never upscaling small crops unnecessarily unless below 256px) and snapping width and height to multiples of `multiple` (16, minimum 256) so FLUX VAE/DiT latent dimensions are always valid.
   - Implements `VramMonitor` helper (background daemon thread polling `nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits` via `subprocess.run` every 0.25s, gracefully degrading to `None` if `nvidia-smi` is unavailable) returning peak VRAM in MiB.
   - Implements `build_sd_cli_command(...)` assembling list-form args (no `shell=True`): `sd-cli.exe --diffusion-model <diff> --vae <vae> --llm <llm> -r <ref_png> -p <prompt> -W <w> -H <h> --cfg-scale <cfg> --sampling-method euler --steps <steps> --offload-to-cpu -o <out_png> -v` plus `-s <seed>` when seed >= 0 and optional `extra_args`.
   - Implements `feather_composite(base_rgb, crop_after_rgb, full_mask_l, crop_box, dilate_px=6, feather_px=8)` using numpy/PIL (`MaxFilter` dilation + `GaussianBlur` feathering on the crop mask) to alpha-blend `crop_after_rgb` seamlessly back onto `base_rgb` strictly inside the dilated+feathered mask, guaranteeing pixels outside the mask remain bit-exact to the original page.
   - Implements `clean_masked_region(image, mask, *, prompt=None, mask_hint="highlight", steps=16, crop_size=768, cfg_scale=1.0, seed=-1, dilate_px=6, feather_px=8, quant="q4", extra_args=None, timeout_sec=600)` returning a `CleanResult` dataclass (`result_image`, `crop_before`, `crop_ref`, `crop_after`, `crop_box`, `infer_w`, `infer_h`, `elapsed_sec`, `peak_vram_mb`, `cmd`, `stdout_log`, `prompt_used`, `mask_hint`, `quant`). Uses a `tempfile.TemporaryDirectory` for `ref.png` and `out.png` and cleans it up automatically. Raises clear `FileNotFoundError` if `setup.py` has not been run, `ValueError` if mask is empty, and `RuntimeError` (including last 40 lines of `sd-cli` output) on non-zero exit.
   - Implements `make_comparison_strip(crop_before, crop_ref, crop_after, caption_text)` creating a clean dark-header labeled horizontal strip (`Original Crop | Reference Input | FLUX.3 Klein Output`) using PIL `ImageDraw`.

3. `C:/Src/flux3-klein-smoke/README.md`:
   - Follow `C:/Src/chandra-smoke/README.md` and `C:/Src/mangallm-try/README.md` style: clear title, hardware/VRAM profile (RTX 4070 Laptop 8 GB, AD-Q4_K 3.65 GB + Qwen3-VL-4B Q4_K 2.49 GB + VAE 336 MB, `--offload-to-cpu`), setup command using pinned Python, UI launch (`start_ui.bat` / `clean_ui.py`), CLI smoke test usage (`smoke_test.py`), disk footprint & reclaim section, and a `## Smoke test verdict & hard-won gotchas` section ready to be updated with real measured numbers in Task 3.
  </action>
  <verify>
    <automated>"C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe" -c "import sys; sys.path.insert(0, r'C:/Src/flux3-klein-smoke'); import setup, clean_core; from PIL import Image; img=Image.new('RGB',(1000,1400),(240,240,240)); m=Image.new('L',(1000,1400),0); m.paste(255,(300,400,500,600)); box=clean_core.compute_padded_crop_box(1000,1400,m.getbbox(),768); w,h=clean_core.compute_infer_dimensions(box[2]-box[0],box[3]-box[1],768); comp=clean_core.feather_composite(img, Image.new('RGB',(box[2]-box[0],box[3]-box[1]),(10,20,30)), m, box); assert comp.size==img.size and comp.getpixel((0,0))==(240,240,240) and comp.getpixel((400,500))==(10,20,30); print('OK', box, w, h, clean_core.check_environment()['ready'])"</automated>
  </verify>
  <done>
    `setup.py`, `clean_core.py`, and `README.md` exist in `C:\Src\flux3-klein-smoke\`, import cleanly under pinned Python 3.14.2, and unit sanity assertions for padded crop calculation, 16-aligned inference sizing, and feathered compositing (preserving pixels outside the mask) pass.
  </done>
</task>

<task type="auto">
  <name>Task 2: Build IOPaint-style brush-mask web UI (clean_ui.py + start_ui.bat)</name>
  <files>
    C:/Src/flux3-klein-smoke/clean_ui.py
    C:/Src/flux3-klein-smoke/start_ui.bat
  </files>
  <action>
Create a self-contained, zero-extra-dependency local web UI in `C:\Src\flux3-klein-smoke\clean_ui.py` and its Windows launcher `C:\Src\flux3-klein-smoke\start_ui.bat`:

1. `C:/Src/flux3-klein-smoke/clean_ui.py`:
   - Uses `http.server.ThreadingHTTPServer` bound by default to `127.0.0.1` port `7865` (CLI args: `--host`, `--port`, `--no-browser`, `--test-pages-dir` defaulting to `C:\Src\chandra-smoke\test_pages`). Automatically opens `http://127.0.0.1:<port>` in the default browser via `webbrowser.open` unless `--no-browser` is passed.
   - Uses a global `threading.Lock` (`INFERENCE_LOCK`) around `clean_core.clean_masked_region` so concurrent clicks return HTTP 409 JSON `{"error": "Inference already running"}` instead of OOMing the 8 GB GPU.
   - HTTP API routes:
     - `GET /`: serves the embedded single-page dark-mode HTML5/CSS/JS workspace.
     - `GET /api/status`: returns JSON `{ ready, missing, quants, default_quant, busy, test_pages_dir, prompts_by_hint }` from `clean_core`.
     - `GET /api/test-pages`: lists sorted image files (`.png`, `.jpg`, `.jpeg`, `.webp`) in `test_pages_dir`.
     - `GET /api/test-page/<filename>`: validates filename strictly via `os.path.basename` + path containment check inside `test_pages_dir` (400/404 on traversal or missing) and returns raw image bytes with appropriate MIME type.
     - `POST /api/clean`: reads JSON body (size cap 40 MiB) containing base64 data URLs or raw base64 for `image_b64` and `mask_b64`, plus `prompt`, `mask_hint` (`highlight`|`erase`|`none`), `steps` (clamped 4–40, default 16), `crop_size` (clamped 256–1280, default 768), `cfg_scale` (default 1.0), `seed` (default -1), `dilate_px` (default 6), `feather_px` (default 8), `quant` (default `q4`). Calls `clean_core.clean_masked_region`, encodes `result_image`, `crop_before`, and `crop_after` as PNG data URLs, and returns JSON with `elapsed_sec`, `peak_vram_mb`, `infer_w`, `infer_h`, `crop_box`, and `log_tail`. Returns HTTP 400/409/500 with structured `{error}` JSON on failure.
     - `POST /api/save`: accepts `{ image_b64, filename_stem }` and writes `<sanitized_stem>_cleaned_<YYYYMMDD_HHMMSS>.png` into `C:\Src\flux3-klein-smoke\out\`, returning `{ path, filename }`.
   - Embedded single-page dark-mode IOPaint-style HTML5 Canvas UI:
     - Top bar: status pill (green "Ready" or amber warning listing missing setup files), Open Image button (`<input type="file" accept="image/*">`), Quick-Load `<select>` populated from `/api/test-pages`, Zoom controls (`-`, `Fit`, `100%`, `+`), Undo Mask / Undo Result (`Ctrl+Z`), Clear Mask, Hold-to-Compare button (and holding `Space` temporarily shows original uncleaned image while inspecting result), Download PNG, and Save to `out/`.
     - Center interactive canvas stage (supports drag-and-drop image files onto the stage):
       - Stacked full-resolution offscreen canvases: `originalCanvas`, `workingCanvas` (starts equal to original, updated when user accepts/applies clean results), and `maskCanvas` (binary alpha mask rendered as 45% magenta overlay).
       - Smooth zoom (mouse wheel around cursor) and pan (middle-mouse drag or right-mouse drag or Pan tool), plus a live SVG/div circular brush cursor matching exact pixel diameter scaled by current zoom.
       - Brush (`B`) and Eraser (`E`) tools with smooth interpolated strokes (connected line segments so fast mouse drags never leave dotted gaps), brush size slider (`8`–`200` px) + `[` / `]` hotkeys, and 20-step mask undo history + image history stack so iterative multi-bubble cleaning on one page is effortless.
     - Right control panel (compact dark sidebar):
       - Editable Prompt textarea with 3 quick-fill preset chips (`Bubble Text`, `SFX over Art`, `Text + Border`) and auto-update option when switching Mask Hint mode.
       - Parameters: Mask Hint (`highlight` / `erase` / `none`), Max Crop Size (`512` / `768` / `1024`, default `768`), Steps (`8` / `12` / `16` / `20`, default `16`), Feather px (default `8`), Dilate px (default `6`), Seed (`-1` for random), Quant selector (populated from `/api/status`).
       - Primary **Clean Masked Area** button (disabled while busy, shows live elapsed seconds counter while running).
       - Result panel: displays `Elapsed`, `Peak VRAM`, `Infer WxH`, `Crop Box`, side-by-side thumbnail preview of `Crop Before` vs `Crop After`, checkbox `Auto-apply clean result & clear mask` (checked by default for fast IOPaint workflow, with `Ctrl+Z` reverting the clean step cleanly!), and collapsible `<details>` log viewer showing `sd-cli.exe` tail output.

2. `C:/Src/flux3-klein-smoke/start_ui.bat`:
   - Windows batch launcher invoking `"C:\Users\Stella\.pyenv\pyenv-win\versions\3.14.2\python.exe" "%~dp0clean_ui.py" %*` with `cd /d "%~dp0"` and `if errorlevel 1 pause` (matching `Manga AI Studio`'s `start.bat` convention).
  </action>
  <verify>
    <automated>"C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe" -c "import sys, threading, urllib.request, json; sys.path.insert(0, r'C:/Src/flux3-klein-smoke'); import clean_ui; srv = clean_ui.create_server('127.0.0.1', 0, test_pages_dir=r'C:/Src/chandra-smoke/test_pages'); port = srv.server_address[1]; t = threading.Thread(target=srv.serve_forever, daemon=True); t.start(); html = urllib.request.urlopen(f'http://127.0.0.1:{port}/').read().decode('utf-8'); status = json.loads(urllib.request.urlopen(f'http://127.0.0.1:{port}/api/status').read()); pages = json.loads(urllib.request.urlopen(f'http://127.0.0.1:{port}/api/test-pages').read()); srv.shutdown(); srv.server_close(); assert 'Clean Masked Area' in html and 'canvas' in html.lower(); assert 'quants' in status and len(pages['files']) > 0; print('UI OK:', port, len(pages['files']), 'test pages')"</automated>
  </verify>
  <done>
    `clean_ui.py` and `start_ui.bat` exist in `C:\Src\flux3-klein-smoke\`; an automated ephemeral-port server test confirms `GET /` serves the brush-mask HTML5 UI, `GET /api/status` returns valid JSON, and `GET /api/test-pages` enumerates the manga test pages from `C:\Src\chandra-smoke\test_pages\`.
  </done>
</task>

<task type="auto">
  <name>Task 3: Create smoke_test.py, run setup.py to fetch binaries & weights, and execute end-to-end GPU smoke test</name>
  <files>
    C:/Src/flux3-klein-smoke/smoke_test.py
    C:/Src/flux3-klein-smoke/README.md
    C:/Src/flux3-klein-smoke/clean_core.py
  </files>
  <action>
1. Create `C:/Src/flux3-klein-smoke/smoke_test.py` matching `C:\Src\chandra-smoke\smoke_test.py` and `C:\Src\mangallm-try\mangallm_run.py` conventions:
   - CLI interface using `argparse`:
     - Positional `images` (optional; if omitted, defaults to `C:\Src\chandra-smoke\test_pages\006.jpg` — or falls back to the first image in `test_pages` if missing).
     - `--mask <path>` (optional grayscale/RGBA mask PNG matching image size; non-zero = clean region).
     - `--box x0,y0,x1,y1` (optional pixel rectangle mask; also accepts normalized floats `0..1` if all four values are <= 1.0, e.g. `0.55,0.08,0.85,0.32`). If neither `--mask` nor `--box` is provided, creates a clear center-upper speech-bubble default box and prints the exact coordinates used.
     - `--prompt <str>`, `--mask-hint highlight|erase|none` (default `highlight`), `--compare-hints` (optional flag to run all three hint modes on the same crop and save separate outputs for direct A/B comparison), `--steps` (default `16`), `--crop-size` (default `768`), `--cfg-scale` (default `1.0`), `--seed` (default `42`), `--dilate` (default `6`), `--feather` (default `8`), `--quant` (default `q4`), `--out-dir` (default `C:\Src\flux3-klein-smoke\out`).
   - For each image (and hint mode): calls `clean_core.clean_masked_region(...)`, saves into `out/`:
     - `<stem>_<hint>.cleaned.png` (full-res composited page)
     - `<stem>_<hint>.crop_before.png`, `<stem>_<hint>.crop_ref.png`, `<stem>_<hint>.crop_after.png`
     - `<stem>_<hint>.compare.png` (labeled side-by-side strip via `clean_core.make_comparison_strip`)
     - `<stem>_<hint>.summary.json` (file, image_size, crop_box, infer_size, steps, cfg_scale, seed, mask_hint, quant, seconds, peak_vram_gb, out_cleaned, out_compare)
     - `<stem>_<hint>.sd.log` (full `sd-cli.exe` output)
   - Prints a concise per-run JSON summary and overall verdict line matching `chandra-smoke/smoke_test.py`.

2. Run `C:\Src\flux3-klein-smoke\setup.py` with the pinned Python interpreter (`C:\Users\Stella\.pyenv\pyenv-win\versions\3.14.2\python.exe C:/Src/flux3-klein-smoke/setup.py`) to download and extract the CUDA 12 `sd-cli.exe` + `cudart` DLLs (~1 GB) and the ungated FLUX.3 Klein AD-Q4_K + Qwen3-VL-4B AD-Q4_K + `ae.safetensors` weights (~6.5 GB).
   - After extraction, inspect `C:\Src\flux3-klein-smoke\bin\sd-cli.exe --help` to verify exact flag names (`--diffusion-model`, `--vae`, `--llm`, `-r`, `--offload-to-cpu`, `--diffusion-fa`, etc.). If `master-1173-95bb623` requires or benefits from any adjusted flag (for example `--diffusion-fa` or `--vae-tiling` on 8 GB VRAM), update `clean_core.py` accordingly before running the smoke test.

3. Execute a real end-to-end GPU smoke test on a manga test page from `C:\Src\chandra-smoke\test_pages\`:
   - First inspect the dimensions of `C:\Src\chandra-smoke\test_pages\006.jpg` (or `synth_manga.png` + `006.jpg`) and pick a real text/speech-bubble bounding box (you can visually read the image with the `Read` tool to choose exact coordinates covering a real manga speech bubble or SFX!).
   - Run `smoke_test.py` with the pinned Python interpreter on that manga page and verify:
     - Process exits 0 with no CUDA OOM or DLL error.
     - Peak VRAM stays within the RTX 4070 Laptop 8 GB envelope.
     - Output PNGs (`*.cleaned.png`, `*.compare.png`) exist, are valid RGB images, have changed pixels inside the mask, and have bit-identical pixels outside the feathered mask.
   - Visually inspect `out/*.compare.png` with the `Read` tool to confirm FLUX.3 Image Klein actually removed/cleaned the manga text and reconstructed coherent artwork rather than producing noise or blank output. (If `highlight` mode leaves magenta residue or under-cleans, also test `erase` or `none` mode and document the best working recipe!)

4. Update `C:/Src/flux3-klein-smoke/README.md` with the real observed verdict: exact model/binary versions, measured wall-clock seconds, peak VRAM (GB), crop/infer size, best `mask_hint` mode observed, output file paths, and any hard-won gotchas discovered during the live GPU run.

5. Confirm `git status` inside `C:\Src\Manga AI Studio` shows zero new modifications to any repo source files (only the pre-existing untouched dirty files remain untouched).
  </action>
  <verify>
    <automated>"C:/Users/Stella/.pyenv/pyenv-win/versions/3.14.2/python.exe" -c "import json, glob, os; from PIL import Image; assert os.path.isfile(r'C:/Src/flux3-klein-smoke/bin/sd-cli.exe'); assert os.path.isfile(r'C:/Src/flux3-klein-smoke/models/FLUX-3-Image-Klein-AD-Q4_K.gguf'); assert os.path.isfile(r'C:/Src/flux3-klein-smoke/models/Qwen3-VL-4B-Instruct-AD-Q4_K.gguf'); assert os.path.isfile(r'C:/Src/flux3-klein-smoke/models/ae.safetensors'); summaries = sorted(glob.glob(r'C:/Src/flux3-klein-smoke/out/*.summary.json')); assert summaries, 'No smoke test summary found'; data = json.load(open(summaries[-1], encoding='utf-8')); assert os.path.isfile(data['out_cleaned']) and os.path.isfile(data['out_compare']); im = Image.open(data['out_cleaned']); assert im.width > 100 and im.height > 100; print('SMOKE VERIFIED:', data['file'], 'time=', data['seconds'], 's peak_vram_gb=', data['peak_vram_gb'], 'infer=', data['infer_size'])"</automated>
  </verify>
  <done>
    `setup.py` downloaded and extracted `sd-cli.exe`, `cudart` DLLs, and all three model weights cleanly; `smoke_test.py` completed a real RTX 4070 Laptop 8 GB GPU inference run on a manga test page from `C:\Src\chandra-smoke\test_pages\` with verified cleaned output and side-by-side comparison PNG; and `README.md` documents the measured timings, peak VRAM, best hint mode, and gotchas.
  </done>
</task>

</tasks>

<threat_model>
## Trust Boundaries

| Boundary | Description |
|----------|-------------|
| Browser -> local HTTP UI (`clean_ui.py`) | Localhost-only HTTP requests carrying image/mask payloads and test-page filenames |
| Remote release/model URLs -> `setup.py` | Downloaded zip archives and GGUF/safetensors files from GitHub Releases and HuggingFace |
| `clean_core.py` -> `sd-cli.exe` subprocess | User-supplied prompt strings and file paths passed to native executable |

## STRIDE Threat Register

| Threat ID | Category | Component | Severity | Disposition | Mitigation Plan |
|-----------|----------|-----------|----------|-------------|-----------------|
| T-uvy-01 | Tampering | `setup.py` zip extraction | medium | mitigate | Validate every zip member against path traversal (`..`, absolute/drive paths) and only extract expected `.exe`/`.dll` filenames flat into `bin/` |
| T-uvy-02 | Information Disclosure | `clean_ui.py` `/api/test-page/<name>` | medium | mitigate | Bind HTTP server to `127.0.0.1` only; enforce `os.path.basename` + resolved parent containment inside `test_pages_dir` before reading any file |
| T-uvy-03 | Elevation of Privilege | `clean_core.py` `sd-cli.exe` invocation | medium | mitigate | Pass arguments exclusively as a Python list to `subprocess.Popen` (`shell=False`) so prompt text can never execute shell commands |
| T-uvy-04 | Denial of Service | `clean_ui.py` concurrent GPU runs / large POSTs | low | mitigate | Cap POST body size at 40 MiB and guard GPU inference with a non-blocking `threading.Lock` returning HTTP 409 when busy |
</threat_model>

<verification>
1. `setup.py --check` reports all binaries (`sd-cli.exe` + CUDA 12 DLLs) and weights (`FLUX-3-Image-Klein-AD-Q4_K.gguf`, `Qwen3-VL-4B-Instruct-AD-Q4_K.gguf`, `ae.safetensors`) present.
2. `clean_ui.py` starts on an ephemeral localhost port and serves `GET /`, `GET /api/status`, and `GET /api/test-pages` cleanly.
3. `smoke_test.py` executes real GPU inference on a manga page from `C:\Src\chandra-smoke\test_pages\` and writes verified `.cleaned.png`, `.compare.png`, `.summary.json`, and `.sd.log` into `C:\Src\flux3-klein-smoke\out\`.
4. `git status` in `C:\Src\Manga AI Studio` shows zero unintended edits or staged files.
</verification>

<success_criteria>
- `C:\Src\flux3-klein-smoke\` is a complete, runnable standalone workspace (`setup.py`, `clean_core.py`, `clean_ui.py`, `start_ui.bat`, `smoke_test.py`, `README.md`) with zero extra pip installs beyond pinned Python 3.14.2.
- End-to-end FLUX.3 Image Klein manga cleaning runs successfully on the RTX 4070 Laptop 8 GB GPU and visually verified comparison artifacts exist in `C:\Src\flux3-klein-smoke\out\`.
- `README.md` records actual measured timings, peak VRAM, optimal mask-hint mode, and any gotchas discovered during execution.
- `C:\Src\Manga AI Studio` source files and `C:\Users\Stella\ComfyUI-Installs` remain completely untouched.
</success_criteria>

<output>
After completion, create `C:/Src/Manga AI Studio/.planning/quick/261202-uvy-set-up-standalone-flux-2-klein-flux-3-kl/261202-uvy-SUMMARY.md`
</output>
