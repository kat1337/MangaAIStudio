"""Headless unit and GUI tests for the MAS <-> AIS bidirectional image bridge (quick-261231-0b8).

All tests use synthetic numpy/PIL images, ephemeral loopback ports (127.0.0.1:0),
and mocked browser/subprocess launches so they run cleanly under
``QT_QPA_PLATFORM=offscreen``.
"""
from __future__ import annotations

import json
import sys
import threading
import types
import urllib.error
import urllib.request
from typing import Any

import numpy as np
import pytest
from PIL import Image as PILImage

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from manga_ai_studio.config.profile_manager import ProfileManager  # noqa: E402
from manga_ai_studio.core import ais_bridge  # noqa: E402
from manga_ai_studio.gui.main_window import MainWindow  # noqa: E402


# ---------------------------------------------------------------- helpers


def _http_post_json(
    url: str,
    payload: dict[str, Any] | None = None,
    token: str | None = None,
) -> tuple[int, dict[str, Any]]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else b"{}"
    headers = {"Content-Type": "application/json"}
    if token is not None:
        headers["X-Bridge-Token"] = token
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10.0) as resp:
            raw = resp.read()
            return resp.status, json.loads(raw.decode("utf-8")) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            body = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            body = {}
        return exc.code, body


def _post_in_thread(
    url: str,
    payload: dict[str, Any] | None = None,
    token: str | None = None,
) -> tuple[threading.Thread, dict[str, Any]]:
    out: dict[str, Any] = {}

    def _run() -> None:
        status, body = _http_post_json(url, payload=payload, token=token)
        out["status"] = status
        out["body"] = body

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return t, out


def _window_with_pages(
    qtbot,
    tmp_path,
    colors: list[tuple[int, int, int]],
    size: tuple[int, int] = (48, 36),
) -> MainWindow:
    folder = tmp_path / "chapter"
    folder.mkdir(parents=True, exist_ok=True)
    for i, color in enumerate(colors, start=1):
        PILImage.new("RGB", size, color=color).save(folder / f"page_{i:02d}.png")
    pm = ProfileManager(tmp_path / "config")
    window = MainWindow(pm)
    qtbot.addWidget(window)
    window._load_folder(folder)
    QApplication.processEvents()
    return window


# ===========================================================================
# Unit tests: memory unloading & bridge server
# ===========================================================================


def test_manga_ocr_unload_model_clears_and_reloads(monkeypatch) -> None:
    import panelcleaner.ocr.ocr_mangaocr as ocr_mod

    created_calls: list[tuple[tuple, dict]] = []

    class _FakeModel:
        def __init__(self, *args, **kwargs) -> None:
            created_calls.append((args, kwargs))

        def __call__(self, img) -> str:
            return "ok"

    monkeypatch.setattr(ocr_mod, "MangaOcrModel", _FakeModel)
    monkeypatch.setattr(ocr_mod.MangaOcr, "_instance", None)
    monkeypatch.setattr(ocr_mod.MangaOcr, "_model", None)

    inst = ocr_mod.MangaOcr("fake_path", force_cpu=True)
    m1 = inst.initialize_model()
    assert isinstance(m1, _FakeModel)
    assert len(created_calls) == 1
    assert created_calls[0] == (("fake_path",), {"force_cpu": True})

    # First unload clears _model and returns True; second returns False.
    assert ocr_mod.MangaOcr.unload_model() is True
    assert inst._model is None
    assert ocr_mod.MangaOcr._instance is inst
    assert ocr_mod.MangaOcr.unload_model() is False

    # Lazy reload re-instantiates with preserved _init_args.
    m2 = inst.initialize_model()
    assert isinstance(m2, _FakeModel)
    assert m2 is not m1
    assert len(created_calls) == 2
    assert created_calls[1] == (("fake_path",), {"force_cpu": True})


