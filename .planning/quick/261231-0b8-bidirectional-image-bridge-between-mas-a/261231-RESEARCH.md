# Quick Task 261231-0b8 Research: MAS ↔ AIS Bidirectional Image Bridge & Coordinated VRAM/RAM Unloading

**Date:** 2026-12-31
**Scope:** Manga AI Studio (`C:\Src\Manga AI Studio`, PySide6 desktop app) ↔ AIS (`C:\Src\flux3-klein-smoke`, localhost `ThreadingHTTPServer` web UI `clean_ui.py` at `127.0.0.1:7865`).
**Pinned Python (both apps):** `C:\Users\Stella\.pyenv\pyenv-win\versions\3.14.2\python.exe` (`torch 2.10.0+cu130`, `PIL`, `numpy`, `cv2`).

---

## 1. MAS VRAM/RAM Inventory & Unloading

### Current Model Holders
| Component | File / Symbol | Lifecycle | Approx. Footprint | Existing Unload? |
|---|---|---|---|---|
| **Comic Text Detector** | `manga_ai_studio/adapters/torch_impl.py:50` (`TorchCTDModel`) | Instantiated fresh per worker run (`main_window.py:6562`, `batch_runner.py:445,533`); never cached on `MainWindow`. | ~80–100 MB weights; ~300–600 MB VRAM peak | **None.** PyTorch CUDA caching allocator retains freed blocks indefinitely (`empty_cache` has **0** calls across `manga_ai_studio/` and `panelcleaner/`). |
| **LaMa Inpainter** | `manga_ai_studio/adapters/torch_impl.py:171` (`TorchLamaModel` → `SimpleLama`) | Instantiated fresh per worker run (`main_window.py:7356`, `batch_runner.py:488,538`); never cached on `MainWindow`. | ~200 MB weights; ~0.8–2.0 GB VRAM peak | **None.** Same PyTorch CUDA allocator retention. |
| **Manga-OCR** | `manga_ai_studio/adapters/torch_impl.py:288` (`TorchOCRModel`) → **`panelcleaner/ocr/ocr_mangaocr.py:24` (`MangaOcr` singleton)** | **Permanent process-wide singleton** (`MangaOcr._instance._model = MangaOcrModel(...)`, `kha-white/manga-ocr-base`). | ~450 MB weights; ~1.0–1.5 GB VRAM + RAM | **None.** Once OCR runs once, it stays resident until MAS exits. |
| **ONNX backends** | `manga_ai_studio/adapters/onnx_impl.py` | Stubs only (`NotImplementedError`). | 0 | N/A |
| **Non-model RAM** | `ImageFile.current_image` (`image_file.py:81`), `HistoryManager(limit=20)` (`history_manager.py`) | User page state & undo patches. | Varies by open pages | **Do not drop** (user data). |

### Clean Unload + Lazy Reload Strategy for MAS
1. **Add `MangaOcr.unload_model(cls)`** in `panelcleaner/ocr/ocr_mangaocr.py`:
   - Sets `cls._instance._model = None` (keeping `cls._instance` and `_init_args` intact).
   - **Zero reload breakage:** `MangaOcr.initialize_model()` (`ocr_mangaocr.py:45`) and `__call__()` already check `if self._model is None:` and transparently re-instantiate `MangaOcrModel` on the next OCR / OCR-Grab worker run.
2. **Add a shared helper** (e.g., `manga_ai_studio/adapters/memory.py:release_model_memory()`):
   - **Guard:** Callers in `MainWindow` must check `if self._op_running:` before invoking (never tear down weights while a `QThreadPool` worker is mid-inference).
   - If `"panelcleaner.ocr.ocr_mangaocr"` is in `sys.modules`, call `MangaOcr.unload_model()`.
   - Run `gc.collect()` (releases any lingering `TorchCTDModel` / `TorchLamaModel` refs, including `WorkerSignals.finished` tuple args).
   - If `"torch"` is in `sys.modules` (**never** eagerly import `torch` if unused) and `torch.cuda.is_available()`, call `torch.cuda.empty_cache()` and `torch.cuda.ipc_collect()`.
