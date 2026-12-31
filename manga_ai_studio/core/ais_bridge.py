"""Bidirectional localhost HTTP bridge between Manga AI Studio and Advanced Inpainting Studio (AIS).

Uses only Python stdlib HTTP (``ThreadingHTTPServer`` + ``urllib.request``),
Pillow, and numpy — zero new third-party dependencies and no Qt imports.
"""
from __future__ import annotations

import base64
import gc
import hmac
import io
import json
import os
import secrets
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image

MAX_BRIDGE_POST_BYTES = 150 * 1024 * 1024  # 150 MiB cap for high-MP PNGs


def release_model_memory() -> dict[str, bool]:
    """Release loaded MAS OCR weights and free PyTorch CUDA allocator cache.

    Strictly checks ``sys.modules`` so neither ``panelcleaner.ocr.ocr_mangaocr``
    nor ``torch`` is eagerly imported when unused.
    """
    ocr_unloaded = False
    ocr_mod = sys.modules.get("panelcleaner.ocr.ocr_mangaocr")
    if ocr_mod is not None:
        manga_ocr_cls = getattr(ocr_mod, "MangaOcr", None)
        if manga_ocr_cls is not None and hasattr(manga_ocr_cls, "unload_model"):
            try:
                ocr_unloaded = bool(manga_ocr_cls.unload_model())
            except Exception:
                ocr_unloaded = False

    gc.collect()

    cuda_cleared = False
    torch_mod = sys.modules.get("torch")
    if torch_mod is not None:
        try:
            if torch_mod.cuda.is_available():
                torch_mod.cuda.empty_cache()
                if hasattr(torch_mod.cuda, "ipc_collect"):
                    torch_mod.cuda.ipc_collect()
                cuda_cleared = True
        except Exception:
            cuda_cleared = False

    return {
        "ocr_unloaded": ocr_unloaded,
        "cuda_cleared": cuda_cleared,
    }


def default_ais_dir() -> Path:
    """Return the default sibling Advanced Inpainting Studio repository path."""
    return Path(__file__).resolve().parents[3] / "flux3-klein-smoke"


def encode_rgb_to_png_data_url(rgb: np.ndarray, compress_level: int = 1) -> str:
    """Encode a contiguous ``(H, W, 3)`` uint8 RGB array to a PNG data URL."""
    if not isinstance(rgb, np.ndarray) or rgb.ndim != 3 or rgb.shape[2] != 3 or rgb.dtype != np.uint8:
        raise ValueError(
            f"Expected (H, W, 3) uint8 RGB array, got shape={getattr(rgb, 'shape', None)} "
            f"dtype={getattr(rgb, 'dtype', None)}"
        )
    im = Image.fromarray(np.ascontiguousarray(rgb), mode="RGB")
    buf = io.BytesIO()
    im.save(buf, format="PNG", compress_level=int(compress_level))
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{b64}"


def decode_png_b64_to_rgb(image_b64: str) -> np.ndarray:
    """Decode raw base64 or a ``data:image/...;base64,...`` string to ``(H, W, 3)`` uint8 RGB."""
    if not isinstance(image_b64, str) or not image_b64.strip():
        raise ValueError("Missing or empty base64 image payload.")
    raw = image_b64.strip()
    if "," in raw and raw.lower().startswith("data:"):
        raw = raw.split(",", 1)[1]
    try:
        img_bytes = base64.b64decode(raw, validate=False)
    except Exception as exc:
        raise ValueError(f"Invalid base64 image payload: {exc}") from exc
    try:
        with Image.open(io.BytesIO(img_bytes)) as im:
            rgb_im = im.convert("RGB")
            return np.ascontiguousarray(np.asarray(rgb_im, dtype=np.uint8))
    except Exception as exc:
        raise ValueError(f"Failed to decode image bytes: {exc}") from exc