def test_release_model_memory_unloads_ocr_and_clears_cuda_without_eager_torch_import(
    monkeypatch,
) -> None:
    # 1) When torch and ocr_mangaocr are absent from sys.modules, neither is imported.
    monkeypatch.delitem(sys.modules, "torch", raising=False)
    monkeypatch.delitem(sys.modules, "panelcleaner.ocr.ocr_mangaocr", raising=False)

    res_empty = ais_bridge.release_model_memory()
    assert res_empty == {"ocr_unloaded": False, "cuda_cleared": False}
    assert "torch" not in sys.modules
    assert "panelcleaner.ocr.ocr_mangaocr" not in sys.modules

    # 2) When present in sys.modules, both hooks are invoked.
    calls: list[str] = []

    fake_ocr = types.ModuleType("panelcleaner.ocr.ocr_mangaocr")

    class _FakeMangaOcr:
        @classmethod
        def unload_model(cls) -> bool:
            calls.append("ocr")
            return True

    fake_ocr.MangaOcr = _FakeMangaOcr  # type: ignore[attr-defined]

    fake_cuda = types.SimpleNamespace(
        is_available=lambda: True,
        empty_cache=lambda: calls.append("empty_cache"),
        ipc_collect=lambda: calls.append("ipc_collect"),
    )
    fake_torch = types.ModuleType("torch")
    fake_torch.cuda = fake_cuda  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "panelcleaner.ocr.ocr_mangaocr", fake_ocr)
    monkeypatch.setitem(sys.modules, "torch", fake_torch)

    res = ais_bridge.release_model_memory()
    assert res == {"ocr_unloaded": True, "cuda_cleared": True}
    assert calls == ["ocr", "empty_cache", "ipc_collect"]