3. **Where to call it:**
   - Automatically right before **Send to AIS** (frees OCR singleton + all reserved CUDA allocator blocks so `sd-cli.exe` gets maximum VRAM headroom).
   - Optionally also after detection/inpaint/batch worker cleanup (`finally:` block) or via a manual menu/status action if desired.
   - *Note:* PyTorch's base CUDA driver context (~200–350 MB VRAM) persists per process once initialized; `empty_cache()` releases all model weights and allocator caches, which is what prevents OOM with `sd-cli.exe`.

---

## 2. AIS VRAM/RAM Inventory & Unloading

### Current Model & Memory Holders (`C:\Src\flux3-klein-smoke`)
| Component | File / Symbol | Lifecycle | Approx. Footprint | Existing Unload? |
|---|---|---|---|---|
| **`sd-cli.exe` (FLUX.3 Klein Q4_K + Qwen3-VL-4B + VAE)** | `clean_core.py` (`subprocess.Popen`) | Short-lived subprocess per Clean / Sprite call (under `INFERENCE_LOCK`). | ~6.5 GB models / ~8–11 GB peak VRAM+RAM | **Automatic:** OS reclaims 100% on process exit. |
| **`realesrgan-ncnn-vulkan.exe`** | `clean_core.py:782` (`subprocess.run`) | Short-lived subprocess per upscale. | Transient | **Automatic** on exit. |
| **PCT-Net Harmonizer** | `pctnet_refiner.py:41` (`_MODEL_CACHE`) | Process-wide dict holding `PCTNet_ViT` (19 MB) / `PCTNet_CNN` (8.8 MB) on CUDA FP32 (`device="auto"`). | ~300–600 MB VRAM (weights + PyTorch CUDA runtime) | **Yes:** `pctnet_refiner.unload_pctnet()` (`pctnet_refiner.py:108`) clears `_MODEL_CACHE` + `torch.cuda.empty_cache()`. Add `gc.collect()` before `empty_cache()` for deterministic release. |
| **Layer Artifacts** | `clean_ui.py:42` (`LAYERS_CACHE`, `MAX_LAYERS = 10`) | Crop-sized `PIL.Image`s (`base_crop`, `crop_after_raw`, `crop_mask`, `strips`) + `remix_cache` float32 arrays. | ~50–300 MB host RAM | LRU eviction past 10 only; no explicit clear endpoint. |

### Clean Unload Strategy for AIS
- Add `POST /api/unload` in `clean_ui.py` (accepting optional `{"clear_layers": true|false}`):
  1. Return `409 Conflict` if `INFERENCE_LOCK.locked()` or `REMIX_LOCK.locked()`.
  2. If `"pctnet_refiner"` is in `sys.modules`, call `pctnet_refiner.unload_pctnet()`.
  3. If `clear_layers` is true, clear `LAYERS_CACHE` (under `REMIX_LOCK`).
  4. Run `gc.collect()` (and `torch.cuda.empty_cache()` if `"torch"` in `sys.modules`).
- Call this automatically at the end of AIS's **Send to MAS** handler (`clear_layers=True` or configurable) so VRAM/RAM is released before MAS resumes LaMa/CTD/OCR.

---

## 3. Bidirectional Image Transfer & UX

### IPC Comparison
| Option | Pros | Cons | Verdict |
|---|---|---|---|
| **A. Localhost HTTP on both sides** (`ThreadingHTTPServer` + `urllib.request`, stdlib only) | Zero new deps; works cleanly on Windows + Linux; handles image bytes + session metadata + busy (`409`) + VRAM unload in one protocol; **no CORS issues** (browser talks only to AIS `127.0.0.1:7865`, AIS server talks to MAS `127.0.0.1:<port>`). | Needs a tiny daemon HTTP server in MAS. | **Recommended** |
| **B. Watched folder + HTTP ping** | Avoids large HTTP bodies. | Still needs HTTP for status/unload/metadata; adds temp-file cleanup & Windows partial-write races; AIS already handles 150 MiB PNG POSTs cleanly (`/api/save`, `/api/clean`). | Unnecessary complexity |

### Recommended Protocol & UX Flow