def compute_changed_bbox(
    pre_rgb: np.ndarray, post_rgb: np.ndarray
) -> tuple[int, int, int, int] | None:
    """Return ``(x, y, w, h)`` of differing pixels between two ``(H, W, 3)`` arrays, or ``None``."""
    if pre_rgb.shape != post_rgb.shape:
        raise ValueError(f"Shape mismatch: {pre_rgb.shape} vs {post_rgb.shape}")
    diff = np.any(post_rgb != pre_rgb, axis=2)
    ys, xs = np.where(diff)
    if ys.size == 0:
        return None
    x1, x2 = int(xs.min()), int(xs.max())
    y1, y2 = int(ys.min()), int(ys.max())
    return x1, y1, x2 - x1 + 1, y2 - y1 + 1


class AisBridgeServer:
    """Ephemeral localhost ``ThreadingHTTPServer`` receiving images & unload pings from AIS."""

    def __init__(
        self,
        on_receive: Callable[[dict[str, Any]], tuple[int, dict[str, Any]]],
        on_unload: Callable[[], tuple[int, dict[str, Any]]],
    ) -> None:
        self._on_receive = on_receive
        self._on_unload = on_unload
        self._lock = threading.Lock()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.token: str = ""

    @property
    def is_running(self) -> bool:
        return self._server is not None and self._thread is not None and self._thread.is_alive()

    @property
    def port(self) -> int:
        if self._server is None:
            raise RuntimeError("AisBridgeServer is not running.")
        return int(self._server.server_address[1])

    @property
    def callback_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/api/bridge/receive"

    @property
    def unload_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/api/bridge/unload"

    def start(self) -> None:
        with self._lock:
            if self._server is not None:
                return
            self.token = secrets.token_urlsafe(24)
            bridge = self

            class _BridgeHandler(BaseHTTPRequestHandler):
                def log_message(self, format: str, *args: Any) -> None:
                    pass

                def _send_json(self, status: int, payload: dict[str, Any]) -> None:
                    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                    self.send_response(int(status))
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(body)

                def _check_token(self) -> bool:
                    provided = self.headers.get("X-Bridge-Token") or ""
                    if not provided or not hmac.compare_digest(provided, bridge.token):
                        # Drain unread request body on Windows loopback so closing
                        # the socket does not emit TCP RST (WinError 10053) before
                        # the client reads the 401 response.
                        length_hdr = self.headers.get("Content-Length") or ""
                        if length_hdr.isdigit():
                            to_drain = int(length_hdr)
                            if 0 < to_drain <= MAX_BRIDGE_POST_BYTES:
                                try:
                                    self.rfile.read(to_drain)
                                except Exception:
                                    pass
                        self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid or missing X-Bridge-Token."})
                        return False
                    return True

                def _read_json_body(self, optional: bool = False) -> dict[str, Any]:
                    length_hdr = self.headers.get("Content-Length")
                    if not length_hdr or length_hdr == "0":
                        if optional:
                            return {}
                        raise ValueError("Missing or empty Content-Length header.")
                    if not length_hdr.isdigit():
                        raise ValueError("Invalid Content-Length header.")
                    length = int(length_hdr)
                    if length > MAX_BRIDGE_POST_BYTES:
                        raise OverflowError(
                            f"Request body exceeds {MAX_BRIDGE_POST_BYTES // (1024 * 1024)} MiB limit."
                        )
                    raw = self.rfile.read(length)
                    try:
                        obj = json.loads(raw.decode("utf-8"))
                    except Exception as exc:
                        raise ValueError(f"Invalid JSON payload: {exc}") from exc
                    if not isinstance(obj, dict):
                        raise ValueError("JSON body must be an object.")
                    return obj

                def do_POST(self) -> None:
                    path = urllib.parse.urlsplit(self.path).path
                    if path not in ("/api/bridge/receive", "/api/bridge/unload"):
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown route: {path}"})
                        return
                    if not self._check_token():
                        return

                    if path == "/api/bridge/unload":
                        try:
                            self._read_json_body(optional=True)
                        except OverflowError as exc:
                            self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": str(exc)})
                            return
                        except ValueError as exc:
                            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                            return
                        try:
                            status, payload = bridge._on_unload()
                        except Exception as exc:
                            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
                            return
                        self._send_json(status, payload)
                        return

                    # /api/bridge/receive
                    try:
                        body = self._read_json_body(optional=False)
                        rgb = decode_png_b64_to_rgb(body.get("image_b64", ""))
                    except OverflowError as exc:
                        self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": str(exc)})
                        return
                    except ValueError as exc:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                        return

                    req_data = {
                        "session_id": body.get("session_id"),
                        "page_path": body.get("page_path"),
                        "image_rgb": rgb,
                    }
                    try:
                        status, payload = bridge._on_receive(req_data)
                    except Exception as exc:
                        self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
                        return
                    self._send_json(status, payload)

            self._server = ThreadingHTTPServer(("127.0.0.1", 0), _BridgeHandler)
            self._server.daemon_threads = True
            self._thread = threading.Thread(
                target=self._server.serve_forever,
                name="mas-ais-bridge",
                daemon=True,
            )
            self._thread.start()

    def stop(self) -> None:
        with self._lock:
            srv = self._server
            thr = self._thread
            self._server = None
            self._thread = None
        if srv is not None:
            try:
                srv.shutdown()
            except Exception:
                pass
            try:
                srv.server_close()
            except Exception:
                pass
        if thr is not None and thr.is_alive():
            thr.join(timeout=2.0)