def test_bridge_server_start_stop_and_token_auth() -> None:
    received: list[dict[str, Any]] = []
    unloaded: list[bool] = []

    def _on_receive(req: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        received.append(req)
        return 200, {"ok": True, "shape": list(req["image_rgb"].shape)}

    def _on_unload() -> tuple[int, dict[str, Any]]:
        unloaded.append(True)
        return 200, {"ok": True, "unloaded": True}

    srv = ais_bridge.AisBridgeServer(on_receive=_on_receive, on_unload=_on_unload)
    srv.start()
    try:
        assert srv.is_running
        assert srv.port > 0

        arr = np.full((12, 16, 3), 77, dtype=np.uint8)
        b64_url = ais_bridge.encode_rgb_to_png_data_url(arr)

        # Missing or wrong token -> 401 on both endpoints
        s1, _ = _http_post_json(srv.callback_url, {"session_id": "s", "image_b64": b64_url})
        s2, _ = _http_post_json(srv.callback_url, {"session_id": "s", "image_b64": b64_url}, token="wrong")
        s3, _ = _http_post_json(srv.unload_url, {})
        s4, _ = _http_post_json(srv.unload_url, {}, token="wrong")
        assert (s1, s2, s3, s4) == (401, 401, 401, 401)
        assert received == []
        assert unloaded == []

        # Valid token dispatches cleanly
        s_ok, b_ok = _http_post_json(
            srv.callback_url,
            {"session_id": "s1", "page_path": "C:/p.png", "image_b64": b64_url},
            token=srv.token,
        )
        assert s_ok == 200
        assert b_ok == {"ok": True, "shape": [12, 16, 3]}
        assert len(received) == 1
        assert np.array_equal(received[0]["image_rgb"], arr)

        su_ok, bu_ok = _http_post_json(srv.unload_url, {}, token=srv.token)
        assert su_ok == 200
        assert bu_ok == {"ok": True, "unloaded": True}
        assert len(unloaded) == 1
    finally:
        srv.stop()

    assert not srv.is_running


# ===========================================================================
# GUI integration tests
# ===========================================================================


@pytest.mark.gui
def test_send_to_ais_action_gating_and_lazy_server(qtbot, tmp_path) -> None:
    pm = ProfileManager(tmp_path / "cfg")
    window = MainWindow(pm)
    qtbot.addWidget(window)

    assert not window.action_send_to_ais.isEnabled()
    assert window._ais_bridge_server is None
    assert window._ais_bridge_used is False

    loaded = _window_with_pages(qtbot, tmp_path, [(30, 60, 90)])
    assert loaded.action_send_to_ais.isEnabled()
    assert loaded._ais_bridge_server is None

    loaded._op_running = True
    loaded._refresh_action_states()
    assert not loaded.action_send_to_ais.isEnabled()

    loaded._op_running = False
    loaded._refresh_action_states()
    assert loaded.action_send_to_ais.isEnabled()


@pytest.mark.gui
def test_send_to_ais_worker_flow_opens_browser_only_when_tab_inactive(
    qtbot, tmp_path, monkeypatch
) -> None:
    window = _window_with_pages(qtbot, tmp_path, [(12, 34, 56)])
    expected_rgb = window.canvas.get_image_numpy().copy()

    release_calls: list[bool] = []
    browser_urls: list[str] = []
    posted_calls: list[dict[str, Any]] = []
    next_tab_active = [False]

    monkeypatch.setattr(
        ais_bridge,
        "release_model_memory",
        lambda: (release_calls.append(True) or {"ocr_unloaded": True, "cuda_cleared": False}),
    )
    monkeypatch.setattr(
        ais_bridge,
        "ensure_ais_running",
        lambda ais_dir, port=7865, timeout=10.0: {"ready": True},
    )

    def _fake_post(base_url, **kwargs):
        posted_calls.append({"base_url": base_url, **kwargs})
        return {"ok": True, "seq": len(posted_calls), "tab_active": next_tab_active[0]}

    monkeypatch.setattr(ais_bridge, "post_image_to_ais", _fake_post)
    monkeypatch.setattr("manga_ai_studio.gui.main_window.webbrowser.open", lambda url: browser_urls.append(url) or True)

    try:
        # First send: tab_active=False -> opens browser once
        window._on_send_to_ais()
        qtbot.waitUntil(lambda: not window._op_running, timeout=5000)

        assert len(release_calls) == 1
        assert len(posted_calls) == 1
        assert len(browser_urls) == 1
        assert "?bridge=" in browser_urls[0]

        call = posted_calls[0]
        decoded = ais_bridge.decode_png_b64_to_rgb(call["image_b64"])
        assert np.array_equal(decoded, expected_rgb)
        assert call["callback_url"] == window._ais_bridge_server.callback_url
        assert call["unload_url"] == window._ais_bridge_server.unload_url
        assert call["token"] == window._ais_bridge_server.token

        # Second send: tab_active=True -> does NOT open another browser tab
        next_tab_active[0] = True
        window._on_send_to_ais()
        qtbot.waitUntil(lambda: not window._op_running, timeout=5000)

        assert len(release_calls) == 2
        assert len(posted_calls) == 2
        assert len(browser_urls) == 1
    finally:
        if window._ais_bridge_server is not None:
            window._ais_bridge_server.stop()


@pytest.mark.gui
def test_receive_from_ais_same_page_preserves_original_and_supports_undo_redo(
    qtbot, tmp_path
) -> None:
    window = _window_with_pages(qtbot, tmp_path, [(50, 100, 150)])
    orig_rgb = window.canvas.get_image_numpy().copy()
    page_path = str(window.image_files[0].path.resolve())

    edited_rgb = orig_rgb.copy()
    edited_rgb[5:15, 8:20] = (240, 20, 30)
    edited_b64 = ais_bridge.encode_rgb_to_png_data_url(edited_rgb)

    srv = window._ensure_ais_bridge_server()
    try:
        t, out = _post_in_thread(
            srv.callback_url,
            {"session_id": "s-edit", "page_path": page_path, "image_b64": edited_b64},
            token=srv.token,
        )
        qtbot.waitUntil(lambda: "status" in out, timeout=5000)
        t.join(timeout=2.0)

        assert out["status"] == 200
        assert out["body"]["ok"] is True
        assert out["body"]["changed"] is True
        assert out["body"]["bbox"] == [8, 5, 12, 10]

        # Canvas & ImageFile synced, original preserved, session dirty
        assert np.array_equal(window.canvas.get_image_numpy(), edited_rgb)
        assert np.array_equal(window.image_files[0].current_image, edited_rgb)
        assert window.canvas._original_image_numpy is not None
        assert np.array_equal(window.canvas._original_image_numpy, orig_rgb)
        assert window._session_dirty() is True

        # Undo restores pre-AIS pixels; redo re-applies AIS pixels
        window.action_undo.trigger()
        QApplication.processEvents()
        assert np.array_equal(window.canvas.get_image_numpy(), orig_rgb)

        window.action_redo.trigger()
        QApplication.processEvents()
        assert np.array_equal(window.canvas.get_image_numpy(), edited_rgb)
    finally:
        srv.stop()


@pytest.mark.gui
def test_receive_from_ais_auto_switches_back_to_originating_page(
    qtbot, tmp_path
) -> None:
    window = _window_with_pages(qtbot, tmp_path, [(20, 40, 60), (200, 180, 160)])
    page1_path = str(window.image_files[0].path.resolve())
    page1_orig = window.canvas.get_image_numpy().copy()

    # Switch to page 2
    window.file_table.select_path(window.image_files[1].path)
    QApplication.processEvents()
    assert window._current_page_index() == 1
    page2_orig = window.canvas.get_image_numpy().copy()

    page1_edited = page1_orig.copy()
    page1_edited[2:10, 4:14] = (255, 255, 0)
    b64 = ais_bridge.encode_rgb_to_png_data_url(page1_edited)

    srv = window._ensure_ais_bridge_server()
    try:
        t, out = _post_in_thread(
            srv.callback_url,
            {"session_id": "s-switch", "page_path": page1_path, "image_b64": b64},
            token=srv.token,
        )
        qtbot.waitUntil(lambda: "status" in out, timeout=5000)
        t.join(timeout=2.0)

        assert out["status"] == 200
        assert window._current_page_index() == 0
        assert np.array_equal(window.canvas.get_image_numpy(), page1_edited)
        assert np.array_equal(window.image_files[0].current_image, page1_edited)

        # Undo works on page 1
        window.action_undo.trigger()
        QApplication.processEvents()
        assert np.array_equal(window.canvas.get_image_numpy(), page1_orig)

        # Page 2 untouched
        window.file_table.select_path(window.image_files[1].path)
        QApplication.processEvents()
        assert np.array_equal(window.canvas.get_image_numpy(), page2_orig)
    finally:
        srv.stop()


@pytest.mark.gui
def test_receive_from_ais_409_when_busy_or_page_missing_or_shape_mismatch(
    qtbot, tmp_path
) -> None:
    window = _window_with_pages(qtbot, tmp_path, [(80, 90, 100)], size=(40, 30))
    page_path = str(window.image_files[0].path.resolve())
    valid_b64 = ais_bridge.encode_rgb_to_png_data_url(np.full((30, 40, 3), 123, dtype=np.uint8))
    wrong_shape_b64 = ais_bridge.encode_rgb_to_png_data_url(np.full((10, 10, 3), 123, dtype=np.uint8))

    srv = window._ensure_ais_bridge_server()
    try:
        # 1) Busy -> 409
        window._op_running = True
        t, out = _post_in_thread(
            srv.callback_url,
            {"session_id": "s1", "page_path": page_path, "image_b64": valid_b64},
            token=srv.token,
        )
        qtbot.waitUntil(lambda: "status" in out, timeout=5000)
        t.join(timeout=2.0)
        assert out["status"] == 409
        window._op_running = False

        # 2) Missing page -> 409
        t2, out2 = _post_in_thread(
            srv.callback_url,
            {"session_id": "s2", "page_path": str(tmp_path / "missing.png"), "image_b64": valid_b64},
            token=srv.token,
        )
        qtbot.waitUntil(lambda: "status" in out2, timeout=5000)
        t2.join(timeout=2.0)
        assert out2["status"] == 409

        # 3) Dimension mismatch -> 409
        t3, out3 = _post_in_thread(
            srv.callback_url,
            {"session_id": "s3", "page_path": page_path, "image_b64": wrong_shape_b64},
            token=srv.token,
        )
        qtbot.waitUntil(lambda: "status" in out3, timeout=5000)
        t3.join(timeout=2.0)
        assert out3["status"] == 409
    finally:
        srv.stop()


@pytest.mark.gui
def test_bridge_unload_endpoint_honors_op_running(
    qtbot, tmp_path, monkeypatch
) -> None:
    window = _window_with_pages(qtbot, tmp_path, [(10, 20, 30)])
    called: list[bool] = []
    monkeypatch.setattr(
        ais_bridge,
        "release_model_memory",
        lambda: (called.append(True) or {"ocr_unloaded": True, "cuda_cleared": False}),
    )

    srv = window._ensure_ais_bridge_server()
    try:
        # Busy -> 409, release_model_memory NOT called
        window._op_running = True
        t1, out1 = _post_in_thread(srv.unload_url, {}, token=srv.token)
        qtbot.waitUntil(lambda: "status" in out1, timeout=5000)
        t1.join(timeout=2.0)
        assert out1["status"] == 409
        assert called == []

        # Idle -> 200, release_model_memory called
        window._op_running = False
        t2, out2 = _post_in_thread(srv.unload_url, {}, token=srv.token)
        qtbot.waitUntil(lambda: "status" in out2, timeout=5000)
        t2.join(timeout=2.0)
        assert out2["status"] == 200
        assert out2["body"]["ok"] is True
        assert out2["body"]["ocr_unloaded"] is True
        assert len(called) == 1
    finally:
        srv.stop()