1. **MAS Bridge Server (`manga_ai_studio/core/ais_bridge.py` + thin `MainWindow` wiring):**
   - **Lazy-start on first "Send to AIS"** (never started in `MainWindow.__init__` — zero startup cost and zero socket/thread leaks in the 1702 headless pytest tests).
   - Binds `127.0.0.1:0` (OS-assigned ephemeral port — zero port collisions across multiple MAS instances or `pytest -n 2`).
   - Generates a per-session random token (`secrets.token_urlsafe(24)`) required in `X-Bridge-Token` header on `POST /api/bridge/receive`.
   - Daemon `threading.Thread` runs `serve_forever()`; `MainWindow.closeEvent` calls `shutdown()` + `server_close()` if started.
   - Incoming image decoded on HTTP thread to `(H, W, 3)` uint8 RGB numpy array and marshaled to the Qt GUI thread via a `QObject` `Signal(object)` (or synchronous `threading.Event` wait so the HTTP response reflects exact MAS acceptance / `409 Conflict` / error!).

2. **MAS → AIS ("Send to AIS" action in MAS — e.g. Edit section / Tools or File menu, gated off when `_op_running` or no page open):**
   - Step 1: Call `release_model_memory()` in MAS (unloads `MangaOcr` + `gc.collect()` + `torch.cuda.empty_cache()`).
   - Step 2: Grab the **current working composite** via `self.canvas.get_image_numpy()` (NOT raw disk path, so prior MAS inpaint/curves/color-brush edits carry over) and encode to PNG bytes.
   - Step 3: Probe `GET http://127.0.0.1:7865/api/status` (timeout ~1.5 s).
     - If unreachable: auto-launch `[sys.executable, str(ais_dir / "clean_ui.py"), "--port", str(port), "--no-browser"]` with `cwd=str(ais_dir)` and `creationflags=subprocess.CREATE_NO_WINDOW` (Windows), then poll `/api/status` up to ~10 s.
     - Run network/auto-start on a `Worker` thread so MAS's GUI never freezes!
   - Step 4: `POST http://127.0.0.1:7865/api/bridge/load` with:
     - `session_id`, `page_path` (resolved canonical string), `page_stem`, `mas_callback_url` (`http://127.0.0.1:<ephemeral>/api/bridge/receive`), `mas_token`, `image_b64` (PNG).
   - Step 5: AIS stores the active bridge session in memory (`BRIDGE_STATE`, incrementing `seq`).
     - If an AIS browser tab is already open and heartbeating (`GET /api/bridge/state` every ~1.5–2 s when visible), it detects the new `seq`, fetches `GET /api/bridge/image/<session_id>`, and calls existing `loadBlob(blob, stem)` automatically (no duplicate tab!).
     - If no tab has heartbeated recently (e.g. >4 s), MAS opens `http://127.0.0.1:7865/?bridge=<session_id>` via `webbrowser.open(...)`; AIS's `init()` checks `?bridge=` / `/api/bridge/state` and loads it immediately.

3. **AIS → MAS ("Send to MAS" button in AIS header beside `Save to out/`):**
   - Visible/enabled whenever a MAS bridge session is active (`hasImage && bridgeSession`).
   - Browser POSTs `workCanvas.toDataURL("image/png")` + `session_id` to AIS `POST /api/bridge/send-back`.
   - AIS server forwards PNG + `session_id` + `page_path` to `mas_callback_url` with `X-Bridge-Token`.
   - On `200 OK` from MAS: AIS calls its unload routine (`unload_pctnet()` + `LAYERS_CACHE.clear()` + `gc.collect()`), returns `{ok: true, unloaded: true}` to browser, and shows a confirmation toast.