def probe_ais_status(base_url: str, timeout: float = 1.5) -> dict[str, Any] | None:
    """Probe ``GET {base_url}/api/status``; return parsed JSON dict or ``None`` if unreachable."""
    url = f"{base_url.rstrip('/')}/api/status"
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            raw = resp.read()
            data = json.loads(raw.decode("utf-8")) if raw else {}
            return data if isinstance(data, dict) else None
    except Exception:
        return None


def ensure_ais_running(
    ais_dir: Path,
    port: int = 7865,
    timeout: float = 10.0,
) -> dict[str, Any]:
    """Ensure AIS is responding on ``127.0.0.1:<port>``, auto-launching ``clean_ui.py`` if needed."""
    base_url = f"http://127.0.0.1:{int(port)}"
    status = probe_ais_status(base_url, timeout=1.5)
    if status is not None:
        return status

    ais_path = Path(ais_dir)
    script_path = ais_path / "clean_ui.py"
    if not script_path.is_file():
        raise FileNotFoundError(
            f"Advanced Inpainting Studio not found at {script_path}. "
            "Verify the AIS repository exists or set 'aisDir' in settings."
        )

    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    subprocess.Popen(
        [sys.executable, str(script_path), "--port", str(int(port)), "--no-browser"],
        cwd=str(ais_path),
        creationflags=creationflags,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    deadline = time.monotonic() + float(timeout)
    while time.monotonic() < deadline:
        time.sleep(0.25)
        status = probe_ais_status(base_url, timeout=1.0)
        if status is not None:
            return status

    raise TimeoutError(
        f"Timed out after {timeout:.1f}s waiting for AIS to start on {base_url}."
    )


def post_image_to_ais(
    base_url: str,
    *,
    session_id: str,
    page_path: str,
    page_name: str,
    callback_url: str,
    unload_url: str,
    token: str,
    image_b64: str,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Push a page image and bridge session metadata to ``POST {base_url}/api/bridge/load``."""
    url = f"{base_url.rstrip('/')}/api/bridge/load"
    payload = json.dumps(
        {
            "session_id": session_id,
            "page_path": page_path,
            "page_name": page_name,
            "callback_url": callback_url,
            "unload_url": unload_url,
            "token": token,
            "image_b64": image_b64,
        },
        ensure_ascii=False,
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            return json.loads(raw.decode("utf-8")) if raw else {}
    except urllib.error.HTTPError as exc:
        err_msg = f"AIS returned HTTP {exc.code}"
        try:
            raw = exc.read()
            obj = json.loads(raw.decode("utf-8")) if raw else {}
            if isinstance(obj, dict) and obj.get("error"):
                err_msg = str(obj["error"])
        except Exception:
            pass
        raise RuntimeError(err_msg) from exc


def request_ais_unload(base_url: str, timeout: float = 0.5) -> bool:
    """Send a best-effort fail-silent ``POST {base_url}/api/unload`` to AIS."""
    url = f"{base_url.rstrip('/')}/api/unload"
    req = urllib.request.Request(
        url,
        data=b"{}",
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False