4. **Applying the Returned Image in MAS (`MainWindow._on_ais_image_received`):**
   - Exact MAS image-mutation contract (mirroring `_on_inpaint_finished` at `main_window.py:7856-7924` & `_on_color_brush_committed` at `main_window.py:2642-2670`):
     1. Reject (`409 Conflict`) if `self._op_running` is True.
     2. **Page identity check:** Match `page_path` against `self.file_table.current_path()`.
        - If user switched pages in MAS while editing in AIS: look up `page_path` in `self.image_files`. If found, either auto-switch to that page (so `HistoryManager` records undo on the right page) or prompt; if not in the current project/folder, return `404`/`409` with a clear message so AIS does not discard the user's edit.
     3. Validate shape `(H, W, 3)` uint8. Compute minimal changed-pixel bounding box against `pre_img = self.canvas.get_image_numpy()` (`diff = np.any(result_rgb != pre_img, axis=2)`). If unchanged, show status note and return `200`.
     4. Capture `pre_patch = pre_img[y:y+h, x:x+w].copy()` (detached copy).
     5. Call `self.canvas.set_image_from_numpy(result_rgb, bbox=(x, y, w, h))` — automatically preserves `self.canvas._original_image_numpy` (D-14 capture-if-None contract, keeping `Show Original (P)` and Restore Brush intact).
     6. Persist `self.image_files[idx].current_image = self.canvas.get_image_numpy()` (guarantees `.mas` save & page-switch persistence).
     7. Call `self._set_session_dirty()` and `self._refresh_action_states()`.
     8. Call `self.history.push_image_action(x, y, pre_patch)` (full `Ctrl+Z` / `Ctrl+Y` undo/redo).
     9. Leave MAS text boxes untouched; optionally raise/activate the MAS window (`self.raise_()`, `self.activateWindow()`).

---

## 4. Constraints, Gotchas & Risks

1. **AIS (`C:\Src\flux3-klein-smoke`) is NOT a git repository:**
   - No VCS rollback if an edit breaks `clean_ui.py` (3754 lines). Take a pre-edit backup (or keep changes strictly additive and small) and verify with:
     - `python -m py_compile clean_ui.py pctnet_refiner.py`
     - `node --check` on the extracted inline `<script>` block
     - `test_tone_reference.py` (12/12) and `test_color_shadow.py` (9/9)
   - Bump `UI_VERSION` and `PAGE_UI_VERSION` in `clean_ui.py` so any already-open stale browser tab warns to refresh (`F5`).
2. **Strict image-viewing constraint:** Never open or view any real manga/doujin images in `out/` or user folders; use synthetic numpy/PIL images in all bridge tests.
3. **MAS Headless Test Suite (`pytest -n 2 --dist loadfile`, `QT_QPA_PLATFORM=offscreen`):**
   - Lazy-starting MAS's HTTP server guarantees the 1702 existing tests never spawn threads or bind sockets.
   - New bridge tests should test both sides with real loopback `ThreadingHTTPServer`s bound to `127.0.0.1:0` (ephemeral ports) and mocked `webbrowser.open` / `subprocess.Popen`.
4. **AIS Path & Port Discovery:**
   - Default AIS directory: sibling `Path(mas_repo_root).parent / "flux3-klein-smoke"` (resolves to `C:\Src\flux3-klein-smoke` without hardcoding `C:\Src\`), overridable via `QSettings` (`aisBridgeDir`, `aisBridgePort`, default port `7865`).
5. **Race Conditions to Guard:**
   - MAS `_op_running`: disable "Send to AIS" while busy; return `409` on `/api/bridge/receive` while busy.
   - AIS `INFERENCE_LOCK` / `REMIX_LOCK`: return `409` on `/api/bridge/load` and `/api/unload` while busy.
   - Cross-thread Qt safety: HTTP handler thread must never touch `QWidget`/`EditorCanvas` directly; dispatch via Qt signal + `threading.Event` (with timeout) so HTTP returns the true outcome to AIS.
   - Image dimension mismatch: if the page was cropped/resized in MAS while open in AIS, reject with `409` (or handle full-frame replacement explicitly) rather than crashing `bbox` slice.

---

## 5. Design Choices Worth Confirming Before Planning

1. **MAS UI placement:** Put **"Send to AIS"** in the right-side **Edit** section (alongside Curves/Crop/Denoise/Sharpen) + **File** or **Edit** menu (with optional shortcut)?
2. **Page-mismatch behavior:** If the user switches pages in MAS while cleaning in AIS and clicks "Send to MAS", should MAS **auto-switch back to the originating page** and apply with full undo (recommended), or prompt before switching?
3. **AIS lifecycle on MAS exit:** If MAS auto-started AIS (`clean_ui.py`), should AIS **stay running** when MAS closes (recommended — avoids losing unsaved browser canvas work) or shut down with MAS?
4. **AIS `LAYERS_CACHE` on Send-to-MAS:** Clear `LAYERS_CACHE` immediately when sending back to MAS (frees ~50–300 MB RAM right away), or only unload `pctnet_refiner` VRAM and keep layers cached until a new page is loaded?
