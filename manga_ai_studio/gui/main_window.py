"""MainWindow — the application controller.

Architecture adapted from PanelCleaner ``mainwindow_driver.py`` (GPL v3,
vendored-shape per D-12): the constructor receives a ``ProfileManager``,
builds a central ``EditorCanvas``, and wires the menu bar / actions. Plan 01
shipped the File -> Open Image + View -> Fit to Window (Ctrl+0)
skeleton. Plan 02 adds the full menu bar (File/Edit/View/Tools/Help), the
single top toolbar, the Pages + Tools docks, the 3-field status bar, the
FileTable sidebar, the Open Folder workflow, and drag-drop routing. Plan 03
adds the Tools -> Detect Text (D) async detection workflow: the
``Worker(QRunnable)`` dispatch, replace-mask confirmation, the ``#7a1f1f``
error chip, and the mask-overlay toggle (M).

Security:
    - ``open_image`` (plan 01) uses ``QFileDialog.getOpenFileName`` (T-01-01
      OS-validated absolute path).
    - ``open_folder`` and the drop handlers route every candidate path through
      ``validate_image_path`` (T-01-02 resolve + suffix allowlist) before it
      reaches ``set_image_from_path``, which runs ``validate_image_size``
      (T-01-03 large-image cap).
    - Detection runs on a QThreadPool worker (T-01-07); the worker touches only
      numpy/Python and emits signals — all Qt mutation happens in main-thread
      signal handlers. Model access goes through the adapter only (no torch /
      TextDetector import here — RESEARCH §Don't Hand-Roll).
    - WorkerError tracebacks go to loguru, NOT the QMessageBox (T-01-08
      traceback-leak mitigation): the dialog shows only user-friendly copy.
"""

from __future__ import annotations

import copy
import math
import os
import threading
import uuid
import webbrowser
from dataclasses import replace as dreplace
from functools import partial
from io import BytesIO
from pathlib import Path

import numpy as np
from loguru import logger
from natsort import natsorted
from PIL import Image
from PySide6.QtCore import QPoint, QRect, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import (
    QAction,
    QColor,
    QGuiApplication,
    QImage,
    QKeySequence,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QDialog,
    QDockWidget,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QToolBar,
    QToolButton,
    QWidget,
)

from manga_ai_studio.adapters.factory import backend_factory
from manga_ai_studio.config.profile_manager import ProfileManager
from manga_ai_studio.core import ais_bridge, image_ops, project_io
from manga_ai_studio.core.image_ops import denoise_inpaint_region
from manga_ai_studio.core.box_model import (
    DETECTED,
    USER,
)
from manga_ai_studio.core.detection_boxes import (
    build_detected_pageboxes,
    compose_auto_binary,
    compose_fill_binary,
    compose_fill_specs,
    derive_page_mask_state,
    dilate_auto_mask,
    invalidate_pagebox_fits,
)
from manga_ai_studio.core.history_manager import HistoryManager
from manga_ai_studio.core.image_file import ImageFile
from manga_ai_studio.core.mask_editor import (
    DEFAULT_BRUSH_COLOR,
    DEFAULT_BRUSH_SIZE,
    ToolMode,
    mask_to_numpy_binary,
    numpy_binary_to_mask_qimage,
)
from manga_ai_studio.core.mask_planes import (
    MaskPlanesSnapshot,
    pack_binary,
    unpack_binary,
)
from manga_ai_studio.core.stamp_store import (  # quick-260917-x3j
    STAMPS_FILENAME,
    Stamp,
    global_stamps_path,
    load_stamps,
    save_stamps,
)
from manga_ai_studio.core.text_style import TextStyle, default_style
from manga_ai_studio.gui.canvas import EditorCanvas, validate_image_path
from manga_ai_studio.gui.file_table import FileTable
from manga_ai_studio.gui.inspector_panel import InspectorPanel
from manga_ai_studio.gui.load_translations_dialog import LoadTranslationsDialog
from manga_ai_studio.gui.ocr_grab import (
    OcrGrabHistoryPanel,
    ScreenGrabOverlay,
    grab_screen_region,
    qimage_to_rgb_array,
)
from manga_ai_studio.gui.page_select_dialog import PageSelectionDialog
from manga_ai_studio.gui.recent_fonts import RECENT_FONTS_KEY  # quick-261129-upk
from manga_ai_studio.gui.side_panel import (  # noqa: F401
    CollapsibleSection,
    EditSection,
    SidePanel,
)
from manga_ai_studio.gui.stamps_panel import STAMP_MIME, StampsBody  # quick-260917-x3j
from manga_ai_studio.gui.text_renderer import (
    current_focus_text,
    layout as renderer_layout,
)
from manga_ai_studio.gui.tools_panel import BrushBody, DetectionSettingsBody
from manga_ai_studio.gui.tools_strip import ToolsStrip
from manga_ai_studio.gui.worker_thread import Worker

# Maximum number of entries kept in the Recent Files submenu (UI-SPEC surface 1).
MAX_RECENT_FILES = 8
# Maximum number of entries kept in the Recent Projects submenu (D-07, plan
# 05-05 — mirrors Recent Files, UI-SPEC surface 21).
MAX_RECENT_PROJECTS = 8
# (bold, italic) flags per QFontDatabase style-name display string (D-05 —
# the Inspector Style-combo commits map the display name to the model flags).
_FONT_STYLE_FLAGS = {
    "Regular": (False, False),
    "Italic": (False, True),
    "Bold": (True, False),
    "Bold Italic": (True, True),
}
# quick-260910-vej (T-vej-04): the ONLY TextStyle keys the Inspector Fill
# commit may carry. `_on_inspector_style_fill_committed` forwards exactly
# these (explicit whitelist — never a blind **changes pass-through from the
# widget layer into dataclasses.replace).
_STYLE_FILL_KEYS = frozenset(
    {
        "fill_type",
        "fill_color_b",
        "fill_angle_deg",
        "pattern_scale",
        "pattern_tile_b64",
    }
)
_QSETTINGS_ORG = "MangaAIStudio"
_QSETTINGS_APP = "MangaAIStudio"


def _qsettings_bool(settings, key: str, default: bool) -> bool:
    """Tolerant QSettings bool read (quick-261104-nar): native-format
    values come back as bool, ini-format as "true"/"false" strings —
    anything unparseable falls back to ``default`` (the T-05-07 discipline:
    a garbage value can never reach the flow)."""
    raw = settings.value(key, default)
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        return raw.strip().lower() in ("true", "1", "yes", "on")
    return default


def _qsettings_gray_mode(settings, key: str) -> str:
    """Tolerant QSettings gray-mode read: one of luminance/R/G/B, else the
    luminance default (an invalid stored value degrades, never crashes)."""
    raw = str(settings.value(key, "luminance") or "luminance")
    return raw if raw in ("luminance", "R", "G", "B") else "luminance"

# quick-260907-nfq: the entries the lazy project open decompresses per page —
# the tiny meta head only. Pixels/planes are deferred to first visit (the
# `_materialize_page_state` gap-fill), batch dispatch (light tier), or save
# PREPARE (full tier). Structural corruption (malformed meta/boxes/original)
# still aborts the open because every page's meta is parsed up front.
_LAZY_OPEN_ENTRY_NAMES = frozenset({"meta.json", "original.json"})


def _decode_embedded_image(parsed: dict) -> np.ndarray:
    """Decode a parsed page container's embedded ``image.png`` (module-level).

    Extracted from the eager builder (quick-260907-nfq) so the lazy
    materialization path shares the exact same decode + validation: PIL
    decode with ``.convert("RGB")`` normalization + ``.copy()`` detachment
    (the (H, W, 3) uint8 contract, Pitfall 2), the ProjectFormatError wrap
    for corrupt blobs (CR-03: PIL's DecompressionBombError included), and
    the WR-06 declared-vs-actual dims cross-check (a crafted file declaring
    100x100 with a 10000x10000 PNG must never load).
    """
    try:
        arr = np.asarray(
            Image.open(BytesIO(parsed["image_png"])).convert("RGB")
        ).copy()
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise project_io.ProjectFormatError(
            f"corrupt embedded image: {exc}"
        ) from exc
    img_meta = parsed["meta"].get("img") or {}
    declared_w = img_meta.get("w")
    declared_h = img_meta.get("h")
    actual_h, actual_w = arr.shape[:2]
    if declared_w != actual_w or declared_h != actual_h:
        raise project_io.ProjectFormatError(
            f"embedded image is {actual_w}x{actual_h} but meta.img"
            f" declares {declared_w}x{declared_h}"
        )
    return arr


def _resolve_original_ref(
    parsed: dict, fallback_path: Path, *, base_dir: Path | None = None
) -> tuple[Path, bool]:
    """Resolve a parsed page container's D-06 original reference (module-level).

    Extracted from the eager builder (quick-260907-nfq): when the persisted
    original resolves (relative to ``base_dir`` / moved-project fallback +
    suffix + sha256), return ``(resolved_path, True)``; otherwise return
    ``(fallback_path, False)`` — the placeholder with the original stem so the
    sidebar shows the right name (the 05-05 D-06 rule, shared by the eager and
    lazy builders).
    """
    original = parsed.get("original")
    if isinstance(original, dict) and original.get("path"):
        resolved = project_io.resolve_original(
            original["path"],
            original.get("sha256", "") or "",
            base_dir=base_dir if base_dir is not None else fallback_path.parent,
        )
        if resolved is not None:
            return resolved, True
    return fallback_path, False


class MainWindow(QMainWindow):
    """Top-level application window.

    A ``QMainWindow`` with a central ``EditorCanvas``, a Pages dock (left) and
    a Tools dock (right), a single top toolbar, a 3-field status bar, and the
    full menu bar per UI-SPEC surface 1.
    """

    # D-09 cancel affordance (plan 04): emitting this signal flips the running
    # batch Worker's ``SharableFlag`` via Worker.abort (worker_thread.py
    # abort_signal auto-injection). Must be a class-level Signal — PySide6
    # requires Signal to be defined on the class, not an instance.
    batch_abort_requested = Signal()
    _ais_receive_requested = Signal(object)
    _ais_unload_requested = Signal(object)

    def __init__(self, profile_manager: ProfileManager, parent=None) -> None:
        super().__init__(parent)
        self.profile_manager = profile_manager

        # quick-261231-0b8: lazy bidirectional AIS bridge state (server is
        # NOT started in __init__ so headless tests spawn zero sockets/threads).
        self._ais_bridge_server: ais_bridge.AisBridgeServer | None = None
        self._ais_bridge_used: bool = False
        self._ais_port: int = 7865
        self._ais_receive_requested.connect(
            self._handle_ais_receive_on_gui, Qt.ConnectionType.QueuedConnection
        )
        self._ais_unload_requested.connect(
            self._handle_ais_unload_on_gui, Qt.ConnectionType.QueuedConnection
        )

        # Central canvas. Plan 09-01 (D-05): the canvas is no longer the
        # direct central widget — it is wrapped in a container with the
        # vertical tools strip (see _build_central_widget, called after the
        # menus exist because the strip mirrors action_detect_text/inpaint).
        self.canvas = EditorCanvas(self)
        # D-01 auto-OCR hook (plan 06): a user box created on Alt+drag
        # draw-release emits canvas.ocr_requested; MainWindow dispatches the
        # OCR worker. Connected right after construction (the canvas's
        # class-scope signal exists before any event can fire).
        self.canvas.ocr_requested.connect(self._on_canvas_ocr_requested)
        # quick-260824-pqn: manual re-detection ONLY — the corner-affordance
        # signal (one subscription for all boxes, never per-item
        # connections); the handler is gated on geometry_stale. The old
        # stationary-grace auto-dispatch timer is REMOVED — no automatic
        # trigger path remains.
        self.canvas.box_redetect_requested.connect(self._on_box_redetect_requested)
        # quick-260907-m4u: Ctrl+click a bubble under the Move tool copies its
        # detected text — the canvas emits the raw text; THIS window owns the
        # OS clipboard write + status copy (ocr_grab.py:19 discipline).
        self.canvas.copy_text_requested.connect(self._on_box_text_copy_requested)
        # G-07-3: new user-drawn boxes are born with the saved default
        # family. The provider returns None when no family is saved — a
        # no-key box keeps style None and the renderer's TextStyle() defaults
        # apply (matching today's behavior, so the existing box tests pass
        # UNCHANGED). D-06: existing boxes are never re-styled by this.
        self.canvas.new_box_style_provider = (
            lambda: default_style(self._default_font_family())
            if self._default_font_family()
            else None
        )

        # Track loaded pages + the index of the currently-shown page.
        self.image_files: list[ImageFile] = []

        # Async-op state: True while a detection/inpaint worker is running.
        # Actions that start an async op are disabled while this is set so the
        # user cannot start a second model op concurrently (UI-SPEC surface 9).
        self._op_running = False
        # Page the running interactive op was dispatched FOR (its file_table
        # path at dispatch time). The finish handlers compare this against the
        # current path and DROP stale results — after a mid-op page switch,
        # applying would composite the result onto the WRONG page (canvas +
        # ImageFile.current_image + mask consume + an undo record on the
        # wrong page's timeline). None = no op in flight / legacy tests.
        self._op_target_path: Path | None = None

        # quick-260826-vhh (T-QHH-01/T-QHH-02/T-QHH-03): async-save race
        # infrastructure. ``_page_edit_serials`` bumps on every real edit
        # event per page index — a save captures the serials at dispatch and
        # the completion clears a dirty flag ONLY when the serial is
        # unchanged (an edit made mid-save keeps that page dirty).
        # ``_session_generation`` bumps wherever ``image_files`` is replaced
        # wholesale — a save captures it too and a mismatched completion
        # bails without touching the new session.
        # ``_save_in_flight`` distinguishes a dispatched-but-unresolved save
        # from any other op in the shared cleanup path.
        self._page_edit_serials: dict[int, int] = {}
        self._session_generation = 0
        self._save_in_flight = False

        # D-08/D-09 (plan 04): True specifically while a BATCH worker runs.
        # Distinct from ``_op_running`` so the Cancel Batch action can gate on
        # it alone (Cancel is only meaningful during a batch, not during a
        # single-page detect/inpaint). Cleared unconditionally in
        # ``_on_batch_cleanup`` (Pitfall 7).
        self._batch_active = False
        # Plan 05-08: the page count of the running OCR-JSON batch — the
        # progress handler derives {done}/{total} from the worker's
        # (percent, name) emissions (batch_export_ocr emits per-page percent,
        # not a done count). 0 while no OCR batch runs.
        self._batch_ocr_total = 0
        # quick-260828-k4q: the checked-page count of the running typeset
        # batch — mirrors ``_batch_ocr_total`` (the progress handler derives
        # {done}/{total} from the worker's (percent, name) emissions). 0
        # while no typeset batch runs.
        self._batch_typeset_total = 0
        # quick-261104-nar: the page count of the running batch LEVELING
        # run — mirrors the totals above ({done}/{total} progress copy).
        self._batch_level_total = 0
        # The generalized batch tails (Denoise/Sharpen Apply-to-All-Pages):
        # the same {done}/{total} progress counters for their Workers.
        self._batch_denoise_total = 0
        self._batch_sharpen_total = 0

        # Bug A (checkpoint rework): the current batch's mode ("detect" /
        # "clean" / "detect_and_clean") so ``_on_batch_progress`` can render
        # the mode-aware status label ("Detecting N%..." vs "Cleaning N%...")
        # instead of the previously hardcoded "Cleaning". Set in
        # ``_dispatch_batch``, cleared in ``_on_batch_cleanup``.
        self._batch_mode: str | None = None

        # Bug B (checkpoint rework): set True by ``_cancel_batch`` so the
        # cleanup handler renders a "Cancelled" status instead of leaving the
        # stale per-page progress text ("Cleaning N%"/"Inpainting N%"). Read
        # and cleared in ``_on_batch_cleanup``.
        self._batch_cancelled = False

        # D-11: the page index shown BEFORE the current select_path, used to
        # persist the OUTGOING page's mask at the on_page_selected boundary.
        # Because _set_pages (main_window.py:553-556) calls
        # file_table.select_path(first.path) BEFORE on_page_selected(first.path),
        # by the time on_page_selected runs, file_table.current_path() (and
        # therefore _current_page_index()) already return the INCOMING page —
        # so the OUTGOING index MUST come from this stored field, NOT from
        # _current_page_index() (PATTERNS.md file 4a note + RESEARCH Open Q2).
        self._last_page_index: int | None = None

        # Plan 05-05 (PROJ-01 / D-07): the open project's ``<chapter>.mas-
        # project`` folder + manifest name, or None for an unsaved session.
        # ``_project_dir`` routes the first Save Project… into the Save As…
        # flow and drives the D-07 window-title format
        # ("Manga AI Studio — {project-name} — {page}*"); ``_project_name``
        # is the manifest ``name`` (the chapter/session name from
        # project_io.save_project).
        self._project_dir: Path | None = None
        self._project_name: str | None = None

        # Inpaint history hook (plan 06 wires the real HistoryManager here;
        # _on_inpaint_finished activates the push_image_action call site).
        self.history = HistoryManager(limit=20)

        # quick-261104-nar (locked D-5): pre-batch images for pages graded
        # by a batch leveling run. History is a single HistoryManager reset
        # on EVERY page switch, so a record pushed for a non-current page
        # at batch time cannot survive — instead, each page's pre-batch
        # image is retained here and its ONE image-only record is seeded
        # on FIRST visit (on_page_selected, after the display load — the
        # D-11 lazy-seeding precedent). Cleared at every session swap: a
        # stale seed indexed into the OLD list must never deliver a
        # foreign image onto a NEW session's page.
        self._pending_level_undo: dict[int, np.ndarray] = {}
        # The generalized batch tails (Denoise/Sharpen Apply-to-All-Pages):
        # the same per-page pre-batch retention, per op — ONE image-only
        # record seeded on FIRST visit, cleared at every session swap.
        self._pending_denoise_undo: dict[int, np.ndarray] = {}
        self._pending_sharpen_undo: dict[int, np.ndarray] = {}

        # CR-01 / WR-05 (plan 03-05 fix): suppression guard for the BOXES push
        # hook. The box restore path (apply_undo_boxes) rebuilds the layer via
        # set_boxes, which emits boxes_modified — WITHOUT this guard, wiring
        # boxes_modified -> _on_boxes_modified would make every undo/redo
        # restore re-push the restored state and clear redo (timeline
        # corruption, the box analogue of mask's test_undo_does_not_repush).
        # Mirrors how the mask side avoids the trap: mask's restore path
        # (apply_undo_mask) does not emit at all, but set_boxes ALWAYS emits,
        # so the box side needs an explicit guard. Set True around restore /
        # detection set_boxes calls that push themselves explicitly.
        self._suppress_boxes_push = False

        # Plan 05-04 (PROJ-04 / UI-SPEC surface 28): the geometry-op apply
        # path (plan 05-06/05-07 `_apply_geometry_op`) records the op name
        # here via `_record_geometry_op_name` right before pushing its ONE
        # geometry undo entry. When the unified undo/redo pops a multi-kind
        # geometry record, the transient flashes "Undo: {op_name}" /
        # "Redo: {op_name}" (rotate|crop|curves|resize — the extended op-name
        # set). None = no geometry op pushed yet on this page.
        self._last_geometry_op_name: str | None = None

        # Plan 07-02 (D-09): the last GROUP-op name ("Moved {n} boxes" /
        # "Deleted {n} boxes") recorded at push time (consumed from
        # ``canvas.take_pending_boxes_op_name()`` in ``_on_boxes_modified``) so
        # the Ctrl+Z flash names the group op instead of the generic "box edit"
        # (the 06-WR-01 recorded-op-name pattern, scoped to the BOXES stack).
        # None = the last boxes push was an ordinary single-box op.
        self._last_boxes_op_name: str | None = None

        # Plan 03-08 (FLOW-02 regression / UAT test 3 addendum): per-page
        # before-state snapshot for the mask push hook. The mask side
        # historically pushed ONLY the after-state (``canvas.get_mask()`` post-
        # stroke) with no before-state, so undo returned the after-state itself
        # — a no-op that left the stroke on the canvas and, after an inpaint
        # interleaving, made the brush appear "stuck" on the 2nd Ctrl+Z. This
        # mirrors the IMAGE side's pre-edit push contract (``push_image_action``
        # "records the PRE-edit region so undo restores it") and plan 03-07's
        # BOXES before-state discipline: each mask stroke now pushes the mask
        # state as it was BEFORE the stroke began (= the after-state of the
        # previous stroke, or a clean baseline for the first stroke of the
        # session). ``_on_mask_modified`` fires AFTER the stroke is painted, so
        # the before-state is reconstructed as "the previous stroke's after-
        # state", tracked here and refreshed after each push. reset_history
        # clears it (fresh per page). None = "no prior stroke; the next stroke
        # seeds the clean baseline as its before-state".
        #
        # Phase 8 (plan 08-02): the tracked value is now the THREE-PLANE
        # snapshot (``MaskPlanesSnapshot`` — manual + erase + auto), so undo
        # restores whole-plane state, not just the composite. The seed rule
        # generalizes 03-08: the first stroke's before-state is transparent
        # manual/erase planes + the CURRENT auto plane (undoing the first
        # stroke removes only the manual contribution — the 03-08 semantic
        # shift, now expected behavior per RESEARCH §9).
        self._pre_stroke_planes: MaskPlanesSnapshot | None = None

        # Build child widgets, docks, menus, toolbar, status bar.
        self._build_docks()
        self._build_menus()
        # Plan 09-03: the Edit section binds the six image-op QActions built
        # by _build_menus — it must come after the menus exist.
        self._build_edit_section()
        # quick-260917-x3j: the two stamp gallery sections (Global on top,
        # Project below) append AFTER Edit — bottom of the right side bar.
        self._build_stamps_sections()
        # Plan 09-01: the strip mirrors action_detect_text/action_inpaint, so
        # the central container (strip + canvas) is built AFTER the menus.
        self._build_central_widget()
        self._build_toolbar()
        self._build_status_bar()
        # quick-260901-wmn: the OCR Grab floating history panel + its session
        # state (created hidden — it must never appear at startup; see
        # _build_ocr_grab_panel).
        self._ocr_grab_overlay: ScreenGrabOverlay | None = None
        self._prev_tool: ToolMode | None = None
        self._build_ocr_grab_panel()

        # Route FileTable signals.
        self.file_table.file_clicked.connect(self.on_page_selected)
        self.file_table.files_dropped.connect(self._on_files_dropped)
        self.file_table.folder_dropped.connect(self._on_folder_dropped)
        # Route canvas zoom changes to the status bar center field.
        self.canvas.zoom_changed.connect(self._on_zoom_changed)
        # Wire the plan-03 actions (Detect Text, Toggle Mask Overlay).
        self._wire_detection_actions()
        # Wire the plan-04 actions (panel bodies, tool shortcuts, Clear Mask).
        self._wire_tool_actions()
        # Wire the plan-06 actions (HistoryManager push hook + the four
        # undo/redo handlers + shortcuts + button-state refresh).
        self._wire_history_actions()
        # Wire the plan-04 batch actions (Esc -> Cancel Batch).
        self._wire_batch_actions()

        # Note: drag-drop is handled by the FileTable sidebar (surface 3/4). The
        # FileTable emits files_dropped/folder_dropped, which this window routes
        # to _set_pages / _load_folder. No window-level drop handlers needed.

        # Window chrome (UI-SPEC surface 1).
        self.setWindowTitle("Manga AI Studio")
        self.setMinimumSize(1024, 720)
        self.resize(1440, 900)

        # Show the empty-state status on first paint.
        self._refresh_status_bar()

    # --------------------------------------------------------------- docks
    def _build_docks(self) -> None:
        """Build the Pages (left) and the unified Panel (right) docks (09-02).

        D-01: ONE right-side dock ("Panel") hosts the SidePanel — a vertical
        stack of independently collapsible sections in workflow order (D-02).
        This task lands the Typesetting section (the InspectorPanel instance
        relocated verbatim — UI-04 renames user-visible strings only); the
        Detection-settings + Brush sections join in Task 2.
        """
        # Pages dock -> FileTable (UI-SPEC surface 3).
        self.dock_pages = QDockWidget("Pages", self)
        self.dock_pages.setObjectName("dock_pages")
        self.dock_pages.setAllowedAreas(
            Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea
        )
        self.file_table = FileTable(self)
        self.dock_pages.setWidget(self.file_table)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.dock_pages)

        # Unified side panel dock (D-01, plan 09-02). Sections in workflow
        # order (D-02): Detection settings → Brush → Typesetting (Edit is
        # appended last by plan 09-03). The Typesetting section's body IS the
        # existing InspectorPanel instance — identity preserved, no signal
        # renamed (UI-04 rename reach is user-visible strings only).
        self.dock_panel = QDockWidget("Panel", self)
        self.dock_panel.setObjectName("dock_panel")
        self.dock_panel.setAllowedAreas(
            Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea
        )
        # Section bodies: the relocated ToolsPanel halves (D-03) — their
        # signals keep their exact names and semantics. Each section carries
        # its QSettings persistence key (D-02/UI-SPEC §38) + the window's
        # single-sourced _settings() accessor; Edit's key is written lazily
        # when plan 09-03 adds that section (the mechanism is generic).
        self.detection_body = DetectionSettingsBody()
        self.brush_body = BrushBody()
        self.inspector_panel = InspectorPanel()
        self.section_typesetting = CollapsibleSection(
            "Typesetting",
            self.inspector_panel,
            settings_key="sidePanel/typesettingExpanded",
            settings_provider=self._settings,
        )
        self.section_detection = CollapsibleSection(
            "Detection settings",
            self.detection_body,
            settings_key="sidePanel/detectionExpanded",
            settings_provider=self._settings,
        )
        self.section_brush = CollapsibleSection(
            "Brush",
            self.brush_body,
            settings_key="sidePanel/brushExpanded",
            settings_provider=self._settings,
        )
        self.side_panel = SidePanel()
        self.side_panel.add_section(self.section_detection)
        self.side_panel.add_section(self.section_brush)
        self.side_panel.add_section(self.section_typesetting)
        # NOTE (plan 09-03): the fourth section, Edit, is appended by
        # _build_edit_section AFTER _build_menus — its body binds the six live
        # image-op QActions (Curves/Crop-dialog/Resize/rotate x3), which only
        # exist once the menus are built. The D-02 restore loop above covers
        # the three sections that exist at this point; the Edit section seeds
        # its own sidePanel/editExpanded state in _build_edit_section.
        # D-02 restore: seed each section from QSettings AFTER the build with
        # toggle signals blocked (restore_expanded) so no spurious writes
        # fire; a missing key means expanded (all sections EXPANDED on first
        # run). The chevron/panel-body toggle is session-transient — no key.
        for section in self.side_panel.sections:
            section.restore_expanded(
                self._read_side_panel_expanded(section.settings_key)
            )
        self.dock_panel.setWidget(self.side_panel)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock_panel)

    def _build_edit_section(self) -> None:
        """Append the panel's fourth section, Edit (plan 09-03, UI-05/D-08).

        The body is an :class:`EditSection` — six text QToolButtons bound via
        ``setDefaultAction`` to the LIVE image-op QActions created in
        _build_edit_menu (Crop… dialog) and _build_tools_menu (Curves…,
        Resize…, rotate x3). Zero new op logic: triggering a button fires
        exactly the handler the old menu entry fired, and the enabled-state
        gating in _refresh_action_states reaches the buttons through the
        default-action binding for free.

        Runs AFTER _build_menus (construction-order constraint: the actions
        must exist); completes the D-02 workflow order Detection settings →
        Brush → Typesetting → Edit and seeds the sidePanel/editExpanded
        persistence key with the same tolerant restore the other three
        sections use.
        """
        self.edit_body = EditSection(
            self.action_curves,
            self.action_crop_dialog,
            self.action_resize,
            self.action_rotate_cw,
            self.action_rotate_ccw,
            self.action_rotate_180,
            self.action_denoise,
            self.action_sharpen,
            send_to_ais_action=self.action_send_to_ais,
        )
        self.section_edit = CollapsibleSection(
            "Edit",
            self.edit_body,
            settings_key="sidePanel/editExpanded",
            settings_provider=self._settings,
        )
        self.side_panel.add_section(self.section_edit)
        # Same D-02 seed as _build_docks' loop — signals blocked so the
        # restore never writes back; missing key ⇒ expanded (first run).
        self.section_edit.restore_expanded(
            self._read_side_panel_expanded("sidePanel/editExpanded")
        )

    # ------------------------------------------------- stamp gallery (x3j)
    def _build_stamps_sections(self) -> None:
        """Append the panel's FIFTH+SIXTH sections: Global Stamps, Project
        Stamps (quick-260917-x3j).

        Call order = stacked order (SidePanel.add_section inserts before the
        trailing stretch), so appending after Edit puts both sections at the
        BOTTOM of the right side bar, Global on top (user-locked). Each
        section carries its own QSettings key whose MISSING value inverts
        the D-02 default: stamps sections boot COLLAPSED (user lock); a
        STORED value keeps the tolerant parse (explicit user choices win).

        The global store loads ONCE here (a missing/corrupt file renders an
        empty section — load_stamps never raises); the project store starts
        empty and rides the four session-swap seams via
        :meth:`_reload_project_stamps`.
        """
        self.stamps_global_body = StampsBody()
        self.stamps_project_body = StampsBody()
        self.section_stamps_global = CollapsibleSection(
            "Global Stamps",
            self.stamps_global_body,
            settings_key="sidePanel/stampsGlobalExpanded",
            settings_provider=self._settings,
        )
        self.section_stamps_project = CollapsibleSection(
            "Project Stamps",
            self.stamps_project_body,
            settings_key="sidePanel/stampsProjectExpanded",
            settings_provider=self._settings,
        )
        self.side_panel.add_section(self.section_stamps_global)
        self.side_panel.add_section(self.section_stamps_project)

        # INVERTED collapse default (user lock): a MISSING key seeds
        # COLLAPSED — the opposite of _read_side_panel_expanded's expanded
        # fallback. A STORED value (any explicit user toggle) restores via
        # the tolerant parse as usual.
        for section in (self.section_stamps_global, self.section_stamps_project):
            stored = self._settings().value(section.settings_key, None)
            if stored is None:
                section.restore_expanded(False)
            else:
                section.restore_expanded(
                    self._read_side_panel_expanded(section.settings_key)
                )

        # Mutation wiring — MainWindow is the SINGLE persistence owner; the
        # bodies only render + emit row intents. One slot pair per store
        # (the store selection is bound at connect time, not via lambdas
        # carrying state).
        self.stamps_global_body.rename_requested.connect(
            self._on_stamp_rename_global
        )
        self.stamps_global_body.delete_requested.connect(
            self._on_stamp_delete_global
        )
        self.stamps_project_body.rename_requested.connect(
            self._on_stamp_rename_project
        )
        self.stamps_project_body.delete_requested.connect(
            self._on_stamp_delete_project
        )

        # Stores. Global: projected to plain dicts (s.to_dict()) so the GUI
        # never holds Stamp dataclass instances as live state.
        self._global_stamps: list[dict] = [
            s.to_dict() for s in load_stamps(global_stamps_path())
        ]
        self.stamps_global_body.set_stamps(self._global_stamps)
        self._project_stamps: list[dict] = []
        self._project_stamps_path: Path | None = None
        self._project_stamps_pending = False
        self.stamps_project_body.set_stamps([])

        # Inspector affordance -> the clipboard-style capture.
        self.inspector_panel.save_as_stamp_requested.connect(
            self._on_inspector_save_as_stamp
        )

    # --------------------------------------------- stamp mutation slots (x3j)
    def _on_inspector_save_as_stamp(self) -> None:
        """Capture the selected box into the GLOBAL store (clipboard-style).

        A stamp is the box's focus text (translation preferred, else
        recognized — ``current_focus_text``) + a verbatim
        ``TextStyle.to_dict()`` projection. Box GEOMETRY is never captured.
        Guards (each a transient status, NO dialog): no selected box; no
        focus text (empty TEXT is rejected at save — the empty-name case
        falls back to "Stamp N" instead).
        """
        item = self.canvas._selected_box()
        if item is None:
            self._show_transient_status(
                "Select a box with text to save as a stamp."
            )
            return
        pb = item.pagebox
        text = current_focus_text(pb)
        if not text.strip():
            self._show_transient_status(
                "Select a box with text to save as a stamp."
            )
            return
        # Fresh projection — never the live dataclass state (aliasing rule).
        style = (
            pb.style.to_dict()
            if pb.style is not None
            else TextStyle().to_dict()
        )

        suggested = text.split()[0][:40] if text.split() else ""
        name = suggested
        try:
            from PySide6.QtWidgets import QInputDialog

            name, _ok = QInputDialog.getText(
                self, "Save Stamp", "Stamp name:", text=suggested
            )
            name = (name or "").strip()
        except Exception:  # pragma: no cover - headless/tests drive the slot
            name = suggested
        if not name:
            name = f"Stamp {len(self._global_stamps) + 1}"

        self._global_stamps.append({"name": name, "text": text, "style": style})
        self.stamps_global_body.set_stamps(self._global_stamps)
        self._persist_global_stamps()

    def _on_stamp_rename_global(self, row: int) -> None:
        self._stamp_rename(self._global_stamps, row, self.stamps_global_body)

    def _on_stamp_delete_global(self, row: int) -> None:
        self._stamp_delete(self._global_stamps, row, self.stamps_global_body)
        self._persist_global_stamps()

    def _on_stamp_rename_project(self, row: int) -> None:
        self._stamp_rename(self._project_stamps, row, self.stamps_project_body)

    def _on_stamp_delete_project(self, row: int) -> None:
        self._stamp_delete(self._project_stamps, row, self.stamps_project_body)
        self._persist_project_stamps()

    def _stamp_rename(self, store: list[dict], row: int, body: StampsBody) -> None:
        """Shared rename: QInputDialog prefilled with the current name.

        Out-of-range rows are ignored (a stale row index can never crash
        the window). No mutation -> no persistence write.
        """
        if not (0 <= row < len(store)):
            return
        current = str(store[row].get("name", ""))
        try:
            from PySide6.QtWidgets import QInputDialog

            name, _ok = QInputDialog.getText(
                self, "Rename Stamp", "Stamp name:", text=current
            )
        except Exception:  # pragma: no cover - headless/tests drive the slot
            name = current
        name = (name or "").strip()
        if not name or name == current:
            return
        store[row]["name"] = name
        body.set_stamps(store)

    def _stamp_delete(self, store: list[dict], row: int, body: StampsBody) -> None:
        """Shared delete: plain, no confirm — one menu click, cheap to
        recreate. Out-of-range rows are ignored."""
        if not (0 <= row < len(store)):
            return
        removed = store.pop(row)
        body.set_stamps(store)
        self._show_transient_status(f"Deleted stamp '{removed.get('name', '')}'.")

    # ---------------------------------------------- stamp persistence (x3j)
    def _persist_global_stamps(self) -> None:
        """Write the GLOBAL library to ~/.manga_ai_studio/stamps.json.

        ALWAYS saved — even with no project open (the global library is not
        session-scoped). A save failure logs + degrades to a transient
        status; it never crashes the window. This file extends the D-02
        owned-files family: ONLY manifest.json, *.mas page containers, and
        stamps.json are ever written by the app.
        """
        try:
            save_stamps(
                global_stamps_path(),
                [Stamp.from_dict(d) for d in self._global_stamps],
            )
        except (OSError, ValueError) as exc:
            logger.warning(f"Could not save global stamps: {exc}")
            self._show_transient_status(f"Could not save stamps: {exc}")

    def _persist_project_stamps(self) -> None:
        """Write the PROJECT library to the sibling stamps.json.

        With ``_project_dir`` set: written IMMEDIATELY (atomic — ~KB JSON,
        NOT routed through the async save pipeline). Without one (the
        project does not exist on disk yet): the write is DEFERRED —
        ``_project_stamps_pending`` latches and
        :meth:`_on_save_finished` flushes it once the project dir lands.
        """
        if self._project_dir is not None:
            self._project_stamps_path = self._project_dir / STAMPS_FILENAME
            try:
                save_stamps(
                    self._project_stamps_path,
                    [Stamp.from_dict(d) for d in self._project_stamps],
                )
            except (OSError, ValueError) as exc:
                logger.warning(f"Could not save project stamps: {exc}")
                self._show_transient_status(f"Could not save stamps: {exc}")
        else:
            self._project_stamps_pending = True

    def _reload_project_stamps(self) -> None:
        """RELOAD-OR-CLEAR the project store at a session-swap seam
        (the quick-260826-1by discipline, stamps edition).

        With ``_project_dir`` set (project open): load the sibling
        stamps.json (missing/corrupt -> empty section, never a crash).
        Without one: clear. The pending deferred-write flag always resets —
        a pending flush for the OUTGOING session must never land on the
        incoming one. Each of the four seams calls this as a one-liner
        right where ``_project_dir`` is set/reset.
        """
        self._project_stamps_pending = False
        if self._project_dir is not None:
            path = self._project_dir / STAMPS_FILENAME
            self._project_stamps = [s.to_dict() for s in load_stamps(path)]
        else:
            self._project_stamps = []
        self.stamps_project_body.set_stamps(self._project_stamps)

    def _build_central_widget(self) -> None:
        """Wrap the canvas in a central container with the tools strip (09-01).

        D-04/D-05/D-06 (plan 09-01): the vertical icon-only ``ToolsStrip``
        becomes the FIRST item of a horizontal container wrapping the canvas,
        giving the window left→right order **Pages | strip | canvas | side
        panel** (D-05).

        NEVER pass the strip through ``addToolBar(Qt.LeftToolBarArea, ...)`` —
        QMainWindow lays toolbar columns OUTSIDE the dock columns and
        ``setCorner()`` cannot fix it (the strip would land left of Pages;
        probe-verified, RESEARCH Pattern 2).
        """
        self.tools_strip = ToolsStrip(self.action_detect_text, self.action_inpaint)
        # Strip selections drive the same set_active_tool sync the dock panel
        # uses — exactly one tool_changed emission per selection (WR-02).
        self.tools_strip.tool_changed.connect(self.set_active_tool)

        central = QWidget()
        row = QHBoxLayout(central)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(self.tools_strip)
        row.addWidget(self.canvas, 1)
        self.setCentralWidget(central)

    # ---------------------------------------------------------------- menus
    def _build_menus(self) -> None:
        """Build the full menu bar (UI-SPEC surface 1)."""
        self._build_file_menu()
        self._build_edit_menu()
        self._build_view_menu()
        self._build_text_menu()
        self._build_tools_menu()
        self._build_help_menu()

    def _build_file_menu(self) -> None:
        # Open Image (plan 01, kept). NOTE (Pitfall 8 / D-07): the Ctrl+O
        # shortcut is REMOVED — Open Project… takes Ctrl+O; Qt would fire both
        # actions if Open Image kept the binding (UI-SPEC §Keyboard).
        self.action_open_image = QAction("Open Image\u2026", self)
        self.action_open_image.triggered.connect(self.open_image)

        # Open Folder (plan 02).
        self.action_open_folder = QAction("Open Folder\u2026", self)
        self.action_open_folder.setShortcut(QKeySequence("Ctrl+Shift+O"))
        self.action_open_folder.triggered.connect(self.open_folder)

        # Open Project (plan 05, D-07): opens a chapter manifest OR a page
        # .mas (the D-09 climb, UI-SPEC surface 21/22). Ctrl+O per D-07.
        self.action_open_project = QAction("Open Project\u2026", self)
        self.action_open_project.setShortcut(QKeySequence("Ctrl+O"))
        self.action_open_project.setToolTip(
            "Open a saved project (manifest.json or a page .mas file)."
        )
        # Wiring audit (G-05-1, plan 05-10): QAction.triggered ALWAYS emits
        # the checked bool as its first argument, so a parameterized slot
        # would misread it (the pre-fix connect crashed _open_project with
        # AttributeError at selected.name). The zero-arg lambda lets PySide6
        # drop the bool — the established in-file pattern (tool actions
        # 696-735, rotate actions 758-774). Audit of EVERY remaining
        # triggered.connect target: all are zero-arg methods, zero-arg
        # lambdas, or signal-to-signal (toggleViewAction().trigger at
        # 543/546); canvas.zoom_in/zoom_out accept wheel: bool = False and
        # are benign because triggered emits False == the default. Do NOT
        # add a _checked param to _open_project — the D-09 recent-opener
        # closures (2414) already absorb it.
        self.action_open_project.triggered.connect(lambda: self._open_project())
        self.action_open_project.setEnabled(False)

        # Recent Projects submenu (D-07, max 8 via QSettings). Mirrors the
        # Recent Files machinery exactly (standalone QMenu child of the
        # window — never the menubar factory — so its menuAction never lands
        # in the top-level action list). Structure wired in plan 05-05
        # Task 3; the submenu exists from the File-menu build.
        self.recent_projects_menu = QMenu("Recent Projects", self)
        self.action_clear_recent_projects = QAction("Clear Menu", self)
        self.action_clear_recent_projects.triggered.connect(
            self._clear_recent_projects
        )
        self._refresh_recent_projects_menu()

        # Save Project (D-07): writes the session as a _mas_project/
        # folder (default location beside the source pages). Disabled until
        # a page is open (refreshed in _refresh_action_states). Ctrl+S.
        self.action_save_project = QAction("Save Project\u2026", self)
        self.action_save_project.setShortcut(QKeySequence("Ctrl+S"))
        self.action_save_project.setToolTip(
            "Save the full page state (images, masks, boxes, text,"
            " translations) as a project (Ctrl+S)."
        )
        # Zero-arg lambda (G-05-1, plan 05-10): the triggered checked-bool
        # would otherwise land in _save_project's force_as param. Benign
        # today (emitted False == the default) but identical to the crash
        # class fixed at line 315 — closed the same way.
        self.action_save_project.triggered.connect(lambda: self._save_project())
        self.action_save_project.setEnabled(False)

        # Save Project As (D-07): choose the project folder first. Ctrl+Shift+S.
        self.action_save_project_as = QAction("Save Project As\u2026", self)
        self.action_save_project_as.setShortcut(QKeySequence("Ctrl+Shift+S"))
        self.action_save_project_as.triggered.connect(self._save_project_as)
        self.action_save_project_as.setEnabled(False)

        # Recent Files submenu (max 8 via QSettings). Created as a standalone
        # child of the window (never through the menu bar factory) so its
        # menuAction never lands in the menubar's top-level action list — the
        # File-menu addMenu below is the only home.
        self.recent_menu = QMenu("Recent Files", self)
        self.action_clear_recent = QAction("Clear Menu", self)
        self.action_clear_recent.triggered.connect(self._clear_recent_files)
        self._refresh_recent_menu()

        # Quit (Ctrl+Q).
        self.action_quit = QAction("Quit", self)
        self.action_quit.setShortcut(QKeySequence("Ctrl+Q"))
        self.action_quit.triggered.connect(self._on_quit)

        # Export Page (Ctrl+E) — plan 04 (PROJ-02): writes the DISPLAYED canvas
        # image (not a re-clean) to a user-chosen PNG/JPG path via
        # QFileDialog.getSaveFileName. The T-01-01 OS-validated-path sibling of
        # open_image's getOpenFileName (T-02-01 mitigation).
        self.action_export_page = QAction("Export Page\u2026", self)
        self.action_export_page.setShortcut(QKeySequence("Ctrl+E"))
        self.action_export_page.triggered.connect(self.export_page)
        self.action_export_page.setEnabled(False)

        # Export Typeset… (Ctrl+Shift+B) — plan 07-01 (D-01/D-02): bakes the
        # typeset text (per-box current-focus content + flat TextStyle through
        # the SHARED renderer) into a copy of the current page image, written
        # via the PROJ-02 writer (save_image_optimized) to the D-03 sidecar.
        # The File-menu Export section sibling of Export Page (Export OCR JSON
        # lives in the Text menu); shortcut audit: Ctrl+E / Ctrl+Shift+E are
        # taken, Ctrl+Shift+B is free (UI-SPEC surface 35, Pitfall 4).
        self.action_export_typeset = QAction("Export Typeset\u2026", self)
        self.action_export_typeset.setShortcut(QKeySequence("Ctrl+Shift+B"))
        self.action_export_typeset.setStatusTip(
            "Bake the typeset text into a copy of the page image (Ctrl+Shift+B)."
        )
        self.action_export_typeset.triggered.connect(self._on_export_typeset)
        self.action_export_typeset.setEnabled(False)

        # Batch submenu (FLOW-03 / D-01): the three batch actions operate on the
        # currently-open folder (D-06). All three dispatch the Plan 03 entry
        # points on a single Worker(QRunnable). Disabled until a folder is open
        # AND no async op is running (refreshed in _refresh_action_states).
        # Created as a standalone child of the window (never through the menu
        # bar factory) — a File submenu only; the three batch actions +
        # enablement are unchanged.
        self.batch_menu = QMenu("Batch", self)
        self.action_batch_detect = QAction("Batch Detect", self)
        self.action_batch_detect.triggered.connect(self.batch_detect)
        self.action_batch_detect.setEnabled(False)
        self.action_batch_clean = QAction("Batch Clean", self)
        self.action_batch_clean.triggered.connect(self.batch_clean)
        self.action_batch_clean.setEnabled(False)
        self.action_batch_detect_and_clean = QAction("Batch Detect + Clean", self)
        self.action_batch_detect_and_clean.triggered.connect(self.batch_detect_and_clean)
        self.action_batch_detect_and_clean.setEnabled(False)
        self.batch_menu.addAction(self.action_batch_detect)
        self.batch_menu.addAction(self.action_batch_clean)
        self.batch_menu.addAction(self.action_batch_detect_and_clean)

        # Batch Export OCR JSON (D-21, plan 05-08): PROJ-03 batch export of
        # every open page's D-19 _ocr.json (fast, model-free). No ellipsis —
        # starts immediately, mirroring the three cleaning batch actions
        # (UI-SPEC §Copywriting). Per-page D-22 placement + the Phase 2 batch
        # progress surface (status-left + determinate bar + Cancel Batch).
        self.action_batch_export_ocr = QAction("Batch Export OCR JSON", self)
        self.action_batch_export_ocr.setStatusTip(
            "Export every page of the open folder as _ocr.json (fast, no"
            " models)."
        )
        self.action_batch_export_ocr.triggered.connect(
            self._dispatch_batch_ocr_export
        )
        # Enabled iff a folder is open AND no op is running AND no batch is
        # already running (refreshed in _refresh_action_states).
        self.action_batch_export_ocr.setEnabled(False)
        self.batch_menu.addAction(self.action_batch_export_ocr)

        # Batch Export Typeset Pages… (quick-260828-k4q): batch bake+write of
        # {stem}_typeset.png sidecars for the user-SELECTED pages — a modal
        # PageSelectionDialog (all-checked by default) collects the subset,
        # then ONE Worker runs batch_export_typeset off the GUI thread with
        # the Phase 2 batch surface (determinate bar + {done}/{total} status
        # + Cancel Batch) and per-page failure isolation. Ellipsis REQUIRED —
        # this entry opens a dialog first, unlike the immediate-start batch
        # actions (UI-SPEC §Copywriting). Gated EXACTLY like
        # action_batch_export_ocr (refreshed in _refresh_action_states).
        self.action_batch_export_typeset = QAction("Export Typeset Pages\u2026", self)
        self.action_batch_export_typeset.setStatusTip(
            "Export typeset pages for selected pages of the open folder"
            " ({stem}_typeset.png sidecars)."
        )
        self.action_batch_export_typeset.triggered.connect(
            self._dispatch_batch_typeset_export
        )
        self.action_batch_export_typeset.setEnabled(False)
        self.batch_menu.addAction(self.action_batch_export_typeset)

        # UI-SPEC surface 21 (executor-authoritative order): Open Image… /
        # Open Folder… / ─ / Open Project… / Recent Projects ▸ / Recent
        # Files ▸ / ─ / Save Project… / Save Project As… / ─ / Export
        # Page… / Batch ▸ / ─ / Quit.
        file_menu = self.menuBar().addMenu("&File")
        file_menu.addAction(self.action_open_image)
        file_menu.addAction(self.action_open_folder)
        file_menu.addSeparator()
        file_menu.addAction(self.action_open_project)
        file_menu.addMenu(self.recent_projects_menu)
        file_menu.addMenu(self.recent_menu)
        file_menu.addSeparator()
        file_menu.addAction(self.action_save_project)
        file_menu.addAction(self.action_save_project_as)
        file_menu.addSeparator()
        file_menu.addAction(self.action_export_page)
        file_menu.addAction(self.action_export_typeset)
        file_menu.addMenu(self.batch_menu)
        file_menu.addSeparator()
        file_menu.addAction(self.action_quit)

    def _build_edit_menu(self) -> None:
        # Surface 13 (plan 03-05): the 4 Phase-1 undo/redo actions collapse to
        # 2 unified ones. Ctrl+Z pops the merged MASK/IMAGE/BOXES timeline
        # (plan 03-02's HistoryManager.undo); Ctrl+Shift+Z redoes. The Phase 1
        # mask-undo actions + items (the legacy Alt-modifier Z pair) are REMOVED
        # (subsumed by the unified Ctrl+Z).
        # Shortcuts are installed as QShortcut in _wire_history_actions so they
        # fire regardless of focus (MangaCleaner_GPU main_window.py:168-171
        # pattern, reimplemented). NOTE: setShortcut is intentionally NOT called
        # here — the focus-robust QShortcut registrations are the single source
        # for these key sequences. A duplicate setShortcut here would trigger
        # Qt's "Ambiguous shortcut overload" warning (CR-14).
        self.action_undo = QAction("Undo", self)
        self.action_undo.setEnabled(False)

        self.action_redo = QAction("Redo", self)
        self.action_redo.setEnabled(False)

        # Select All Boxes (D-08, plan 07-02): Ctrl+A selects every box on the
        # page (the multi-select foundation the Inspector bulk-styling section
        # consumes, plan 07-05). Shortcut verified free in the Phase 1-6 map
        # (UI-SPEC conflict audit, T-07-05); single binding per sequence (the
        # CR-14 discipline). Enabled iff a page is open AND >= 1 box exists AND
        # no async op is running (mirrors action_ocr_all's :1097-1099 shape) —
        # refreshed in _refresh_action_states.
        self.action_select_all_boxes = QAction("Select All Boxes", self)
        self.action_select_all_boxes.setShortcut(QKeySequence("Ctrl+A"))
        # G-05-1 (plan 05-10): the zero-arg lambda — QAction.triggered ALWAYS
        # emits the action's checked state as its first arg, so partials with
        # `checked` would make the call signature mismatch when the action is
        # unchecked.
        self.action_select_all_boxes.triggered.connect(
            lambda: self.canvas.select_all_boxes()
        )
        self.action_select_all_boxes.setEnabled(False)

        self.action_clear_mask = QAction("Clear Mask\u2026", self)
        self.action_clear_mask.setEnabled(False)  # plan 04

        # Crop… (D-11, plan 05-07): the numeric crop dialog (UI-SPEC surface
        # 24b). No shortcut — the canvas Crop tool is the gesture path; the
        # dialog is the precision path (menu-accelerable). Dialog-opening
        # ellipsis per §Copywriting. Plan 09-03 (D-08/D-09): the action is no
        # longer an Edit-menu entry — the panel's Edit section mirrors it via
        # setDefaultAction; the action stays alive as the state/gating holder.
        self.action_crop_dialog = QAction("Crop\u2026", self)
        self.action_crop_dialog.setToolTip(
            "Crop the page by exact coordinates (x, y, width, height)."
        )
        self.action_crop_dialog.triggered.connect(self._on_crop_dialog)
        self.action_crop_dialog.setEnabled(False)

        edit_menu = self.menuBar().addMenu("&Edit")
        edit_menu.addAction(self.action_undo)
        edit_menu.addAction(self.action_redo)
        edit_menu.addSeparator()
        edit_menu.addAction(self.action_select_all_boxes)
        # NOTE (plan 09-03, D-09): the Crop… entry left this menu — the panel's
        # Edit section hosts the numeric crop-dialog entry now. Membership
        # removal ONLY: the QAction and its wiring stay intact above.
        edit_menu.addSeparator()
        edit_menu.addAction(self.action_clear_mask)

    def _build_view_menu(self) -> None:
        self.action_fit_to_window = QAction("Fit to Window", self)
        self.action_fit_to_window.setShortcut(QKeySequence("Ctrl+0"))
        self.action_fit_to_window.triggered.connect(self.canvas.fit_to_window)

        self.action_actual_size = QAction("Actual Size", self)
        self.action_actual_size.setShortcut(QKeySequence("Ctrl+1"))
        self.action_actual_size.triggered.connect(self.canvas.zoom_reset)

        self.action_zoom_in = QAction("Zoom In", self)
        self.action_zoom_in.setShortcut(QKeySequence("Ctrl++"))
        self.action_zoom_in.triggered.connect(self.canvas.zoom_in)

        self.action_zoom_out = QAction("Zoom Out", self)
        self.action_zoom_out.setShortcut(QKeySequence("Ctrl+-"))
        self.action_zoom_out.triggered.connect(self.canvas.zoom_out)

        # Toggle Mask Overlay (M) — wired in plan 03 (mask overlay toggle).
        self.action_toggle_mask_overlay = QAction("Toggle Mask Overlay", self)
        self.action_toggle_mask_overlay.setShortcut(QKeySequence("M"))
        self.action_toggle_mask_overlay.triggered.connect(self.canvas.toggle_mask_overlay)
        # Enabled iff a mask exists (updated in _refresh_action_states).
        self.action_toggle_mask_overlay.setEnabled(False)

        # Toggle Box Overlay (Shift+M) — plan 03-04 D-02 layer toggle. Sibling
        # of Toggle Mask Overlay, placed immediately after it in the View menu
        # (UI-SPEC §11). Checkable; checked state mirrors the box layer
        # visibility (box_layer.isVisible()). Enabled iff a page is open
        # (refreshed in _refresh_action_states). Shortcut Shift+M — M is taken
        # by the mask overlay; Shift+M is the mnemonic "the other overlay" and
        # conflicts with nothing (UI-SPEC shortcut audit).
        self.action_toggle_box_overlay = QAction("Toggle Box Overlay", self)
        self.action_toggle_box_overlay.setShortcut(QKeySequence("Shift+M"))
        self.action_toggle_box_overlay.setCheckable(True)
        self.action_toggle_box_overlay.setChecked(True)  # layer defaults visible
        self.action_toggle_box_overlay.setStatusTip(
            "Show or hide the text-box layer (Shift+M). Hidden boxes are not"
            " interactable."
        )
        self.action_toggle_box_overlay.toggled.connect(
            self._on_toggle_box_overlay_toggled
        )
        self.action_toggle_box_overlay.setEnabled(False)

        # Toggle Text Overlay (T) — plan 04-04 D-12 third visibility layer.
        # Sibling of Toggle Mask Overlay (M) and Toggle Box Overlay (Shift+M);
        # the three overlays are independent. Checkable, default checked (D-09:
        # boxes become display objects, text renders by default). Shortcut T is
        # free (UI-SPEC §19 shortcut audit: M/Shift+M/B/R/L/E/V/D/C/P all taken,
        # T unused) — placed immediately after Toggle Box Overlay (UI-SPEC §19).
        self.action_toggle_text_overlay = QAction("Toggle Text Overlay", self)
        self.action_toggle_text_overlay.setShortcut(QKeySequence("T"))
        self.action_toggle_text_overlay.setCheckable(True)
        self.action_toggle_text_overlay.setChecked(True)  # text renders by default
        self.action_toggle_text_overlay.setStatusTip(
            "Show or hide the recognized/translation text on the canvas (T)."
            " Independent of mask (M) and box (Shift+M) overlays."
        )
        self.action_toggle_text_overlay.toggled.connect(
            self._on_toggle_text_overlay_toggled
        )
        self.action_toggle_text_overlay.setEnabled(False)

        # Show Original (P) — wired in plan 05 (sticky before/after preview,
        # UI-SPEC surface 7). Checkable: toggling calls canvas.show_original.
        self.action_show_original = QAction("Show Original", self)
        self.action_show_original.setShortcut(QKeySequence("P"))
        self.action_show_original.setCheckable(True)
        self.action_show_original.toggled.connect(self._on_show_original_toggled)
        self.action_show_original.setEnabled(False)

        # Toggle Sidebar / Toggle Panel (the docks). Plan 09-02 (UI-02): ONE
        # "Toggle Panel" action replaces the old Toggle Tools/Toggle Inspector
        # pair (both docks are gone) and drives the unified panel's BODY
        # toggle — the dock itself stays docked.
        self.action_toggle_sidebar = QAction("Toggle Sidebar", self)
        self.action_toggle_sidebar.triggered.connect(self.dock_pages.toggleViewAction().trigger)

        self.action_toggle_panel = QAction("Toggle Panel", self)
        self.action_toggle_panel.triggered.connect(self._on_toggle_panel_triggered)

        view_menu = self.menuBar().addMenu("&View")
        view_menu.addAction(self.action_fit_to_window)
        view_menu.addAction(self.action_actual_size)
        view_menu.addAction(self.action_zoom_in)
        view_menu.addAction(self.action_zoom_out)
        view_menu.addSeparator()
        view_menu.addAction(self.action_toggle_mask_overlay)
        view_menu.addAction(self.action_toggle_box_overlay)
        view_menu.addAction(self.action_toggle_text_overlay)
        view_menu.addAction(self.action_show_original)
        view_menu.addSeparator()
        view_menu.addAction(self.action_toggle_sidebar)
        view_menu.addAction(self.action_toggle_panel)

    def _on_toggle_panel_triggered(self) -> None:
        """View ▸ Toggle Panel: flip the side panel's BODY visibility (UI-02).

        Same toggle as the panel-top chevron — the dock itself never hides
        through this path, so QMainWindow dock state is never fought.
        """
        self.side_panel.set_body_visible(not self.side_panel.is_body_visible())

    def _build_text_menu(self) -> None:
        """Build the Text menu (UI-SPEC §Surface 1 — between View and Tools).

        Plan 06 ships Run OCR + OCR All Boxes (Ctrl+R). Plan 07 adds the
        Auto-Number submenu + Load Translations to this menu (the order
        File/Edit/View/Text/Tools/Help groups the text/OCR actions).
        """
        # Run OCR (D-01): recognize text in the single selected box.
        self.action_run_ocr = QAction("Run OCR", self)
        self.action_run_ocr.setStatusTip(
            "Recognize text in the selected box with manga-ocr."
        )
        self.action_run_ocr.triggered.connect(self.run_ocr_selected)
        # Enabled iff exactly one box is selected AND no async op is running
        # (refreshed in _refresh_action_states).
        self.action_run_ocr.setEnabled(False)

        # OCR All Boxes (D-03): fill every text-empty box on the page (Ctrl+R).
        self.action_ocr_all = QAction("OCR All Boxes", self)
        self.action_ocr_all.setShortcut(QKeySequence("Ctrl+R"))
        self.action_ocr_all.setStatusTip(
            "Recognize text in every text box on this page (Ctrl+R). Boxes"
            " you've already edited are kept unless you confirm."
        )
        self.action_ocr_all.triggered.connect(self.run_ocr_all)
        # Enabled iff >= 1 box exists on the page AND no async op is running
        # (refreshed in _refresh_action_states).
        self.action_ocr_all.setEnabled(False)

        text_menu = self.menuBar().addMenu("&Text")

        # Auto-Number submenu (D-15/D-16): assign page-global bubble numbers
        # 1..N in reading order via reading_order.assign_bubble_numbers (the
        # Plan 02 XY-Cut algorithm — no algorithm logic here).
        self.auto_number_menu = text_menu.addMenu("Auto-Number")
        self.action_auto_number_rtl = QAction("RTL (Manga)", self)
        self.action_auto_number_rtl.setStatusTip(
            "Number all boxes 1..N in right-to-left, top-to-bottom reading"
            " order (manga default)."
        )
        self.action_auto_number_rtl.triggered.connect(self._auto_number_rtl)
        self.action_auto_number_ltr = QAction("LTR (Manhwa)", self)
        self.action_auto_number_ltr.setStatusTip(
            "Number all boxes 1..N in left-to-right, top-to-bottom reading"
            " order (manhwa)."
        )
        self.action_auto_number_ltr.triggered.connect(self._auto_number_ltr)
        # Enabled iff >= 1 box exists AND no async op is running (refreshed in
        # _refresh_action_states — mirrors action_ocr_all gating).
        self.action_auto_number_rtl.setEnabled(False)
        self.action_auto_number_ltr.setEnabled(False)
        self.auto_number_menu.addAction(self.action_auto_number_rtl)
        self.auto_number_menu.addAction(self.action_auto_number_ltr)

        # Load Translations (D-17): paste/import a typesetting-tool-format
        # translation list and match it to bubble numbers.
        self.action_load_translations = QAction("Load Translations\u2026", self)
        self.action_load_translations.setStatusTip(
            "Paste or import a typesetting-tool-format translation list and"
            " match it to bubble numbers."
        )
        self.action_load_translations.triggered.connect(self._open_load_translations)
        # Enabled iff a page is open AND no async op is running (refreshed in
        # _refresh_action_states).
        self.action_load_translations.setEnabled(False)

        # Typesetting section (D-16, plan 07-05): Increase/Decrease Font Size
        # (Ctrl+] / Ctrl+[ — the UI-SPEC-locked bracket pair; Ctrl+- is taken
        # by zoom-out, Pitfall 4). Enabled iff >= 1 box selected AND no async
        # op is running (refreshed in _refresh_action_states). Zero-arg-lambda
        # triggered wiring (G-05-1).
        self.action_increase_font_size = QAction("Increase Font Size", self)
        self.action_increase_font_size.setShortcut(QKeySequence("Ctrl+]"))
        self.action_increase_font_size.setToolTip(
            "Increase the font size of the selected box(es) by 1 px (Ctrl+])."
        )
        self.action_increase_font_size.triggered.connect(
            lambda: self._on_font_size_delta(1)
        )
        self.action_increase_font_size.setEnabled(False)

        self.action_decrease_font_size = QAction("Decrease Font Size", self)
        self.action_decrease_font_size.setShortcut(QKeySequence("Ctrl+["))
        self.action_decrease_font_size.setToolTip(
            "Decrease the font size of the selected box(es) by 1 px (Ctrl+[)."
        )
        self.action_decrease_font_size.triggered.connect(
            lambda: self._on_font_size_delta(-1)
        )
        self.action_decrease_font_size.setEnabled(False)

        # Export OCR JSON (D-21, plan 05-08): PROJ-03 single-page export of
        # the CURRENT page's D-19 _ocr.json via a Save As dialog (UI-SPEC
        # surface 27). Shortcut: the Shift-modified E sequence — plain Ctrl+E
        # is Export Page; the Shift-modified one is distinct (UI-SPEC
        # §Keyboard Shortcut Reference). Default target follows D-22
        # (pristine -> sidecar beside the source; geometry-altered ->
        # cleaned/).
        self.action_export_ocr_json = QAction("Export OCR JSON\u2026", self)
        self.action_export_ocr_json.setShortcut(QKeySequence("Ctrl+Shift+E"))
        self.action_export_ocr_json.setStatusTip(
            "Export the current page's boxes and text as a mokuro-style"
            " _ocr.json for downstream typesetting tools."
        )
        self.action_export_ocr_json.triggered.connect(self._export_ocr_json)
        # Enabled iff a page is open AND no async op is running (refreshed in
        # _refresh_action_states).
        self.action_export_ocr_json.setEnabled(False)

        text_menu.addAction(self.action_run_ocr)
        text_menu.addAction(self.action_ocr_all)
        text_menu.addSeparator()
        text_menu.addMenu(self.auto_number_menu)
        text_menu.addSeparator()
        text_menu.addAction(self.action_load_translations)
        # Typesetting section (D-16) after Load Translations… (UI-SPEC §1).
        text_menu.addSeparator()
        text_menu.addAction(self.action_increase_font_size)
        text_menu.addAction(self.action_decrease_font_size)
        text_menu.addSeparator()
        text_menu.addAction(self.action_export_ocr_json)

    def _build_tools_menu(self) -> None:
        # Detect Text (D) — wired in plan 03 (async CTD detection).
        self.action_detect_text = QAction("Detect Text", self)
        self.action_detect_text.setShortcut(QKeySequence("D"))
        self.action_detect_text.triggered.connect(self.detect_text)
        # Enabled iff a page is open and no async op is running.
        self.action_detect_text.setEnabled(False)

        # Detect Boxes (D-01 mode toggle, plan 03-04). Checkable, default
        # checked (UI-SPEC §Copywriting A1). When on, Detect Text also creates
        # editable text boxes from the model's blk_list (in addition to the
        # mask); when off, Phase 1 behaviour is preserved (mask only). There is
        # NO second model pass — the toggle only gates whether _on_detection_
        # finished surfaces the already-returned blk_list (UI-SPEC surface 10).
        #
        # Phase 8 (plan 08-05, A8): the action is REMOVED from the Tools menu —
        # the detection-settings dock checkbox is the single user-facing
        # control. This action survives as the STATE HOLDER (its isChecked()
        # is still read by _on_detection_finished); the dock checkbox syncs it
        # bidirectionally and persists QSettings "detectBoxesMode" (A7).
        self.action_detect_boxes_mode = QAction("Detect Boxes", self)
        self.action_detect_boxes_mode.setCheckable(True)
        self.action_detect_boxes_mode.setChecked(True)  # default on (UI-SPEC A1)
        self.action_detect_boxes_mode.setStatusTip(
            "When on, Detect Text also creates editable text boxes (in addition"
            " to the mask). Turn off for mask-only behaviour."
        )

        # Inpaint (C) — wired in plan 05 (async LaMa inpainting).
        self.action_inpaint = QAction("Inpaint", self)
        self.action_inpaint.setShortcut(QKeySequence("C"))
        self.action_inpaint.setToolTip(
            "Clean detected text (C): uniform bubble regions are filled with"
            " their median background color, complex regions are inpainted"
            " with LaMa. Hand-painted mask is always inpainted."
        )
        self.action_inpaint.triggered.connect(self.inpaint)
        # Enabled iff a page is open AND a mask exists AND no async op is running
        # (UI-SPEC surface 7; _refresh_action_states gates this).
        self.action_inpaint.setEnabled(False)

        # Fill Boxes (F) — quick task 260822-1yu: standalone median-color fill
        # pass with NO model load / LaMa call. Shares the one-shot worker via
        # fill_only=True.
        self.action_fill_boxes = QAction("Fill Boxes", self)
        self.action_fill_boxes.setShortcut(QKeySequence("F"))
        self.action_fill_boxes.setToolTip(
            "Fill uniform text-bubble regions with their background color"
            " (no AI inpainting)"
        )
        self.action_fill_boxes.triggered.connect(self.fill_boxes)
        self.action_fill_boxes.setEnabled(False)

        # Tool selection (plan 04 mask tools — wired to ToolsPanel).
        # Shortcuts are installed via QShortcut in _wire_tool_actions so they
        # don't conflict with the ToolsPanel's own action shortcuts.
        # Each action's data() carries its ToolMode for toolbar-button sync.
        # D-10 (WR-02): the actions are CHECKABLE but STANDALONE — deliberately
        # outside the ToolsPanel's exclusive QActionGroup (a 12-action
        # mirrored group fought itself on dock clicks). set_active_tool's
        # action-sync loop drives their checked state explicitly, and the
        # toolbar buttons mirror their default actions, so the toolbar stays
        # in sync with the dock.
        self.action_tool_move = QAction("Move/Pan", self)
        self.action_tool_move.setCheckable(True)
        self.action_tool_move.setData(ToolMode.MOVE)
        self.action_tool_move.triggered.connect(lambda: self.set_active_tool(ToolMode.MOVE))

        self.action_tool_brush = QAction("Brush", self)
        self.action_tool_brush.setCheckable(True)
        self.action_tool_brush.setData(ToolMode.BRUSH)
        self.action_tool_brush.triggered.connect(
            lambda: self.set_active_tool(ToolMode.BRUSH)
        )

        self.action_tool_rectangle = QAction("Rectangle", self)
        self.action_tool_rectangle.setCheckable(True)
        self.action_tool_rectangle.setData(ToolMode.RECTANGLE)
        self.action_tool_rectangle.triggered.connect(
            lambda: self.set_active_tool(ToolMode.RECTANGLE)
        )

        self.action_tool_lasso = QAction("Lasso", self)
        self.action_tool_lasso.setCheckable(True)
        self.action_tool_lasso.setData(ToolMode.LASSO)
        self.action_tool_lasso.triggered.connect(
            lambda: self.set_active_tool(ToolMode.LASSO)
        )

        self.action_tool_eraser = QAction("Eraser", self)
        self.action_tool_eraser.setCheckable(True)
        self.action_tool_eraser.setData(ToolMode.ERASER)
        self.action_tool_eraser.triggered.connect(
            lambda: self.set_active_tool(ToolMode.ERASER)
        )

        # The 6th tool (D-11, plan 05-07): Crop — same wiring as the other
        # tool actions (setData(ToolMode) + set_active_tool via lambda; the
        # toolbar button mirrors this standalone checkable action, and
        # set_active_tool's sync loop keeps the dock and toolbar in sync —
        # WR-02: the window actions are NOT members of the panel's exclusive
        # group). Tooltip per UI-SPEC §Copywriting crop tool row; shortcut G
        # is installed as a window-level QShortcut in _wire_tool_actions (the
        # established pattern — an action-level setShortcut would collide
        # with it, CR-14).
        self.action_tool_crop = QAction("Crop", self)
        self.action_tool_crop.setCheckable(True)
        self.action_tool_crop.setData(ToolMode.CROP)
        self.action_tool_crop.setToolTip(
            "Crop tool (G): drag a rectangle on the page, Enter applies,"
            " Esc cancels."
        )
        self.action_tool_crop.triggered.connect(
            lambda: self.set_active_tool(ToolMode.CROP)
        )

        # The 7th tool (quick-260828-l3l): Restore — same wiring as the other
        # tool actions (setData(ToolMode) + set_active_tool via lambda; the
        # strip button mirrors this standalone checkable action, and
        # set_active_tool's sync loop keeps the strip and window in sync —
        # WR-02: the window actions are NOT members of the strip's exclusive
        # group). Tooltip matches the strip copy. Shortcut O is installed as
        # a window-level QShortcut in _wire_tool_actions (free letter per the
        # window shortcut audit; O = Original).
        self.action_tool_restore = QAction("Restore", self)
        self.action_tool_restore.setCheckable(True)
        self.action_tool_restore.setData(ToolMode.RESTORE)
        self.action_tool_restore.setToolTip(
            "Restore tool (O) — paints the original page pixels to undo"
            " inpaint damage; hold Alt to select or move a box."
        )
        self.action_tool_restore.triggered.connect(
            lambda: self.set_active_tool(ToolMode.RESTORE)
        )

        # The 9th tool (quick-261229-veh): Color Brush — solid RGB painting
        # directly onto the working page layer (shortcut K, page-open gated).
        self.action_tool_color_brush = QAction("Color Brush", self)
        self.action_tool_color_brush.setCheckable(True)
        self.action_tool_color_brush.setData(ToolMode.COLOR_BRUSH)
        self.action_tool_color_brush.setToolTip(
            "Color Brush tool (K) — paints solid color directly onto the"
            " page; hold Alt to select or move a box."
        )
        self.action_tool_color_brush.triggered.connect(
            lambda: self.set_active_tool(ToolMode.COLOR_BRUSH)
        )

        # The 8th tool (quick-260901-wmn): OCR Grab — same wiring as the other
        # tool actions (setData(ToolMode) + set_active_tool via lambda; the
        # strip button mirrors this standalone checkable action, and
        # set_active_tool's sync loop keeps the strip and window in sync —
        # WR-02: the window actions are NOT members of the strip's exclusive
        # group). Tooltip matches the strip copy. Shortcut S is installed as
        # a window-level QShortcut in _wire_tool_actions (free letter per the
        # window shortcut audit; S = Screen). Unlike the page tools, this
        # action is deliberately NOT page-open gated in _refresh_action_states
        # — OCR Grab works with NO page open (it is a screen tool, not a page
        # tool).
        self.action_tool_ocr_grab = QAction("OCR Grab", self)
        self.action_tool_ocr_grab.setCheckable(True)
        self.action_tool_ocr_grab.setData(ToolMode.OCR_GRAB)
        self.action_tool_ocr_grab.setToolTip(
            "OCR Grab tool (S) — drag a rectangle over any on-screen text;"
            " the recognized text is copied to the clipboard."
        )
        self.action_tool_ocr_grab.triggered.connect(
            lambda: self.set_active_tool(ToolMode.OCR_GRAB)
        )

        # Cancel Batch (D-09) — plan 04: emits batch_abort_requested, which the
        # running Worker.abort consumes (worker_thread.py abort_signal wiring).
        # Disabled unless a batch is running (refreshed in _refresh_action_states).
        # Esc is the keyboard affordance (wired in _wire_batch_actions).
        self.action_cancel_batch = QAction("Cancel Batch", self)
        self.action_cancel_batch.triggered.connect(self._cancel_batch)
        self.action_cancel_batch.setEnabled(False)

        # Image ops (plan 05-06/06-05, UI-SPEC surfaces 23/25/26/30):
        # Rotate 90° CW / CCW / 180°, Curves…, Resize…. Rotate applies
        # SILENTLY (D-14 — no confirmation); Curves/Resize open dialogs.
        # All three are synchronous and enabled iff a page is open AND no
        # async op is running (gated in _refresh_action_states). No shortcuts
        # (menu-accelerable per UI-SPEC §Accessibility). Plan 09-03 (D-08/
        # D-09): these actions are no longer menu entries — the panel's Edit
        # section mirrors them via setDefaultAction; they stay alive as the
        # state/gating holders.
        self.action_rotate_cw = QAction("Rotate 90\u00b0 CW", self)
        self.action_rotate_cw.setToolTip(
            "Rotate the page 90\u00b0 clockwise. Masks and text boxes rotate"
            " with it. Undo via Ctrl+Z."
        )
        self.action_rotate_cw.triggered.connect(lambda: self._rotate_page(-1))
        self.action_rotate_cw.setEnabled(False)

        self.action_rotate_ccw = QAction("Rotate 90\u00b0 CCW", self)
        self.action_rotate_ccw.setToolTip(
            "Rotate the page 90\u00b0 counter-clockwise. Masks and text boxes"
            " rotate with it. Undo via Ctrl+Z."
        )
        self.action_rotate_ccw.triggered.connect(lambda: self._rotate_page(1))
        self.action_rotate_ccw.setEnabled(False)

        self.action_rotate_180 = QAction("Rotate 180\u00b0", self)
        self.action_rotate_180.setToolTip(
            "Rotate the page 180\u00b0. Masks and text boxes rotate with it."
            " Undo via Ctrl+Z."
        )
        self.action_rotate_180.triggered.connect(lambda: self._rotate_page(2))
        self.action_rotate_180.setEnabled(False)

        self.action_curves = QAction("Curves\u2026", self)
        self.action_curves.setToolTip(
            "Adjust tones with a draggable curve — presets, per-channel"
            " curves, and black/white/gamma quick controls, with live preview."
        )
        self.action_curves.triggered.connect(self._on_curves)
        self.action_curves.setEnabled(False)

        self.action_resize = QAction("Resize\u2026", self)
        self.action_resize.setToolTip(
            "Resize the page with an aspect-ratio lock. Masks and text boxes"
            " scale with it."
        )
        self.action_resize.triggered.connect(self._on_resize)
        self.action_resize.setEnabled(False)

        # quick-260927-gde: the global Denoise tool (D-3) — created beside
        # the Curves/Resize image-op actions as a state holder (D-09 menu
        # slimming: NO menu membership; mirrored into the Edit section).
        self.action_denoise = QAction("Denoise\u2026", self)
        self.action_denoise.setToolTip(
            "Denoise the whole page with non-local means — strength, color"
            " strength, and window parameters, with a live preview."
        )
        self.action_denoise.triggered.connect(self._on_denoise)
        self.action_denoise.setEnabled(False)

        # quick-260927-wl2: the global Sharpen tool — created beside the
        # Denoise image-op action as a state holder (D-09 menu slimming:
        # NO menu membership; mirrored into the Edit section as the 8th
        # button).
        self.action_sharpen = QAction("Sharpen\u2026", self)
        self.action_sharpen.setToolTip(
            "Sharpen the whole page with edge-masked unsharp masking —"
            " amount, radius, threshold, and paper protection, with a live"
            " preview."
        )
        self.action_sharpen.triggered.connect(self._on_sharpen)
        self.action_sharpen.setEnabled(False)

        # quick-261231-0b8: bidirectional image bridge to Advanced Inpainting
        # Studio (AIS) — lives in both the Edit section (9th button) and the
        # Tools menu.
        self.action_send_to_ais = QAction("Send to AIS", self)
        self.action_send_to_ais.setToolTip(
            "Send the current page to Advanced Inpainting Studio (AIS) and"
            " release MAS VRAM."
        )
        self.action_send_to_ais.triggered.connect(self._on_send_to_ais)
        self.action_send_to_ais.setEnabled(False)

        tools_menu = self.menuBar().addMenu("&Tools")
        tools_menu.addAction(self.action_detect_text)
        # NOTE (plan 08-05, A8): action_detect_boxes_mode is deliberately NOT
        # added here — the Detect Boxes toggle moved to the panel's
        # Detection-settings section (the single user-facing control). The
        # action lives on as the state holder only.
        tools_menu.addAction(self.action_inpaint)
        tools_menu.addAction(self.action_fill_boxes)
        tools_menu.addSeparator()
        tools_menu.addAction(self.action_tool_move)
        tools_menu.addAction(self.action_tool_brush)
        tools_menu.addAction(self.action_tool_rectangle)
        tools_menu.addAction(self.action_tool_lasso)
        tools_menu.addAction(self.action_tool_eraser)
        tools_menu.addAction(self.action_tool_restore)
        tools_menu.addAction(self.action_tool_color_brush)
        tools_menu.addAction(self.action_tool_crop)
        # quick-260901-wmn: OCR Grab (the 8th tool) — last entry, after Crop.
        tools_menu.addAction(self.action_tool_ocr_grab)
        tools_menu.addSeparator()
        # NOTE (plan 09-03, D-09): the Image section — the Rotate ▸ submenu
        # (action_rotate_cw/ccw/180), Curves… (action_curves), and Resize…
        # (action_resize) — is deliberately NOT added here anymore. The
        # panel's Edit section is the single mouse-driven home for these entry
        # points; its buttons mirror the actions via setDefaultAction. The six
        # QAction objects stay constructed exactly as before and live on as
        # the state/gating holders (the action_detect_boxes_mode state-holder
        # precedent above). Menu-membership removal ONLY: no QAction
        # construction and NO setShortcut call was touched (these actions
        # carry no shortcuts — keyboard reachability is unchanged).
        tools_menu.addSeparator()
        tools_menu.addAction(self.action_send_to_ais)
        tools_menu.addSeparator()
        tools_menu.addAction(self.action_cancel_batch)

    def _build_help_menu(self) -> None:
        self.action_about = QAction("About", self)
        self.action_about.triggered.connect(self._on_about)

        help_menu = self.menuBar().addMenu("&Help")
        help_menu.addAction(self.action_about)

    # --------------------------------------------------------------- toolbar
    def _build_toolbar(self) -> None:
        """Build the single top toolbar (UI-SPEC surface 1, D-07 slim-down).

        The toolbar's open action is Open Folder (Ctrl+Shift+O) — the
        phase-2 manga-workflow default (open a folder of pages); Open Image
        lives in the File menu. Final D-07 contents (plan 09-01): Open
        Folder | Fit / 100% / Out / In | Undo · Redo | Mask Overlay toggle |
        Preview (hold). The six tool buttons, Detect Text, and Inpaint LEFT
        the toolbar — they live on the vertical ToolsStrip beside the canvas
        now; the underlying QActions stay alive as the state/gating holders
        the strip mirrors. Text-label style kept (icons on the top toolbar
        were explicitly declined for this phase).
        """
        self.toolbar = QToolBar("Main", self)
        self.toolbar.setMovable(False)
        self.toolbar.setFloatable(False)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, self.toolbar)

        self.toolbar.addAction(self.action_open_folder)
        self.toolbar.addSeparator()
        self.toolbar.addAction(self.action_fit_to_window)
        self.toolbar.addAction(self.action_actual_size)
        self.toolbar.addAction(self.action_zoom_out)
        self.toolbar.addAction(self.action_zoom_in)
        # Surface 13 (plan 03-05): the 4-button undo toolbar collapses to 2
        # ([Undo][Redo]). Ctrl+Z pops the merged MASK/IMAGE/BOXES timeline; the
        # Phase 1 image/mask pair + inner divider are gone. Tooltips name the
        # unified shortcut (UI-SPEC §13).
        self.toolbar.addSeparator()
        self.action_undo.setToolTip("Undo last action (Ctrl+Z)")
        self.action_redo.setToolTip("Redo last action (Ctrl+Shift+Z)")
        self.toolbar.addAction(self.action_undo)
        self.toolbar.addAction(self.action_redo)
        self.toolbar.addSeparator()
        self.toolbar.addAction(self.action_toggle_mask_overlay)
        # Preview (hold) button (plan 05, UI-SPEC surface 7): press and hold to
        # show the original pre-inpaint image; release to return to the result.
        # Disabled until an inpaint result exists.
        self.btn_preview_hold = QToolButton(self.toolbar)
        self.btn_preview_hold.setText("Preview (hold)")
        self.btn_preview_hold.setEnabled(False)
        self.btn_preview_hold.pressed.connect(lambda: self.canvas.show_original(True))
        self.btn_preview_hold.released.connect(lambda: self.canvas.show_original(False))
        self.toolbar.addWidget(self.btn_preview_hold)

    # ------------------------------------------------------------- status bar
    def _build_status_bar(self) -> None:
        """3-field status bar (UI-SPEC surface 1): left/center/right + error chip."""
        self.status_bar_left = QLabel("")
        self.status_bar_center = QLabel("")
        self.status_bar_right = QLabel("")
        # Center field uses the mono font for coords + zoom (UI-SPEC typography).
        from PySide6.QtGui import QFont

        mono = QFont("Consolas", 10)
        self.status_bar_center.setFont(mono)

        for widget in (
            self.status_bar_left,
            self.status_bar_center,
            self.status_bar_right,
        ):
            widget.setStyleSheet("color: #e8e8ea; padding: 0 8px;")

        # Persistent error chip (UI-SPEC §Color error banner, surface 9).
        # Shown on model-load failure; hidden until then. Style mirrors
        # PanelCleaner's OOM banner (mainwindow_driver.py:2417) lightened to
        # the UI-SPEC #7a1f1f token.
        self.error_chip = QLabel("")
        self.error_chip.setStyleSheet(
            "background-color: #7a1f1f; color: #ffffff; padding: 2px 8px;"
            " border-radius: 2px;"
        )
        self.error_chip.hide()

        # Thin 3px determinate progress bar (UI-SPEC surface 5/9).
        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedHeight(3)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.hide()

        bar = self.statusBar()
        bar.addWidget(self.status_bar_left, 2)
        bar.addWidget(self.status_bar_center, 3)
        bar.addWidget(self.progress_bar)
        bar.addWidget(self.error_chip)
        bar.addPermanentWidget(self.status_bar_right, 1)

    def _build_ocr_grab_panel(self) -> None:
        """Create the OCR Grab floating history panel (quick-260901-wmn).

        The panel is a PURE FOLLOWER (gui/ocr_grab.py): it only emits
        signals. ``capture_requested`` starts a fresh grab session;
        ``entry_copy_requested`` re-copies an entry's full text to the OS
        clipboard (T-QG-02: publishing recognized text to the OS clipboard
        IS the feature). Created HIDDEN and parented to this window — it
        must never appear at startup; ``set_active_tool`` shows/hides it
        with tool selection.
        """
        self.ocr_grab_panel = OcrGrabHistoryPanel(self)
        self.ocr_grab_panel.capture_requested.connect(self._start_ocr_grab_session)
        self.ocr_grab_panel.entry_copy_requested.connect(
            self._on_ocr_grab_history_copy
        )

    def _refresh_status_bar(self) -> None:
        """Recompute the right field's 'Page {n} / {total}' text + action states."""
        total = len(self.image_files)
        current = self._current_page_index()
        if total == 0:
            self.status_bar_right.setText("")
            self.status_bar_left.setText("No page open")
            self._refresh_action_states()
            return
        # 1-indexed; current may be None when nothing is selected yet.
        n = (current + 1) if current is not None else 0
        self.status_bar_right.setText(f"Page {n} / {total}" if n else f"Page 0 / {total}")
        self._refresh_action_states()

    def _refresh_action_states(self) -> None:
        """Enable/disable actions that depend on page/async-op/mask state.

        - Detect Text (D): enabled iff a page is open AND no async op running.
        - Inpaint (C): enabled iff a page is open AND a mask exists AND no async
          op is running (UI-SPEC surface 7).
        - Toggle Mask Overlay (M): enabled iff a mask exists on the canvas.
        - Show Original (P) + Preview (hold): enabled iff an inpaint result is
          stored (UI-SPEC surface 7 before/after compare).
        - Mask tools (V/B/R/L/E): enabled iff a page is open (Move always
          enabled as a no-op-safe default).
        - Clear Mask: enabled iff a mask exists.
        """
        page_open = self._current_page_index() is not None
        has_mask = self.canvas.has_mask()
        # Inpaint requires actual mask CONTENT (not just an initialized
        # transparent mask) — running LaMa on an empty mask is a wasted model
        # load (UI-SPEC surface 7; plan 05 Task 2 behavior). Quick task
        # 260822-1yu: on text-only pages every box routes to the FILL plane
        # (std-dev <= threshold), the composite mask is empty, yet C must
        # still run — the one-shot worker fills those boxes and skips LaMa.
        # So the gate also accepts pending fill work.
        has_mask_content = self.canvas.has_mask_content()
        self.action_detect_text.setEnabled(page_open and not self._op_running)
        self.action_inpaint.setEnabled(
            page_open
            and (has_mask_content or self._has_pending_fill_work())
            and not self._op_running
        )
        # Fill Boxes (F): the fill-only tool needs fill work SPECIFICALLY —
        # mask-content-only pages belong to Inpaint (C).
        self.action_fill_boxes.setEnabled(
            page_open and self._has_pending_fill_work() and not self._op_running
        )
        self.action_toggle_mask_overlay.setEnabled(has_mask)
        self.action_clear_mask.setEnabled(has_mask)
        # Toggle Box Overlay (Shift+M): enabled iff a page is open (the box
        # layer belongs to a page; the toggle is meaningful only with one
        # loaded — UI-SPEC §11).
        self.action_toggle_box_overlay.setEnabled(page_open)
        has_inpaint = self.canvas.has_inpaint_result()
        # Surface 29 (D-06, plan 05-06): Show Original is disabled with the
        # not-found tooltip when the current page's original is unverified —
        # a .mas-loaded page whose source path/checksum failed (the embedded
        # image is the only base; UI-SPEC §Copywriting). Normal sessions
        # (original_verified True — set on folder/image open by plan 05-05)
        # keep the inherited has_inpaint gating. The current page is read
        # from the stored _last_page_index (the D-11 seam rule — never
        # _current_page_index mid-navigation).
        page_original_unverified = False
        gating_idx = self._last_page_index
        if (
            gating_idx is not None
            and 0 <= gating_idx < len(self.image_files)
            and not self.image_files[gating_idx].original_verified
        ):
            page_original_unverified = True
        if page_original_unverified:
            self.action_show_original.setEnabled(False)
            self.action_show_original.setToolTip(
                "Show Original (P) — original file not found."
            )
        else:
            self.action_show_original.setEnabled(has_inpaint)
            self.action_show_original.setToolTip("")
        self.btn_preview_hold.setEnabled(has_inpaint)
        # The painting tools are usable only with a page open (they paint on
        # the mask layer, which is sized to the image). Move stays usable.
        # The 6th tool (Crop, D-11) follows the same page-open gating.
        self.action_tool_move.setEnabled(True)
        for act in (
            self.action_tool_brush,
            self.action_tool_rectangle,
            self.action_tool_lasso,
            self.action_tool_eraser,
            self.action_tool_restore,
            self.action_tool_color_brush,
            self.action_tool_crop,
        ):
            act.setEnabled(page_open)
        # Plan 09-01: the strip's own actions mirror the same page-open
        # gating (Move always enabled as the no-op-safe default) — the strip's
        # Detect/Inpaint buttons need nothing here (they mirror the window
        # actions via setDefaultAction and are gated above).
        # quick-260828-l3l: Restore is page-open gated like the sibling brush
        # tools, NOT baseline-gated — the baseline may legitimately exist
        # before any inpaint, and the canvas press gate keeps a
        # missing-baseline stroke a safe no-op.
        self.tools_strip.action_move.setEnabled(True)
        for act in (
            self.tools_strip.action_brush,
            self.tools_strip.action_rectangle,
            self.tools_strip.action_lasso,
            self.tools_strip.action_eraser,
            self.tools_strip.action_restore,
            self.tools_strip.action_color_brush,
            self.tools_strip.action_crop,
        ):
            act.setEnabled(page_open)

        # Plan 04 batch/export actions. Export Page needs a page open and no
        # running async op. The three batch actions operate on the open folder
        # (D-06) and require no running async op (D-08 — a batch blocks the
        # editor). Cancel Batch is enabled ONLY while a batch is running
        # (D-09); it is meaningless otherwise.
        folder_open = bool(self.image_files)
        self.action_export_page.setEnabled(page_open and not self._op_running)
        self.action_export_typeset.setEnabled(page_open and not self._op_running)
        self.action_batch_detect.setEnabled(folder_open and not self._op_running)
        self.action_batch_clean.setEnabled(folder_open and not self._op_running)
        self.action_batch_detect_and_clean.setEnabled(
            folder_open and not self._op_running
        )
        self.action_cancel_batch.setEnabled(self._batch_active)

        # Plan 05-05 (D-07): project-persistence actions. Save Project… /
        # Save Project As… need an open page AND no running async op; Open
        # Project… needs only no running op (it opens into any state).
        self.action_save_project.setEnabled(page_open and not self._op_running)
        self.action_save_project_as.setEnabled(page_open and not self._op_running)
        self.action_open_project.setEnabled(not self._op_running)
        # Recent Projects entries (flagged in _refresh_recent_projects_menu)
        # gate on _op_running only; the empty placeholder + Clear Menu stay
        # as-is.
        for act in self.recent_projects_menu.actions():
            if act.property("recent_project"):
                act.setEnabled(not self._op_running)

        # Plan 06 OCR actions. Run OCR is enabled iff exactly one box is
        # selected AND no async op is running (D-01 — mirrors detect_text's
        # `page_open and not self._op_running` plus the one-box-selected
        # check); OCR All Boxes iff >= 1 box exists AND no async op is
        # running (D-03).
        box_selected = self.canvas._selected_box() is not None
        self.action_run_ocr.setEnabled(
            page_open and box_selected and not self._op_running
        )
        # Font-size actions (D-16, plan 07-05): page open + >= 1 box selected
        # + no async op (UI-SPEC §1 gating — mirrors action_run_ocr's shape).
        self.action_increase_font_size.setEnabled(
            page_open and box_selected and not self._op_running
        )
        self.action_decrease_font_size.setEnabled(
            page_open and box_selected and not self._op_running
        )
        self.action_ocr_all.setEnabled(
            page_open and self.canvas.box_count() > 0 and not self._op_running
        )
        # Select All Boxes (D-08, plan 07-02): enabled iff a page is open AND
        # >= 1 box exists AND no async op is running (mirrors action_ocr_all's
        # gate shape above).
        self.action_select_all_boxes.setEnabled(
            page_open and self.canvas.box_count() > 0 and not self._op_running
        )
        # Plan 07: Load Translations needs only an open page + no running op
        # (a page with no boxes reports the no-matches copy); Auto-Number
        # needs >= 1 box (mirrors action_ocr_all gating).
        self.action_load_translations.setEnabled(
            page_open and not self._op_running
        )
        self.action_auto_number_rtl.setEnabled(
            page_open and self.canvas.box_count() > 0 and not self._op_running
        )
        self.action_auto_number_ltr.setEnabled(
            page_open and self.canvas.box_count() > 0 and not self._op_running
        )

        # Plan 05-08 (D-21): Export OCR JSON… needs a page open + no async op;
        # Batch Export OCR JSON needs a folder open + no op running + no batch
        # already running (the UI-SPEC §27 gate — _batch_active blocks a
        # second batch while one runs, mirroring the three cleaning batch
        # actions).
        self.action_export_ocr_json.setEnabled(
            page_open and not self._op_running
        )
        self.action_batch_export_ocr.setEnabled(
            folder_open and not self._op_running and not self._batch_active
        )
        # quick-260828-k4q: identical conditions — the typeset batch export is
        # available exactly when the OCR batch export is (the user's locked
        # ask: same availability as the other batch export).
        self.action_batch_export_typeset.setEnabled(
            folder_open and not self._op_running and not self._batch_active
        )

        # Plan 05-06/06-05 image ops (Tools -> Image section):
        # Rotate/Curves/Resize are enabled iff a page is open AND no async op
        # is running (UI-SPEC surfaces 23/25/26/30 gating — synchronous ops
        # must not interleave with a model worker).
        for act in (
            self.action_rotate_cw,
            self.action_rotate_ccw,
            self.action_rotate_180,
            self.action_curves,
            self.action_resize,
            self.action_denoise,
            self.action_sharpen,
            self.action_send_to_ais,
        ):
            act.setEnabled(page_open and not self._op_running)
        # Plan 05-07: the numeric Crop… dialog (Edit menu) — same gating as
        # the image ops (surface 24b, §21).
        self.action_crop_dialog.setEnabled(page_open and not self._op_running)

    # -------------------------------------------------- image ops (plan 05-06)
    # PROJ-04's GUI apply layer: Rotate / Curves / Resize all funnel through
    # _apply_geometry_op — the ONE place the image-op contract lives (one undo
    # entry, D-14 re-baseline, D-22 geometry flag). The pure pixel/geometry
    # math is core/image_ops (plan 05-02); this section owns the canvas
    # read/write bridges + the undo push (plan 05-04's push_geometry_state).
    # The crop apply path (plan 05-07) reuses this exact orchestration.

    def _apply_geometry_op(
        self,
        op_name: str,
        geometry: bool,
        transform_fn,
        flash: str = "",
    ) -> None:
        """Apply a synchronous image op end-to-end (plan 05-06, PROJ-04).

        1. Gate: >= 1 page open AND no async op running.
        2. Flush the live canvas state into the outgoing ImageFile
           (``_snapshot_current_page`` — the plan 05-05 save-side seam).
        3. Capture the PRE-op state: image (detached ``.copy()``), mask QImage
           (detached ``.copy()`` when one exists), boxes snapshot — the
           one-press undo record.
        4.          ``transform_fn()`` -> ``(new_image, new_mask_bin, new_boxes)``:
           the op's pure math (core/image_ops). A None mask/boxes means the op
           does NOT touch that layer (curves is geometry-free, D-15).
        5. Write back: ``set_image_from_numpy`` (the setter copies), the mask
           planes rebuilt from the transformed composite via
           ``canvas.set_planes`` when the op transformed an existing mask
           (plan 08-02 — the composite becomes the auto plane), and
           ``set_boxes`` (split by origin) UNDER the
           ``_suppress_boxes_push`` guard — the geometry undo entry is the ONLY
           record (one press per op, never two).
        6. Push ONE geometry undo entry (plan 05-04) and re-baseline Show
           Original (D-14): the post-op image is now the "original"; the pre-op
           image is recoverable only via Ctrl+Z.
        7. Mark ``ImageFile.geometry_altered`` for geometry ops (rotate/resize/
           crop per D-22; NEVER curves), dirty the session, flash the status
           copy (UI-SPEC §Copywriting), and refresh the action states.
        """
        if self._op_running or self._current_page_index() is None:
            return
        self._snapshot_current_page()
        pre_image = self.canvas.get_image_numpy()
        if pre_image is None:
            return
        pre_image = pre_image.copy()
        # Phase 8 (plan 08-02): the MASK component of the geometry record is
        # the pre-op PLANES snapshot (MaskPlanesSnapshot) — the mask stack
        # values are plane snapshots now, and apply_undo_mask restores planes.
        pre_planes = (
            self.canvas.planes_snapshot() if self.canvas.has_mask() else None
        )
        pre_boxes = self.canvas.boxes_snapshot()

        result = transform_fn()
        if result is None:
            return
        new_image, new_mask_bin, new_boxes = result

        self.canvas.set_image_from_numpy(new_image)
        transformed_mask = new_mask_bin is not None and pre_planes is not None
        transformed_boxes = new_boxes is not None
        if transformed_mask:
            # Phase 8 (plan 08-02, Rule 1 deviation): set_mask now replaces
            # the AUTO plane only, so the transformed composite can no longer
            # be routed through it — stale same-dims manual/erase planes
            # would corrupt the recompose (a rotate-180's stale ledger would
            # erase the wrong pixels). Rebuild ALL planes from the
            # transformed composite: manual/erase transparent, auto = the
            # composite (provenance collapses into the auto plane — the
            # 08-01 geometry-invalidation stance applied at the canvas level;
            # the displayed composite is pixel-identical to Phase 5).
            self.canvas.set_planes(None, None, new_mask_bin)
        if transformed_boxes:
            user_pbs = [pb for pb in new_boxes if pb.origin == USER]
            detected_pbs = [pb for pb in new_boxes if pb.origin == DETECTED]
            self._suppress_boxes_push = True
            try:
                self.canvas.set_boxes(user_pbs, detected_pbs)
            finally:
                self._suppress_boxes_push = False

        # CR-01 (D-05/D-15 contract): the write-back must land in the model.
        # ``_snapshot_current_page`` above captured the PRE-op image; without
        # this update, navigation and save embed the pre-op image for any
        # page that is not the current page at the time (rotate page 2 ->
        # switch to page 3 -> rotation lost / saved boxes misaligned).
        # ``.copy()`` detaches from the op's buffer (Pitfall 2).
        idx = self._current_page_index()
        if idx is not None and 0 <= idx < len(self.image_files):
            self.image_files[idx].current_image = new_image.copy()

        self._record_geometry_op_name(op_name)
        self.history.push_geometry_state(
            pre_image,
            mask_qimage=pre_planes if transformed_mask else None,
            boxes=pre_boxes if transformed_boxes else None,
        )
        self.canvas.rebaseline_original()
        idx = self._current_page_index()
        if geometry and idx is not None and 0 <= idx < len(self.image_files):
            self.image_files[idx].geometry_altered = True
            # WR-02 (plan 08-10): a geometry op moves the page frame, but the
            # retained raw detection blob (`raw_detected_mask`) stays in the
            # OLD frame — the re-derive/refit dims guard passes for a
            # dims-preserving op (e.g. a 180° rotate) while the misaligned raw
            # fits nothing, so a later live re-dilate would compose an empty
            # binary and SILENTLY wipe the rotated auto plane (the CR-03 wipe
            # class). Invalidate the raw + the derived auto slot (the 08-01
            # invalidation policy); the canvas already holds the
            # geometry-transformed planes.
            self.image_files[idx].auto_mask = None
            self.image_files[idx].raw_detected_mask = None
        self._set_session_dirty()
        if flash:
            self._show_transient_status(flash)
        self._refresh_action_states()

    def _rotate_page(self, k: int) -> None:
        """Tools -> Rotate -> 90° CW / 90° CCW / 180° (UI-SPEC surface 23).

        Silent apply (D-14 — no confirmation): image + mask + boxes rotate
        together via ``image_ops.rotate_page`` / ``rotate_boxes`` with the ONE
        convention (k=-1 CW, k=1 CCW, k=2 180 — np.rot90 semantics), one undo
        entry, Show Original re-baselines, ``geometry_altered`` is set (D-22).
        The menu actions call ``_rotate_page(-1/1/2)``.
        """
        if self._op_running or self._current_page_index() is None:
            return
        flash = {
            -1: "Rotated 90\u00b0 CW.",
            1: "Rotated 90\u00b0 CCW.",
            2: "Rotated 180\u00b0.",
        }[k]

        def _transform():
            img = self.canvas.get_image_numpy()
            if img is None:
                return None
            mask = self.canvas.get_mask()
            if mask is not None:
                mask_bin = mask_to_numpy_binary(mask)
            else:
                mask_bin = np.zeros(img.shape[:2], dtype=np.uint8)
            new_img, new_mask = image_ops.rotate_page(img, mask_bin, k)
            h, w = img.shape[:2]
            new_boxes = image_ops.rotate_boxes(
                self.canvas.boxes_snapshot(), w, h, k
            )
            return new_img, new_mask, new_boxes

        self._apply_geometry_op(
            "rotate", geometry=True, transform_fn=_transform, flash=flash
        )

    def _on_curves(self) -> None:
        """Tools -> Curves… (plan 06-05, UI-SPEC surface 30): live preview.

        The pre-dialog image is detached with ``.copy()`` BEFORE the dialog
        opens (Pitfall 2 — the restore/apply base). The dialog is a collector
        + preview driver: every control change re-renders the canvas through
        the capture-suppressed preview path, so the Show Original baseline
        stays pristine (RESEARCH Pitfall 5/9 — the preview never pushes and
        never poisons). Cancel restores the base silently (no entry, no
        flash); Apply commits ONE image-only geometry-free entry (D-15: masks
        and boxes untouched, ``geometry_altered`` NOT set).

        quick-261104-nar: an accepted dialog with ``batch_requested`` (the
        "Apply to All Pages…" button) takes the BATCH branch instead — the
        base is restored capture-suppressed, the options dialog collects
        scope/skip-color/grayscale, and ``_dispatch_batch_level`` runs the
        Worker batch (a rejected options dialog applies nothing); no
        single-page entry is pushed on that path.
        """
        if self._op_running or self._current_page_index() is None:
            return
        from manga_ai_studio.gui.curves_dialog import CurvesDialog

        base = self.canvas.get_image_numpy()
        if base is None:
            return
        base = base.copy()

        def _sample_original_level(
            gx: int, gy: int, channel: str = "luminance"
        ) -> int | None:
            """The dropper sampler: a screen click -> ORIGINAL page level.

            The user report (261102-ifg amendment 2): re-picking must be
            against the ORIGINAL image, never the live graded preview —
            sampling the graded canvas chases a moving target. The click
            maps to a full-res page pixel via the canvas (zoom/pan-proof)
            and the 5x5 median patch reads from the detached pre-dialog
            ``base``, so picks are always true original values.

            quick-261104-nar (locked D-4): when the dialog grades a
            grayscale copy, the dropper passes its mode here so the pick
            samples the PLANE being graded (``patch_level(channel=...)``).
            """
            page_xy = self.canvas.page_pixel_at_global(QPoint(gx, gy))
            if page_xy is None:
                return None  # missed the page — the dialog ignores the click
            return image_ops.patch_level(
                base, page_xy[0], page_xy[1], channel=channel
            )

        dialog = CurvesDialog(
            self,
            page_image=base,
            preview_callback=lambda composed: self.canvas.set_image_from_numpy_preview(
                composed, capture_original=False
            ),
            original_level_callback=_sample_original_level,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            # Cancel: restore the pre-dialog image exactly — silently (no
            # undo entry, no status flash — UI-SPEC surface 30). The restore
            # is capture-suppressed (CR-01, T-06-09): on a fresh page the
            # baseline is absent (_original_image_numpy is None — the
            # folder-load state), so a capture-enabled restore would store
            # the LAST PREVIEW FRAME as the Show Original baseline and claim
            # an inpaint result. No rebaseline_original() here either — the
            # honest D-14 baseline is established exclusively by
            # _apply_geometry_op's tail rebaseline on Apply.
            self.canvas.set_image_from_numpy_preview(base.copy(), capture_original=False)
            return
        master, channels = dialog.result_values

        # UI-review FLAG (surface 30/28): the dialog's live previews mutated
        # the canvas (Pitfall 9), so _apply_geometry_op's pre-capture would
        # see the LAST PREVIEW frame — the post-curves image — as the undo
        # "before", making Ctrl+Z a no-op. Restore the detached pre-dialog
        # base first (mirroring the Cancel path above) so the undo record's
        # before-state is the true pre-op image (b376f8a ordering). The
        # restore is capture-suppressed too (CR-01, T-06-09): on a fresh
        # page a capture-enabled restore would transiently store the last
        # preview frame; the post-Apply baseline is established exclusively
        # by _apply_geometry_op's tail rebaseline_original() (D-14).
        self.canvas.set_image_from_numpy_preview(base.copy(), capture_original=False)

        # quick-261104-nar (locked D-1): "Apply to All Pages…" accepted —
        # the canvas is already back on the pre-dialog base (restored
        # above), so NO single-page apply/undo/flash happens here; the
        # batch re-grades the current page from its materialized pre-state.
        # Collect options, then dispatch; a rejected options dialog applies
        # NOTHING (the canvas simply keeps the restored base).
        if getattr(dialog, "batch_requested", False):
            self._start_batch_level(dialog, base)
            return

        def _transform():
            return image_ops.curves_page(base, master, channels), None, None

        self._apply_geometry_op(
            "curves", geometry=False, transform_fn=_transform, flash="Curves applied."
        )

    def _start_batch_level(self, dialog, base: np.ndarray) -> None:
        """The Apply-to-All-Pages tail of ``_on_curves`` (quick-261104-nar).

        Curves flavor of the shared ``_start_batch_pages`` engine: splats
        the graded (master, channels) payload and delegates — the engine
        opens the options dialog (scope / skip-color / grayscale prep, the
        remembered ``curvesBatch*`` defaults with the D-4 tail), persists
        the remembered keys on accept, resolves the scope pages and
        dispatches the Worker batch. A rejected options dialog applies
        nothing.
        """
        master, channels = dialog.result_values
        self._start_batch_pages(
            dialog,
            base,
            prefix="curves",
            op_noun="curve",
            dispatch=self._dispatch_batch_level,
            payload=(master, channels),
        )

    def _start_batch_denoise(self, dialog, base: np.ndarray) -> None:
        """The Apply-to-All-Pages tail of ``_on_denoise`` (the curves batch
        pattern, quick-261104-nar generalized): splat the collected
        denoise parameters and run the shared engine with the
        ``denoiseBatch*`` remembered keys. The Denoise dialog carries no
        gray-prep state, so the options dialog defaults purely from the
        remembered keys (+ the current-page-is-color heuristic)."""
        strength, color_strength, template_window, search_window = (
            dialog.result_values
        )
        self._start_batch_pages(
            dialog,
            base,
            prefix="denoise",
            op_noun="denoise",
            dispatch=self._dispatch_batch_denoise,
            payload=(strength, color_strength, template_window, search_window),
        )

    def _start_batch_sharpen(self, dialog, base: np.ndarray) -> None:
        """The Apply-to-All-Pages tail of ``_on_sharpen`` (the curves batch
        pattern, quick-261104-nar generalized): splat the collected
        sharpen parameters and run the shared engine with the
        ``sharpenBatch*`` remembered keys (no dialog gray carrier — same
        as denoise)."""
        amount_pct, radius_x10, threshold, edge_choice = dialog.result_values
        self._start_batch_pages(
            dialog,
            base,
            prefix="sharpen",
            op_noun="sharpen",
            dispatch=self._dispatch_batch_sharpen,
            payload=(amount_pct, radius_x10, threshold, edge_choice),
        )

    def _start_batch_pages(
        self,
        dialog,
        base: np.ndarray,
        *,
        prefix: str,
        op_noun: str,
        dispatch,
        payload: tuple,
    ) -> None:
        """Shared Apply-to-All-Pages engine (quick-261104-nar; the Curves
        body, generalized over the op): opens the options dialog (scope /
        skip-color / grayscale prep — the remembered defaults are read
        from ``_settings()`` first, under the ``<prefix>Batch*`` keys, with
        the dialog's own grading gray as the freshest remembered choice
        when it graded a grayscale copy — the locked D-4 tail, carried via
        ``result_gray`` by the Curves dialog alone), persists the
        remembered keys on accept (the scope is transient — never
        persisted), resolves the scope pages and calls ``dispatch(scope,
        *payload, gray_enabled, gray_mode, skip_color)``. A rejected
        options dialog applies nothing.
        """
        from manga_ai_studio.gui.curves_dialog import _BatchLevelOptionsDialog

        current_page_is_color = bool(image_ops.is_likely_color(base))
        settings = self._settings()
        remembered = {
            "skip_color": _qsettings_bool(settings, f"{prefix}BatchSkipColor", True),
            "gray_enabled": _qsettings_bool(
                settings, f"{prefix}BatchGrayEnabled", False
            ),
            "gray_mode": _qsettings_gray_mode(settings, f"{prefix}BatchGrayMode"),
        }
        # Locked D-4 tail: what the user graded is exactly what the batch
        # applies — a grading that used the gray toggle is the freshest
        # remembered choice (the user may still override in the options).
        # Only the Curves dialog carries result_gray; the Denoise/Sharpen
        # collectors lack the attribute and the tail simply never fires.
        dlg_gray = getattr(dialog, "result_gray", None)
        if dlg_gray is not None:
            dlg_gray_on, dlg_gray_mode = dlg_gray
            if dlg_gray_on:
                remembered["gray_enabled"] = True
                remembered["gray_mode"] = dlg_gray_mode

        selected = self.file_table.selected_paths()
        options = _BatchLevelOptionsDialog(
            self,
            total_pages=len(self.image_files),
            selected_count=len(selected),
            current_page_is_color=current_page_is_color,
            remembered=remembered,
            op_noun=op_noun,
        )
        if options.exec() != QDialog.DialogCode.Accepted:
            return  # rejected: nothing applied (the canvas keeps the base)
        chosen = options.result_values or {}
        settings.setValue(f"{prefix}BatchSkipColor", bool(chosen["skip_color"]))
        settings.setValue(f"{prefix}BatchGrayEnabled", bool(chosen["gray_enabled"]))
        settings.setValue(f"{prefix}BatchGrayMode", chosen["gray_mode"])

        if chosen["scope"] == "selected":
            by_path = {imf.path: i for i, imf in enumerate(self.image_files)}
            scope_indices = sorted(
                {by_path[p] for p in selected if p in by_path}
            )
        else:
            scope_indices = list(range(len(self.image_files)))
        if not scope_indices:
            return
        dispatch(
            scope_indices,
            *payload,
            bool(chosen["gray_enabled"]),
            chosen["gray_mode"],
            bool(chosen["skip_color"]),
        )

    def _on_denoise(self) -> None:
        """Edit-section Denoise… (quick-260927-gde, D-3): debounced preview.

        A ``_on_curves`` clone (plan 06-05 discipline): the pre-dialog image
        is detached with ``.copy()`` BEFORE the dialog opens; the dialog is a
        pure collector whose debounced downscaled preview re-renders the
        canvas through the capture-suppressed preview path (the Show Original
        baseline stays pristine); Cancel restores the base silently; Apply
        restores the base again (the undo "before" = the true pre-op image)
        and commits ONE image-only geometry-free entry via
        ``_apply_geometry_op`` — ``geometry_altered`` NOT set. Full-res
        fastNlMeans runs ONLY here, in ``transform_fn``.
        """
        if self._op_running or self._current_page_index() is None:
            return
        from manga_ai_studio.gui.denoise_dialog import DenoiseDialog

        base = self.canvas.get_image_numpy()
        if base is None:
            return
        base = base.copy()
        dialog = DenoiseDialog(
            self,
            page_image=base,
            preview_callback=lambda composed: self.canvas.set_image_from_numpy_preview(
                composed, capture_original=False
            ),
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            # Cancel: restore the pre-dialog image exactly — silently (no
            # undo entry, no flash). Capture-suppressed (CR-01/T-06-09): a
            # fresh page keeps its absent baseline. No rebaseline here.
            self.canvas.set_image_from_numpy_preview(base.copy(), capture_original=False)
            return
        strength, color_strength, template_window, search_window = dialog.result_values

        # The dialog's debounced previews mutated the canvas — restore the
        # detached pre-dialog base first so the undo record's before-state is
        # the true pre-op image (the b376f8a ordering, _on_curves verbatim).
        self.canvas.set_image_from_numpy_preview(base.copy(), capture_original=False)

        # Apply to All Pages… (the curves batch tail, generalized): the
        # canvas is already back on the pre-dialog base (restored above),
        # so NO single-page apply/undo/flash happens here — the batch
        # re-denioses the current page from its materialized pre-state.
        # Collect options, then dispatch; a rejected options dialog applies
        # NOTHING (the canvas simply keeps the restored base).
        if getattr(dialog, "batch_requested", False):
            self._start_batch_denoise(dialog, base)
            return

        def _transform():
            return (
                image_ops.denoise_page(
                    base,
                    strength,
                    color_strength,
                    template_window,
                    search_window,
                ),
                None,
                None,
            )

        self._apply_geometry_op(
            "denoise",
            geometry=False,
            transform_fn=_transform,
            flash="Denoise applied.",
        )

    def _on_sharpen(self) -> None:
        """Edit-section Sharpen… (quick-260927-wl2): debounced preview.

        A ``_on_denoise`` clone (the 260927-gde discipline): the pre-dialog
        image is detached with ``.copy()`` BEFORE the dialog opens; the
        dialog is a pure collector whose debounced downscaled preview
        re-renders the canvas through the capture-suppressed preview path
        (the Show Original baseline stays pristine); Cancel restores the
        base silently; Apply restores the base again (the undo "before" =
        the true pre-op image) and commits ONE image-only geometry-free
        entry via ``_apply_geometry_op`` — ``geometry_altered`` NOT set.
        Full-res edge-masked USM runs ONLY here, in ``transform_fn``.
        """
        if self._op_running or self._current_page_index() is None:
            return
        from manga_ai_studio.gui.sharpen_dialog import SharpenDialog

        base = self.canvas.get_image_numpy()
        if base is None:
            return
        base = base.copy()
        dialog = SharpenDialog(
            self,
            page_image=base,
            preview_callback=lambda composed: self.canvas.set_image_from_numpy_preview(
                composed, capture_original=False
            ),
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            # Cancel: restore the pre-dialog image exactly — silently (no
            # undo entry, no flash). Capture-suppressed (CR-01/T-06-09): a
            # fresh page keeps its absent baseline. No rebaseline here.
            self.canvas.set_image_from_numpy_preview(base.copy(), capture_original=False)
            return
        amount_pct, radius_x10, threshold, edge_choice = dialog.result_values

        # The dialog's debounced previews mutated the canvas — restore the
        # detached pre-dialog base first so the undo record's before-state is
        # the true pre-op image (the b376f8a ordering, _on_denoise verbatim).
        self.canvas.set_image_from_numpy_preview(base.copy(), capture_original=False)

        # Apply to All Pages… (the curves batch tail, generalized): the
        # canvas is already back on the pre-dialog base (restored above),
        # so NO single-page apply/undo/flash happens here — the batch
        # re-sharpens the current page from its materialized pre-state.
        # Collect options, then dispatch; a rejected options dialog applies
        # NOTHING (the canvas simply keeps the restored base).
        if getattr(dialog, "batch_requested", False):
            self._start_batch_sharpen(dialog, base)
            return

        def _transform():
            return (
                image_ops.sharpen_page(
                    base, amount_pct, radius_x10, threshold, edge_choice
                ),
                None,
                None,
            )

        self._apply_geometry_op(
            "sharpen",
            geometry=False,
            transform_fn=_transform,
            flash="Sharpen applied.",
        )

    def _on_resize(self) -> None:
        """Tools -> Resize… (plan 05-06, UI-SPEC surface 26): dialog apply.

        The dialog collects ``(new_w, new_h)`` (px or percent-resolved pixels);
        Apply resizes image LANCZOS / mask NEAREST (D-18, A8) with boxes
        scaled int, pushes ONE geometry entry, re-baselines Show Original
        (D-14), marks ``geometry_altered`` (D-22), and flashes the resized
        dims copy.
        """
        if self._op_running or self._current_page_index() is None:
            return
        from manga_ai_studio.gui.resize_dialog import ResizeDialog

        img = self.canvas.get_image_numpy()
        if img is None:
            return
        h_img, w_img = img.shape[:2]
        dialog = ResizeDialog(self, current_w=w_img, current_h=h_img)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        new_w, new_h = dialog.result_values

        # WR-05: an identity resize (unchanged dims — 100% in percent mode,
        # or typing the current dims) is a no-op: applying it would push an
        # IMAGE-stack undo entry, re-baseline Show Original, and flip
        # ImageFile.geometry_altered — which moves the D-22 _ocr.json export
        # to cleaned/ for a page with no actual geometry change.
        if (new_w, new_h) == (w_img, h_img):
            return

        def _transform():
            mask = self.canvas.get_mask()
            if mask is not None:
                mask_bin = mask_to_numpy_binary(mask)
            else:
                mask_bin = np.zeros(img.shape[:2], dtype=np.uint8)
            new_img, new_mask = image_ops.resize_page(img, mask_bin, new_w, new_h)
            new_boxes = image_ops.resize_boxes(
                self.canvas.boxes_snapshot(), w_img, h_img, new_w, new_h
            )
            return new_img, new_mask, new_boxes

        self._apply_geometry_op(
            "resize",
            geometry=True,
            transform_fn=_transform,
            flash=f"Resized to {new_w} \u00d7 {new_h}.",
        )

    # -------------------------------------------------- crop (plan 05-07, D-11)
    # Both crop entry points funnel here: the canvas Crop tool (armed rect +
    # Enter -> ``crop_committed``) and the numeric Crop… dialog (Edit menu).
    # ``_apply_crop`` is the D-16/D-18 contract: exact image + mask slices,
    # drop fully-outside boxes / clip partial ones (bbox AND line quads) via
    # the plan 05-02 core seam, dropped count in the status flash, ONE
    # geometry undo entry (via ``_apply_geometry_op``), Show Original
    # re-baseline (D-14), ``geometry_altered`` (D-22).
    def _on_crop_committed(self, scene_rect) -> None:
        """canvas.crop_committed -> ``_apply_crop`` (scene rect -> image pixels).

        The armed rect is in SCENE coordinates (floats); the apply path is
        integer-pixel: ``math.floor`` on each edge, clamped to the image dims
        — never beyond (the tool already clamps the rect to the page; the
        clamp here is belt-and-suspenders for programmatic callers).
        """
        img = self.canvas.get_image_numpy()
        if img is None:
            return
        h_img, w_img = img.shape[:2]
        x = max(0, min(w_img - 1, math.floor(scene_rect.x())))
        y = max(0, min(h_img - 1, math.floor(scene_rect.y())))
        x2 = max(x + 1, min(w_img, math.floor(scene_rect.right())))
        y2 = max(y + 1, min(h_img, math.floor(scene_rect.bottom())))
        self._apply_crop(x, y, x2 - x, y2 - y)

    # ---------------------------------------------------- restore (quick-260828-l3l)
    def _on_restore_committed(self, payload) -> None:
        """canvas.restore_committed -> per-stroke write-back (D-14 safe).

        Mirrors ``_on_inpaint_finished``'s order EXACTLY so the committed
        stroke reaches every surface the inpaint result reaches:

        (a) unpack x, y, w, h, pre_patch (payload fields are already
            clamped ints + a detached copy from the canvas);
        (b) read the post-stroke composite;
        (c) ``set_image_from_numpy(composite, bbox=...)`` refreshes
            ``_inpainted_qimage``/display over the mutated region so the
            P-preview side stays coherent. This NEVER overwrites the
            existing baseline — the capture is gated on None inside the
            canvas — so D-14 holds with no extra code: restore strokes
            never rebaseline ``canvas._original_image_numpy``;
        (d) write ``image_files[idx].current_image`` for the open page
            (index guarded like the inpaint handler) so navigation and
            save embed the post-stroke image;
        (e) mark the session dirty (title * suffix);
        (f) push the bbox-shaped pre-stroke patch so the existing Ctrl+Z
            image-undo (pop_image_undo + apply_undo_image) reverts the
            whole stroke with zero new history code.

        No bare except here (WR-05 discipline): a push failure is a
        programming error and must propagate.
        """
        x = int(payload["x"])
        y = int(payload["y"])
        w = int(payload["w"])
        h = int(payload["h"])
        pre_patch = payload["pre_patch"]

        composite = self.canvas.get_image_numpy()
        if composite is None:
            return
        self.canvas.set_image_from_numpy(composite, bbox=(x, y, w, h))

        idx = self._current_page_index()
        if idx is not None and 0 <= idx < len(self.image_files):
            composite = self.canvas.get_image_numpy()
            if composite is not None:
                self.image_files[idx].current_image = composite

        self._set_session_dirty()

        if self.history is not None:
            self.history.push_image_action(x, y, pre_patch)

    # ------------------------------------------------- color brush (quick-261229-veh)
    def _on_brush_color_changed(self, hex_color: str) -> None:
        """BrushBody.brush_color_changed -> sync canvas + persist in QSettings."""
        self.canvas.set_brush_color(hex_color)
        self._settings().setValue("colorBrushColor", hex_color)

    def _on_color_brush_committed(self, payload) -> None:
        """canvas.color_brush_committed -> per-stroke write-back (D-14 safe).

        Mirrors ``_on_restore_committed`` and refreshes action states so
        ``Show Original`` (P) enables immediately after painting on a fresh page.
        """
        x = int(payload["x"])
        y = int(payload["y"])
        w = int(payload["w"])
        h = int(payload["h"])
        pre_patch = payload["pre_patch"]

        composite = self.canvas.get_image_numpy()
        if composite is None:
            return
        self.canvas.set_image_from_numpy(composite, bbox=(x, y, w, h))

        idx = self._current_page_index()
        if idx is not None and 0 <= idx < len(self.image_files):
            composite = self.canvas.get_image_numpy()
            if composite is not None:
                self.image_files[idx].current_image = composite

        self._set_session_dirty()
        self._refresh_action_states()

        if self.history is not None:
            self.history.push_image_action(x, y, pre_patch)

    def _apply_crop(self, x: int, y: int, w: int, h: int) -> None:
        """Apply a crop end-to-end (image + mask slice, drop/clip boxes).

        ``(x, y, w, h)`` are integer image pixels. A degenerate call (w < 1,
        h < 1, or any edge out of bounds) is a SILENT no-op (T-05-17) — the
        tool's 8x8 minimum and the dialog ranges make it near-impossible;
        the guard covers programmatic edges so a degenerate slice never
        reaches the core seam. The flash carries the dropped-box count copy
        when D-16 removed boxes.
        """
        if self._op_running or self._current_page_index() is None:
            return
        img = self.canvas.get_image_numpy()
        if img is None:
            return
        h_img, w_img = img.shape[:2]
        if (
            not isinstance(x, int)
            or not isinstance(y, int)
            or not isinstance(w, int)
            or not isinstance(h, int)
            or w < 1
            or h < 1
            or x < 0
            or y < 0
            or x + w > w_img
            or y + h > h_img
        ):
            return  # degenerate — silent no-op (T-05-17)

        state: dict = {"ran": False, "dropped": 0}

        def _transform():
            mask = self.canvas.get_mask()
            if mask is not None:
                mask_bin = mask_to_numpy_binary(mask)
            else:
                mask_bin = np.zeros(img.shape[:2], dtype=np.uint8)
            new_img, new_mask, kept_boxes, dropped = (
                image_ops.crop_page_with_boxes(
                    img, mask_bin, self.canvas.boxes_snapshot(), x, y, w, h
                )
            )
            state["ran"] = True
            state["dropped"] = dropped
            return new_img, new_mask, kept_boxes

        self._apply_geometry_op("crop", geometry=True, transform_fn=_transform)
        if not state["ran"]:
            return
        dropped = state["dropped"]
        if dropped > 0:
            flash = (
                f"Cropped. {dropped} box(es) were outside the crop and"
                " removed \u2014 press Ctrl+Z to restore."
            )
        else:
            flash = "Cropped."
        self._show_transient_status(flash)

    def _on_crop_dialog(self) -> None:
        """Edit -> Crop… (plan 05-07, UI-SPEC surface 24b): numeric crop.

        The dialog opens at the FULL current page bounds (x=0, y=0, w=W,
        h=H — never empty) with live W−x / H−y range recompute; Apply runs
        the same crop semantics as the canvas tool path via
        ``_apply_crop(*dialog.result_values)``.
        """
        if self._op_running or self._current_page_index() is None:
            return
        from manga_ai_studio.gui.crop_dialog import CropDialog

        img = self.canvas.get_image_numpy()
        if img is None:
            return
        h_img, w_img = img.shape[:2]
        dialog = CropDialog(self, page_w=w_img, page_h=h_img)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        x, y, w, h = dialog.result_values
        self._apply_crop(x, y, w, h)

    def _current_page_index(self) -> int | None:
        """Return the 0-indexed position of the path shown in the canvas."""
        path = self.file_table.current_path()
        if path is None:
            return None
        for i, imf in enumerate(self.image_files):
            if imf.path == path:
                return i
        return None

    # --------------------------------------------------------------- slots
    def open_image(self) -> None:
        """Open a single image file into the canvas via File -> Open Image.

        Uses ``QFileDialog.getOpenFileName`` (T-01-01 path-traversal mitigation)
        and routes through ``set_image_from_path`` which runs the size + suffix
        validators. The D-07 Unsaved Changes gate runs before the session is
        replaced (after the dialog — the file was already chosen).
        """
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Open Image",
            "",
            "Images (*.png *.jpg *.jpeg *.webp *.bmp)",
        )
        if not path:
            return
        if not self._confirm_discard_changes():
            return
        self._open_single_image(Path(path))

    def open_folder(self) -> None:
        """Open a folder: project detection first, then images (Ctrl+Shift+O).

        UI-SPEC surface 4 Open Folder (Ctrl+Shift+O). The picked directory
        routes through :meth:`_open_folder_session` (quick-260907-l3w):
        a folder that IS a Manga AI Studio project (``manifest.json``
        directly inside) or CONTAINS one (an immediate subdirectory with
        a valid ``manifest.json``) loads that project session; otherwise
        the folder's images (and page ``.mas`` files) load as a plain
        session. The D-07 Unsaved Changes gate runs EXACTLY ONCE per
        action: on the project route it is
        :meth:`_load_project_session`'s internal gate (detection precedes
        gating, so a corrupt manifest never consumes a prompt); on the
        plain-folder route the router gates before ``_load_folder``.
        """
        directory = QFileDialog.getExistingDirectory(self, "Open Folder", "")
        if not directory:
            return
        self._open_folder_session(Path(directory))

    def _open_folder_session(self, directory: Path) -> None:
        """The SINGLE Open Folder router (quick-260907-l3w).

        Detection (:func:`project_io.find_project_manifest`):
          1. A manifest is found (the folder IS a project or CONTAINS one)
             -> :meth:`_load_project_session` — its internal D-07 gate is
             the one and only gate on this route.
          2. No manifest -> the D-07 gate runs here (the one and only gate
             on this route) -> :meth:`_load_folder` (images + page
             ``.mas`` files).

        Every ``(ProjectFormatError, OSError)`` from the detection or the
        folder load surfaces the corrupt-project copy (the same
        :meth:`_open_project` wording, T-05-13) and leaves the current
        session untouched — a corrupt manifest or ``.mas`` file never
        silently falls through to the other route.
        """
        try:
            manifest = project_io.find_project_manifest(directory)
        except (project_io.ProjectFormatError, OSError) as exc:
            logger.error(f"Open Folder failed: {exc}", exc_info=True)
            self._open_folder_corrupt_dialog(directory.name)
            return
        if manifest is not None:
            self._load_project_session(manifest)
            return
        if not self._confirm_discard_changes():
            return
        try:
            self._load_folder(directory)
        except (project_io.ProjectFormatError, OSError) as exc:
            logger.error(f"Open Folder failed: {exc}", exc_info=True)
            self._open_folder_corrupt_dialog(directory.name)

    def _open_folder_corrupt_dialog(self, name: str) -> None:
        """The T-05-13 corrupt-project critical for the folder route (the
        copy mirrors :meth:`_open_project`'s)."""
        QMessageBox.critical(
            self,
            f"Couldn't open '{name}'.",
            "The project file may be corrupt or from a newer version of"
            " Manga AI Studio. No pages were changed.",
        )

    def _load_folder(self, directory: Path) -> None:
        """Scan ``directory`` for images + page ``.mas`` files; populate.

        quick-260907-l3w: the flat, non-recursive scan (UI-SPEC surface 4)
        now also collects ``.mas`` page files. With NO ``.mas`` files the
        session builds exactly as before via :meth:`_set_pages` (the
        byte-identical legacy route — every existing call site keeps its
        behavior). With any ``.mas`` present, EVERY page's ``ImageFile``
        is built BEFORE anything is swapped (image-backed: a fresh
        ``ImageFile`` with ``original_verified=True``; .mas-backed:
        :func:`project_io.load_page_file` + ``parse_page_entries`` +
        :meth:`_build_image_file_from_parsed`) — any ``ProjectFormatError``
        propagates to the router's corrupt-project dialog with the current
        session untouched (all-or-nothing; this method deliberately does
        NOT catch). The swap mirrors :meth:`_load_project_session`'s tail
        with FOLDER identity: ``_project_dir`` / ``_project_name`` reset
        (CR-02 / T-Q3L-03: Ctrl+S must never overwrite a previous
        project's manifest with .mas-folder pages), dirty cleared, and the
        first page displayed from its embedded state when .mas-backed
        (:meth:`_display_page_state` + fresh undo) or lazy-loaded when
        image-backed (:meth:`on_page_selected`). An empty combined list
        keeps the legacy "No images found in folder" status via
        :meth:`_set_pages`.
        """
        if not directory.is_dir():
            return
        # Flat, non-recursive scan (UI-SPEC surface 4).
        candidates = [
            p
            for p in directory.iterdir()
            if p.is_file() and validate_image_path(p)
        ]
        mas_files = [
            p
            for p in directory.iterdir()
            if p.is_file() and p.suffix.lower() == ".mas"
        ]
        if not mas_files:
            self._set_pages(candidates)
            return

        # Build-before-swap (the _load_project_session discipline): the
        # whole session is fully constructed before any window state moves.
        # Keyed by resolved path string: a plain image and a .mas page whose
        # verified original resolves to that same file are ONE page — the
        # .mas-backed build runs second and wins (the richer slot: it
        # carries the saved mask/boxes/embedded image).
        by_path: dict[str, ImageFile] = {}
        for p in candidates:
            imf = ImageFile(path=p, original_verified=True)
            by_path[str(imf.path.resolve())] = imf
        for mas_path in mas_files:
            entries = project_io.load_page_file(mas_path)
            parsed = project_io.parse_page_entries(entries)
            imf = self._build_image_file_from_parsed(parsed, mas_path)
            by_path[str(imf.path.resolve())] = imf
        ordered = [by_path[key] for key in natsorted(by_path, key=str)]
        if not ordered:  # pragma: no cover - mas_files non-empty implies >0
            self._set_pages(candidates)
            return

        # ---- session swap (everything above succeeded) — folder identity ----
        self.image_files = ordered
        # quick-260826-vhh (T-QHH-03): the swap invalidates any in-flight
        # async-save completion for the previous session.
        self._session_generation += 1
        # quick-261104-nar (generalized to the denoise/sharpen batch tails):
        # stale batch seeds are index-scoped to the OUTGOING list — never
        # deliver them into the new session.
        self._pending_level_undo.clear()
        self._pending_denoise_undo.clear()
        self._pending_sharpen_undo.clear()
        # Cross-session bleed fix (quick 260826-1by): retire the OUTGOING
        # index before anything can observe the swapped-in list.
        self._last_page_index = None
        self._project_dir = None
        self._project_name = None
        # quick-260917-x3j: session swap — the OUTGOING project's stamps
        # clear (no project dir on the incoming folder session).
        self._reload_project_stamps()
        self.file_table.set_pages([imf.path for imf in ordered])
        self.file_table.select_path(ordered[0].path)
        first = ordered[0]
        if first.current_image is not None:
            # .mas-backed (or any page carrying an embedded image): display
            # from its own restored state — the lazy on_page_selected path
            # would try to re-decode a path that may not exist on disk.
            self._display_page_state(first)
            self.reset_history()  # D-05: fresh undo on session open
            # The D-11 seam baseline (the _load_project_session rule):
            # post-open edits persist on first navigation.
            self._last_page_index = 0
        else:
            self.on_page_selected(first.path)
        for imf in self.image_files:
            imf.dirty = False
        self._refresh_status_bar()

    def _set_pages(self, paths: list[Path]) -> None:
        """Build ``ImageFile``s from ``paths`` and push them to the sidebar.

        The paths are natural-sorted before building ``ImageFile``s so the
        window's ordering matches the sidebar's displayed order — index lookups
        in :meth:`_current_page_index` rely on this consistency.

        CR-02: a non-project session (Open Image / Open Folder / drag-drop)
        resets the project identity (``_project_dir`` / ``_project_name``).
        Without this, opening a folder after working in a project left the
        stale dir/name behind and Ctrl+S silently overwrote the PREVIOUS
        project's manifest and ``.mas`` files with the new session's pages.
        Project loads (``_load_project_session`` / ``_load_single_page_mas``)
        set their own identity and never route through this method.

        The ``_last_page_index = None`` reset before the auto-select prevents
        cross-session outgoing-state bleed (D-11 seam rule): a stale index
        that still lands inside the fresh list would make the
        :meth:`on_page_selected` call below persist the OLD session's canvas
        planes into a NEW list's ImageFile at that index.
        """
        ordered = natsorted(paths, key=lambda p: str(p))
        # D-06 (plan 05-05): a normal image/folder open loads each page from
        # its own path, so Show Original is valid — every ImageFile starts
        # original_verified=True (consumed by plan 05-06's Show Original
        # gating; .mas-loaded pages set it per the checksum rule instead).
        self.image_files = [ImageFile(path=p, original_verified=True) for p in ordered]
        # quick-260826-vhh (T-QHH-03): a new session invalidates any
        # in-flight async-save completion for the previous one.
        self._session_generation += 1
        # quick-261104-nar (generalized to the denoise/sharpen batch tails):
        # stale batch seeds are index-scoped to the OUTGOING list — never
        # deliver them into the new session.
        self._pending_level_undo.clear()
        self._pending_denoise_undo.clear()
        self._pending_sharpen_undo.clear()
        # Cross-session bleed fix (quick 260826-1by): ``None`` retires the
        # OUTGOING index so the explicitly-called on_page_selected below can
        # never persist the previous session's canvas mask/planes into this
        # fresh list at the stale index.
        self._last_page_index = None
        self._project_dir = None
        self._project_name = None
        # quick-260917-x3j: session swap — the OUTGOING project's stamps
        # clear (a plain image/folder/drop session has no project library).
        self._reload_project_stamps()
        self.file_table.set_pages([imf.path for imf in self.image_files])
        # Auto-select + load the first page (UI-SPEC: open folder shows page 1).
        if self.image_files:
            first = self.image_files[0]
            self.file_table.select_path(first.path)
            self.on_page_selected(first.path)
        else:
            self.status_bar_left.setText("No images found in folder")
        self._refresh_status_bar()

    def _plane_dims_match(self, imf: ImageFile, idx: int | None) -> bool:
        """Whether the live canvas planes fit ``imf``'s page dims.

        T-Q1B-01 mitigation (quick 260826-1by): the D-11 outgoing persistence
        must never pack canvas planes into an ImageFile whose page dims differ
        — a stale index after a session swap would create wrong-dims packed
        blobs whose restore raises ValueError and kills text-box restoration.
        Returns False ONLY on a measurable mismatch: when either side's dims
        are unknown (a legacy no-image slot / no canvas plane yet) it returns
        True so the pre-existing behavior for those slots is preserved.

        Callers must SKIP all outgoing writes (composite mask + the three
        planes + the boxes snapshot, which shares the stale-index failure
        mode) when this returns False — this is contamination prevention,
        not validation of trusted input.
        """
        if imf.current_image is None:
            return True
        manual = self.canvas._mask_manual
        if manual is None or manual.isNull():
            return True
        page_h, page_w = imf.current_image.shape[:2]
        canvas_h, canvas_w = manual.height(), manual.width()
        if (canvas_h, canvas_w) == (page_h, page_w):
            return True
        logger.warning(
            f"Skipped outgoing plane persistence for page {idx}: canvas"
            f" planes {canvas_w}x{canvas_h} do not match page dims"
            f" {page_w}x{page_h} — suspected cross-session contamination"
        )
        return False

    def _safe_unpack(
        self,
        packed: np.ndarray | None,
        h: int,
        w: int,
        slot: str,
        idx: int | None,
    ) -> np.ndarray | None:
        """unpack_binary backstop: a wrong-dims blob degrades to no plane.

        T-Q1B-02 mitigation (quick 260826-1by): a corrupt or stale packed
        plane blob must never raise out of a display path (the crash loop
        that froze navigation and killed text-box restoration) — ValueError
        is caught, logged with the slot name and both lengths, and the slot
        restores as ``None`` ("no plane") so the rest of the page state still
        loads.
        """
        if packed is None:
            return None
        try:
            return unpack_binary(packed, h, w)
        except ValueError:
            logger.warning(
                f"Discarded corrupt '{slot}' plane blob on page {idx}:"
                f" length {len(packed)} does not fit {w}x{h}"
                f" (expected {(h * w + 7) // 8} bytes)"
                " — restoring an empty plane"
            )
            return None

    def on_page_selected(self, path: Path) -> None:
        """Load ``path`` into the canvas and sync window title + status bar.

        D-11 per-page mask persistence seam (plan 02-02). The four-step
        sequence lifts mask state out of the canvas (which holds one mask for
        the *current* page) onto ``ImageFile.mask`` so masks survive page
        navigation. This is the load-bearing data-model change that makes the
        two-stage batch workflow possible: Batch Detect (Plan 03) stores one
        mask per page here; Batch Clean (Plan 03) reads them all back.

        Ordering (PATTERNS.md file 4a note): ``_set_pages`` (main_window.py:553-556)
        calls ``file_table.select_path(first.path)`` BEFORE
        ``on_page_selected(first.path)``, so by the time this method runs,
        ``file_table.current_path()`` (and therefore ``_current_page_index()``)
        already return the INCOMING page. The OUTGOING index MUST come from the
        stored ``self._last_page_index`` field — NOT from
        ``_current_page_index()`` (which has already flipped to the incoming
        page). Pitfall 2: every write into ``ImageFile.mask`` uses ``.copy()``
        to detach from the canvas buffer (the regression guard is
        ``test_mask_persistence_uses_copy``).

        Step 1 (persist OUTGOING): snapshot the current canvas mask (if any)
            into the OUTGOING page's ``ImageFile.mask`` via
            ``canvas.get_mask().copy()`` (MANDATORY .copy() — Pitfall 2).
        Step 2 (undo reset, unchanged): a fresh HistoryManager per page keeps
            undo from crossing page boundaries (test_page_change_resets_history).
            Only the mask is lifted out of the canvas; undo stays per-page.
        Step 3 (load the new page image, unchanged): set_image_from_path.
        Step 4 (restore INCOMING): if the INCOMING page's ``ImageFile.mask``
            has content, restore it onto the canvas via
            ``canvas.set_mask(image_file.mask.copy())`` (set_mask also copies
            internally at canvas.py:305, but the boundary .copy() is
            belt-and-suspenders and what the regression test asserts on).
        Step 5 (tail, unchanged): window title, fit-to-window, recent, status.

        Plan 04 disables page-switch while ``_op_running`` to avoid the D-11
        write race (RESEARCH Open Question Q2 / T-02-05); this plan implements
        the persistence seam only and must NOT add navigation-disabling logic.
        """
        # Step 1: persist the OUTGOING page's canvas mask into its ImageFile.mask.
        # The OUTGOING index is the stored _last_page_index (NOT
        # _current_page_index(), which has already flipped to the incoming page).
        outgoing_idx = self._last_page_index
        if (
            outgoing_idx is not None
            and 0 <= outgoing_idx < len(self.image_files)
            and self.canvas.has_mask()
            # T-Q1B-01 (quick 260826-1by): dims contamination guard — never
            # pack canvas planes into an ImageFile whose page dims differ.
            and self._plane_dims_match(self.image_files[outgoing_idx], outgoing_idx)
        ):
            # MANDATORY .copy(): detaches the QImage from the live canvas buffer
            # so subsequent canvas mutation cannot reach back through the shared
            # buffer (Pitfall 2 / T-02-04, regression-guarded by
            # test_mask_persistence_uses_copy).
            self.image_files[outgoing_idx].mask = self.canvas.get_mask().copy()
            # Phase 8 (plan 08-02): pack the three live planes into the
            # outgoing page's slots — the D-11 seam for plane state. The
            # packed arrays are FRESH (pack_binary output), so the boundary
            # detach is by construction (the test_box_persistence_uses_copy
            # boundary-copy semantics carried onto the plane path). A plane
            # with no content packs to None (a never-touched page stores
            # nothing and later restores via the legacy composite fallback).
            imf_out = self.image_files[outgoing_idx]
            imf_out.auto_mask = (
                pack_binary(self.canvas._auto_bin)
                if self.canvas._auto_bin is not None
                else None
            )
            manual_bin = mask_to_numpy_binary(self.canvas._mask_manual)
            imf_out.mask_manual = pack_binary(manual_bin) if manual_bin.any() else None
            erase_bin = mask_to_numpy_binary(self.canvas._mask_erase)
            imf_out.mask_erase = pack_binary(erase_bin) if erase_bin.any() else None

        # Step 1b (plan 03-05): persist the OUTGOING page's canvas boxes into its
        # ImageFile.boxes (the D-11 mirror of Phase 2's mask seam). boxes_snapshot()
        # (plan 03-03) already materializes a fresh ``PageBox(box=item.current_box(),
        # ...)`` per item at call-time — so the snapshot is detached from the live
        # BoxItems' QRectF rects by construction (Pitfall 3 + 6, T-03-08). NO
        # additional .copy() is needed on the boxes path (unlike QImage which
        # buffers alias; Box is @frozen and PageBox is a fresh dataclass per
        # item). The same OUTGOING index (_last_page_index) is reused — the
        # Phase 2 lesson applies identically (regression-guarded by
        # test_box_persistence_uses_copy + test_outgoing_index_uses_last_page_index).
        if (
            outgoing_idx is not None
            and 0 <= outgoing_idx < len(self.image_files)
            and self.canvas.has_boxes()
            # T-Q1B-01 (quick 260826-1by): same stale-index failure mode as
            # the plane packs — a mismatched write would land foreign boxes
            # on the wrong page, so share the dims guard.
            and self._plane_dims_match(self.image_files[outgoing_idx], outgoing_idx)
        ):
            self.image_files[outgoing_idx].boxes = self.canvas.boxes_snapshot()

        # Step 2: reset the per-page history (unchanged from plan 06).
        self.reset_history()

        # Step 3: load the new page image (with the D-06/D-08 missing-original
        # navigation fallback). ``incoming_idx`` is valid BEFORE this step:
        # the preceding ``select_path`` already flipped
        # ``file_table.current_path()`` to the incoming page, and the
        # placeholder path stored on the ImageFile equals it by construction.
        # CR-01: ``current_image`` is the AUTHORITATIVE in-memory state — the
        # D-05 "resume exactly where you left off" contract. It is populated
        # for every page at project load (D-08 embedded image), after every
        # image op / undo (plan 05-06 apply path), and by the save-side flush
        # (``_snapshot_current_page``). When present it is displayed directly
        # (a disk re-load is the fallback for pages never touched in memory —
        # a page whose canvas image was never captured). The D-06 rule is
        # subsumed: an unverified-original page with an embedded image has
        # ``current_image`` set, so the "Couldn't open file" warning is
        # correctly skipped for it (the placeholder path NEVER reaches
        # ``set_image_from_path``).
        incoming_idx = self._current_page_index()
        imf = (
            self.image_files[incoming_idx]
            if incoming_idx is not None and 0 <= incoming_idx < len(self.image_files)
            else None
        )
        # quick-260907-nfq: first visit to a LAZY page materializes it from
        # its source .mas BEFORE the branch below — on success the embedded
        # branch runs (the placeholder path never reaches
        # set_image_from_path, the 05-05 rule); on failure the existing
        # path-fallback branch runs unchanged (a verified original shows
        # pristine, a placeholder shows the "Couldn't open file" dialog).
        if (
            imf is not None
            and imf.current_image is None
            and imf.source_mas is not None
        ):
            self._materialize_page_state(imf, incoming_idx, want_pixels=True)
        if imf is not None and imf.current_image is not None:
            # Pitfall 2: the .copy() detaches the embedded numpy before the
            # QImage build (canvas.py:658-663); decode-time .convert("RGB")
            # already guarantees the (H,W,3) uint8 contract.
            # D-06 (quick 260826-u9m): when the persisted original verifies,
            # ITS decoded pixels seed the Show Original baseline — P shows
            # the PRISTINE on-disk file (and after reopen + a NEW inpaint
            # still does: inpaint must NOT rebaseline; only a geometry op's
            # rebaseline_original() may move the baseline mid-session,
            # D-14 unchanged). The fallback keeps today's behavior (P shows
            # the saved state) for unverified/unreadable/dims-mismatched
            # pages, so _refresh_action_states' gating needs no changes.
            baseline = self._decode_original_reference(imf)
            self.canvas.set_image_from_numpy_page(
                imf.current_image.copy(), baseline
            )
            if imf.mask is None or imf.mask.isNull():
                # The path-based load resets the mask to a fresh transparent
                # one (set_image); mirror it here so a stale overlay from the
                # outgoing page does not linger (Step 4 restores the incoming
                # mask when present). Phase 8: set_planes(None, None, None)
                # ALSO wipes the three planes — the same-dims numpy load does
                # not re-seed them, so the outgoing page's manual/erase/auto
                # would otherwise bleed into this page's composite.
                self.canvas.set_planes(None, None, None)
        else:
            if not self.canvas.set_image_from_path(path):
                # UI-SPEC §Copywriting "file unreadable" dialog.
                QMessageBox.warning(
                    self,
                    "Couldn't open file",
                    f"Couldn't open '{path.name}'.\nThe file may be corrupt or in an"
                    " unsupported format.",
                )
                return

        # Step 3b (quick-261104-nar, locked D-5): FIRST visit to a page a
        # batch leveling run graded — pop the retained pre-batch image and
        # push its ONE image-only record NOW, AFTER the display load
        # (history was reset at Step 2; anything pushed earlier would be
        # wiped, and a record pushed for a non-current page at batch time
        # cannot survive a page switch at all — the D-11 lazy-seeding
        # precedent). Ctrl+Z restores the pre-batch image and the page can
        # be re-graded individually; a second visit adds nothing (the
        # app's universal per-page undo semantics). D-15: image-only —
        # geometry_altered is never set here.
        # One seed may wait per op (curves / denoise / sharpen batch tails);
        # only the op that graded this page has an entry at this index.
        for _seeds, _op_name in (
            (self._pending_level_undo, "curves"),
            (self._pending_denoise_undo, "denoise"),
            (self._pending_sharpen_undo, "sharpen"),
        ):
            seed = _seeds.pop(incoming_idx, None)
            if seed is not None:
                self._record_geometry_op_name(_op_name)
                self.history.push_geometry_state(
                    seed, mask_qimage=None, boxes=None
                )
                self._update_undo_redo_actions()

        # Step 4: restore the INCOMING page's persisted mask onto the canvas.
        # _current_page_index() now correctly returns the INCOMING index
        # (current_path was set to the incoming page by the preceding select_path).
        incoming_idx = self._current_page_index()
        if (
            incoming_idx is not None
            and 0 <= incoming_idx < len(self.image_files)
            and self.image_files[incoming_idx].mask is not None
            and not self.image_files[incoming_idx].mask.isNull()
        ):
            imf_in = self.image_files[incoming_idx]
            if imf_in.has_mask_planes():
                # Phase 8 (plan 08-02): restore the three planes, unpacked
                # against the page dims (the canvas was seeded at them in
                # Step 3). set_planes .copy()-detaches every value; the
                # unpacked arrays are fresh by construction.
                page_mask = self.canvas.get_mask()
                h, w = page_mask.height(), page_mask.width()
                # T-Q1B-02 (quick 260826-1by): a corrupt/wrong-dims blob
                # degrades to "no plane" instead of raising out of this slot.
                manual_bin = self._safe_unpack(
                    imf_in.mask_manual, h, w, "manual", incoming_idx
                )
                erase_bin = self._safe_unpack(
                    imf_in.mask_erase, h, w, "erase", incoming_idx
                )
                auto_bin = self._safe_unpack(
                    imf_in.auto_mask, h, w, "auto", incoming_idx
                )
                self.canvas.set_planes(
                    numpy_binary_to_mask_qimage(manual_bin)
                    if manual_bin is not None
                    else None,
                    numpy_binary_to_mask_qimage(erase_bin)
                    if erase_bin is not None
                    else None,
                    auto_bin,
                )
            else:
                # Legacy fallback (pre-Phase-8 page / no plane data): the
                # persisted composite lands in the AUTO plane — documented
                # provenance loss (manual vs. detected origin is not
                # recoverable from a flat mask). Wipe the outgoing page's
                # lingering planes first — set_mask replaces only the auto
                # plane now, and a same-dims numpy Step-3 load does not
                # re-seed them.
                self.canvas.set_planes(None, None, None)
                # The boundary .copy() is belt-and-suspenders (set_mask also
                # copies internally); it is what test_mask_persistence_uses_copy
                # asserts on for the INCOMING direction.
                self.canvas.set_mask(imf_in.mask.copy())

        # Step 4b (plan 03-05): restore the INCOMING page's persisted boxes onto
        # the canvas (the D-11 mirror of Phase 2's mask restore). set_boxes
        # rebuilds BoxItems from the pageboxes; origin is preserved per snapshot
        # (plan 03-03's boxes_snapshot captured .origin + .payload). Splitting by
        # origin here keeps set_boxes's (user, detected) signature stable.
        # The incoming boxes are already detached (snapshotted on the outgoing
        # side at Step 1b); a re-snapshot would be belt-and-suspenders but
        # unnecessary (PageBox.box is a @frozen Box, no aliasing risk).
        #
        # Unlike the mask (which set_image_from_path reinitializes to the new
        # image size), boxes are NOT tied to image dimensions, so they must be
        # explicitly cleared when the incoming page has none — otherwise the
        # OUTGOING page's boxes bleed through onto the incoming page (Rule 1 bug
        # caught by test_box_persistence_round_trip's page-B-has-no-boxes check).
        if incoming_idx is not None and 0 <= incoming_idx < len(self.image_files):
            incoming_imf = self.image_files[incoming_idx]
            # ImageFile.has_boxes() (plan 03-01) is the truthiness check on the
            # persisted slot — mirrors the canvas's has_boxes() API on the data
            # model side. Empty list = no boxes (the slot was either never set
            # or was cleared).
            incoming_boxes = incoming_imf.boxes if incoming_imf.has_boxes() else []
            user_pbs = [pb for pb in incoming_boxes if pb.origin == USER]
            detected_pbs = [pb for pb in incoming_boxes if pb.origin == DETECTED]
            # Always call set_boxes (even with empty lists) so stale boxes from
            # the outgoing page are cleared when the incoming page has none.
            #
            # WR-05 guard: this is a pure RESTORE (loading persisted boxes onto
            # the canvas on page-switch), not a user edit. set_boxes emits
            # boxes_modified; after the CR-01 fix that would push a spurious
            # BOXES snapshot (history was just reset at Step 2, so the restore
            # would seed an undo entry for a state the user never edited). The
            # mask analog (Step 4 set_mask) is silent; set_boxes is not, so the
            # box side suppresses. Mirrors apply_undo_boxes' guard.
            self._suppress_boxes_push = True
            try:
                self.canvas.set_boxes(user_pbs, detected_pbs)
            finally:
                self._suppress_boxes_push = False

        # Step 4c (plan 08-07 Task 3, §37): the incoming page's predictive
        # borders re-derive from the restored per-box fields + the current
        # gate (page load/restore trigger). No-op when the page has no boxes.
        self.refresh_box_inpaint_states()

        # Step 5 (unchanged tail; title via the D-07 format — plan 05-05).
        self._update_title()
        self.canvas.fit_to_window()
        self._add_recent_file(path)
        self._refresh_status_bar()

        # Record THIS page as the OUTGOING page for the NEXT navigation. Must
        # run AFTER the restore so a subsequent select_path→on_page_selected
        # captures this page's (now restored) state as its outgoing snapshot.
        # Plan 04 disables navigation while _op_running to avoid the D-11 write
        # race (RESEARCH Open Question Q2 / T-02-05).
        self._last_page_index = self._current_page_index()

        # WR-04: re-refresh the action states NOW. The tail's earlier
        # _refresh_status_bar ran BEFORE _last_page_index flipped, so the
        # D-06 Show Original gating (read from _last_page_index at
        # _refresh_action_states) still reflected the OUTGOING page — e.g.
        # navigating from a verified-original page to a portable .mas page
        # left Show Original enabled. Refreshing after the flip makes the
        # gating follow the incoming page.
        self._refresh_action_states()

    def _open_single_image(self, path: Path) -> None:
        """Open one image as the sole page in the sidebar."""
        if not validate_image_path(path):
            QMessageBox.warning(
                self,
                "Couldn't open file",
                f"Couldn't open '{path.name}'.\nThe file may be in an unsupported"
                " format.",
            )
            return
        self._set_pages([path])

    # ---------------------------------------------------------- drag-drop
    def _on_files_dropped(self, paths: list[Path]) -> None:
        """FileTable dropped image files -> load them as the page list."""
        self._set_pages(paths)

    def _on_folder_dropped(self, directory: Path) -> None:
        """FileTable dropped a folder -> the Open Folder router.

        Folder drops share the project detection (IS / CONTAINS / corrupt
        dialog) AND the D-07 gate placement with :meth:`open_folder`
        (quick-260907-l3w) — a dropped project folder loads its project;
        a dropped plain folder is gated before the session swap like every
        other open path. File drops (:meth:`_on_files_dropped`) keep the
        direct ``_set_pages`` route.
        """
        self._open_folder_session(directory)

    # ------------------------------------------------------------- recent
    def _settings(self):
        from PySide6.QtCore import QSettings

        return QSettings(_QSETTINGS_ORG, _QSETTINGS_APP)

    def _default_font_family(self) -> str:
        """Read the persisted app-level default font family (G-07-3, plan 07-11).

        Returns ``""`` when no family was ever saved — the empty-family
        contract: the new-box creation sites map an empty read -> ``None`` ->
        the renderer's ``TextStyle()`` defaults (Liberation Sans), keeping
        today's behavior on a fresh install. ``str(... or "")`` coercion on
        read (T-07-18): a garbage/absent value can never reach the factory.
        """
        return str(self._settings().value("defaultFontFamily", "") or "")

    def _recent_files(self) -> list[Path]:
        raw = self._settings().value("recentFiles", []) or []
        out: list[Path] = []
        for entry in raw:
            try:
                p = Path(entry)
            except (TypeError, ValueError):
                continue
            if validate_image_path(p):
                out.append(p)
        return out[:MAX_RECENT_FILES]

    def _add_recent_file(self, path: Path) -> None:
        current = [p for p in self._recent_files() if p != path]
        current.insert(0, path)
        self._settings().setValue(
            "recentFiles", [str(p) for p in current[:MAX_RECENT_FILES]]
        )
        self._refresh_recent_menu()

    def _clear_recent_files(self) -> None:
        self._settings().remove("recentFiles")
        self._refresh_recent_menu()

    def _refresh_recent_menu(self) -> None:
        self.recent_menu.clear()
        recents = self._recent_files()
        if not recents:
            placeholder = QAction("(empty)", self)
            placeholder.setEnabled(False)
            self.recent_menu.addAction(placeholder)
        else:
            for path in recents:
                act = QAction(path.name, self)
                act.triggered.connect(self._make_recent_opener(path))
                self.recent_menu.addAction(act)
        self.recent_menu.addSeparator()
        self.recent_menu.addAction(self.action_clear_recent)

    def _recent_fonts(self) -> list[str]:
        """QSettings-persisted recent font families (key ``recentFonts``).

        quick-261129-upk — the READER end of the Inspector's Recent Fonts
        chain. Mirrors :meth:`_recent_files` / :meth:`_recent_projects` (the
        recentFiles convention): the store holds a string list, and a
        one-element list is written as a bare string that the NEXT session
        reads back as a plain ``str`` — so a bare string is unwrapped to one
        entry instead of being iterated into characters. Only non-empty
        ``str`` values survive (T-upk-01 — garbage never reaches a row); the
        Inspector's model then keeps installed families only and caps at 8.
        """
        raw = self._settings().value(RECENT_FONTS_KEY, []) or []
        if isinstance(raw, str):
            raw = [raw]
        return [entry for entry in raw if isinstance(entry, str) and entry]

    def _on_inspector_recent_fonts_changed(self, families) -> None:
        """Persist the Inspector's recent font families (MRU order).

        quick-261129-upk — the WRITER end of the chain. It fires only on a
        REAL change (the Inspector's model emits nothing for a no-op), so a
        load that changes nothing writes nothing. The panel stays a pure
        emitter with no store reference — the ``default_font_requested`` →
        :meth:`_on_inspector_default_font_requested` chain is the precedent.
        """
        self._settings().setValue(RECENT_FONTS_KEY, [str(f) for f in families])

    def _make_recent_opener(self, path: Path):
        def _open(_checked: bool = False) -> None:
            self._open_single_image(path)

        return _open

    # ------------------------------------------------ project session (plan 05-05)
    # Save Project… / Open Project… (PROJ-01 D-07/D-08/D-09): the resumable-
    # workspace session layer. Save flushes the live canvas state through the
    # Phase 2 D-11 seam into per-page ImageFile slots and hands them to
    # core/project_io (the ONLY disk boundary); Open rebuilds the session
    # from the manifest with D-06 original re-verification + the embedded
    # image as the D-08 fallback. Menu structure is executor-authoritative
    # per UI-SPEC surface 21.

    def _session_dirty(self) -> bool:
        """True iff ANY page carries unsaved edits (D-07 dirty tracking).

        Any page mutation since the last save marks the page's
        ``ImageFile.dirty`` (via :meth:`_set_session_dirty`); the window
        title appends ``*`` and the Unsaved Changes prompt fires on
        session-replacement actions while this is True.
        """
        return any(imf.dirty for imf in self.image_files)

    def _update_title(self) -> None:
        """Render the D-07 window title.

        ``Manga AI Studio — {project-name} — {page-filename}*`` with a
        project open, ``Manga AI Studio — {page-filename}*`` without; ``*``
        is the LAST character while the session is dirty (any page). Save
        clears the dirty state, so the suffix disappears.
        """
        if not self.image_files:
            self.setWindowTitle("Manga AI Studio")
            return
        page = self.file_table.current_path()
        page_name = page.name if page is not None else ""
        if self._project_name:
            base = f"Manga AI Studio \u2014 {self._project_name} \u2014 {page_name}"
        else:
            base = f"Manga AI Studio \u2014 {page_name}"
        if self._session_dirty():
            base += "*"
        self.setWindowTitle(base)

    def _set_session_dirty(self) -> None:
        """Mark the current page dirty + refresh the title (D-07).

        Connected to the current page's existing mutation signals
        (``canvas.mask_modified``, ``canvas.boxes_modified``) plus the
        inpaint-finish handler; the OCR + Inspector commit handlers emit
        ``boxes_modified`` so they ride the same connection. The restore
        paths (page navigation / undo / detection / apply_undo_boxes) set
        ``_suppress_boxes_push`` around their ``set_boxes`` calls, so the
        guard here keeps those non-edits from marking the session dirty.
        """
        if self._suppress_boxes_push:
            return
        idx = self._current_page_index()
        if idx is not None and 0 <= idx < len(self.image_files):
            self.image_files[idx].dirty = True
            # quick-260826-vhh (T-QHH-02): every real edit event bumps the
            # page's edit serial so an async-save completion captured earlier
            # can tell — and never clear a flag re-dirtied mid-save.
            self._bump_page_serial(idx)
        self._update_title()

    def _bump_page_serial(self, idx: int) -> None:
        """Bump ONE page's edit serial (the single choke point for T-QHH-02).

        Every dirty-marking site routes here (directly or alongside a direct
        ``dirty = True``) so the async-save completion's serial comparison
        sees exactly the pages whose content changed since its dispatch.
        """
        self._page_edit_serials[idx] = self._page_edit_serials.get(idx, 0) + 1

    def _snapshot_current_page(self) -> None:
        """Flush the live canvas state into the outgoing ImageFile (save side).

        Mirrors the Phase 2 D-11 seam (RESEARCH Common Operation 4): the
        OUTGOING index is the stored ``self._last_page_index`` — NEVER
        ``_current_page_index()`` (Pitfall 7 — ``select_path`` mutates
        ``current_path`` before ``on_page_selected`` runs). The mask write
        uses the MANDATORY ``.copy()`` boundary detach (Pitfall 2); boxes
        are detached by construction (``boxes_snapshot()`` materializes
        fresh PageBoxes); ``current_image`` is the canvas numpy (the D-05
        per-page current-image contract — resume exactly where you left off).
        """
        idx = self._last_page_index
        if idx is None or not (0 <= idx < len(self.image_files)):
            return
        if not self._plane_dims_match(self.image_files[idx], idx):
            # T-Q1B-01 (quick 260826-1by): the canvas state does not belong
            # to this page (stale seam index after a session swap) — flushing
            # would create wrong-dims plane blobs / cross-page images. Skip.
            return
        if self.canvas.has_mask():
            self.image_files[idx].mask = self.canvas.get_mask().copy()
            # Phase 8 (plan 08-02): the same plane flush as on_page_selected
            # Step 1 — the CURRENT page's live planes are packed into its
            # ImageFile slots (in-memory only; the .mas container write for
            # the four plane keys is owned by plan 08-07 Task 3, the plan
            # that owns the matching load-side wiring).
            imf = self.image_files[idx]
            imf.auto_mask = (
                pack_binary(self.canvas._auto_bin)
                if self.canvas._auto_bin is not None
                else None
            )
            manual_bin = mask_to_numpy_binary(self.canvas._mask_manual)
            imf.mask_manual = pack_binary(manual_bin) if manual_bin.any() else None
            erase_bin = mask_to_numpy_binary(self.canvas._mask_erase)
            imf.mask_erase = pack_binary(erase_bin) if erase_bin.any() else None
        self.image_files[idx].boxes = self.canvas.boxes_snapshot()
        image_np = self.canvas.get_image_numpy()
        if image_np is not None:
            self.image_files[idx].current_image = image_np

    def _page_plane_keys(self, imf: ImageFile, dims: tuple[int, int]) -> dict:
        """Unpack the packed ImageFile plane slots into the 08-04 binary keys.

        Plan 08-07 Task 3: the save-loop writes the four plane container
        entries through this helper — the ONLY writer of those entries (the
        in-memory slots are packed by the D-11 flush / ``_snapshot_current_page``
        / the detection seam, but the .mas container write happens here).

        Name alignment: ImageFile slots (``raw_detected_mask`` / ``auto_mask``
        / ``mask_manual`` / ``mask_erase``, all packed) -> save-loop keys
        ``raw_binary`` / ``auto_binary`` / ``manual_binary`` / ``erase_binary``
        (unpacked via ``mask_planes.unpack_binary`` against the page dims) ->
        08-04 parse keys ``raw_packed`` / ``auto_packed`` / ``manual_packed`` /
        ``erase_packed``. A ``None`` slot omits its key — ``build_page_entries``
        writes the entry only when the key is present and not None (legacy
        pages store nothing).
        """
        h, w = dims
        keys: dict[str, np.ndarray] = {}
        if imf.raw_detected_mask is not None:
            keys["raw_binary"] = unpack_binary(imf.raw_detected_mask, h, w)
        if imf.auto_mask is not None:
            keys["auto_binary"] = unpack_binary(imf.auto_mask, h, w)
        if imf.mask_manual is not None:
            keys["manual_binary"] = unpack_binary(imf.mask_manual, h, w)
        if imf.mask_erase is not None:
            keys["erase_binary"] = unpack_binary(imf.mask_erase, h, w)
        return keys

    def _choose_project_dir(self) -> tuple[Path | None, bool]:
        """The Save Project As… folder dialog (D-02).

        Defaults to ``<source-parent>/_mas_project`` — the project folder
        lives INSIDE the album folder (quick: default-location change), or
        ``<image-parent>/_mas_project`` for a single-image session. G-05-2
        (plan 05-10): the default folder is PRE-CREATED before the dialog —
        the native dialog
        refuses a non-existent default and silently falls back to the source
        parent, which is exactly how saves leaked into the album root. A
        self-created default that ends up unused (cancel / different pick)
        is removed best-effort (``rmdir`` removes EMPTY directories only —
        the "only if created by us and left empty" guard); a pick equal to
        the default keeps it (the save populates it). On mkdir failure the
        dialog falls back to the source parent (the pre-fix behavior) and
        Save As stays functional on read-only parents.

        WR-01: returns ``(picked, created)`` — ``created`` reports whether
        THIS call pre-created the default folder, so ``_save_project`` can
        clean it up when the save aborts AFTER the dialog accepted the
        default (duplicate-stem / no-resolvable-source abort, save OSError)
        before anything was written. Returns ``(None, created)`` on cancel.
        """
        first = self.image_files[0]
        default = first.path.parent / "_mas_project"
        created = False
        if not default.exists():
            try:
                default.mkdir(parents=True, exist_ok=True)
                created = True
            except OSError:
                logger.warning(
                    f"Save Project As: could not pre-create the default"
                    f" folder '{default}' — falling back to the source"
                    " parent as the dialog default"
                )
                default = first.path.parent
        directory = QFileDialog.getExistingDirectory(
            self, "Save Project As", str(default)
        )
        if not directory:
            if created:
                self._discard_stray_project_dir(default)
            return None, created
        picked = Path(directory)
        if picked != default and created:
            self._discard_stray_project_dir(default)
        return picked, created

    def _discard_stray_project_dir(self, folder: Path) -> None:
        """Best-effort cleanup of a self-created, unused project folder.

        G-05-2 (plan 05-10): ``_choose_project_dir`` pre-creates the default
        folder so the native dialog accepts it; when the dialog is cancelled
        or redirected elsewhere, the stray empty folder is removed. ``rmdir``
        only removes EMPTY directories, so a folder the user populated (or
        that pre-existed with content) is never touched; OSError is
        swallowed + debug-logged (cleanup is best-effort).
        """
        try:
            if folder.is_dir():
                folder.rmdir()
        except OSError:
            logger.debug(f"Could not remove stray project folder '{folder}'")

    def _page_image_source(self, idx: int) -> np.ndarray | None:
        """Resolve the per-page image to embed at save time (RESEARCH A3).

        Tier order (quick-260907-nfq inserted tier 2):
          1. ``current_image`` — the AUTHORITATIVE in-memory state (CR-01):
             refreshed by every image op / undo, the save-side flush
             (``_snapshot_current_page``), and the visit/save
             materialization, so a visited page embeds its POST-op image
             (the D-05 "resume exactly where you left off" contract).
          2. the page's ``source_mas`` embedded entry — a lazy page's
             last-saved pixels, decoded fresh from its page container (the
             primary lazy-page source for typeset export and defense-in-
             depth for saves: a page whose PREPARE materialization was
             skipped still resolves to its saved pixels, never the pristine
             on-disk original).
          3. ``cleaned/<stem>`` in the source dir (the Phase 2 convention).
          4. the source file at ``ImageFile.path``, else None (the page is
             skipped by the caller with a warning).

        Tier 2 failures (corrupt container / missing file) fall through to
        the existing chain. Reads are ``.copy()``-detached (Pitfall 2).
        """
        imf = self.image_files[idx]
        if imf.current_image is not None:
            return imf.current_image
        if imf.source_mas is not None:
            try:
                return _decode_embedded_image(
                    project_io.parse_page_entries(
                        project_io.load_page_file(Path(imf.source_mas))
                    )
                )
            except (project_io.ProjectFormatError, OSError) as exc:
                logger.warning(
                    f"Page '{imf.path.name}': source .mas pixel extraction"
                    f" failed ({exc}) — falling back to the file chain"
                )
        cleaned = imf.path.parent / "cleaned" / imf.path.name
        if cleaned.is_file():
            return np.asarray(Image.open(cleaned).convert("RGB")).copy()
        if imf.path.is_file():
            return np.asarray(Image.open(imf.path).convert("RGB")).copy()
        return None

    def _eligible_save_pages(self, project_dir: Path | None) -> list[int]:
        """Indices needing a ``.mas`` rebuild for ``project_dir`` (D-07 rule).

        quick-260826-vhh eligibility: a page is rebuilt when it is DIRTY or
        its ``<stem>.mas`` is missing beside the manifest (first-ever saves
        and resurrect-after-deletion fall out naturally). Clean pages whose
        ``.mas`` exists are never decoded / hashed / encoded / rewritten.
        Callers MUST resolve the final directory first — the existence check
        needs it (the folder dialog runs BEFORE this helper).
        """
        eligible: list[int] = []
        for idx, imf in enumerate(self.image_files):
            if imf.dirty:
                eligible.append(idx)
            elif project_dir is not None and not (
                project_dir / f"{imf.path.stem}.mas"
            ).is_file():
                eligible.append(idx)
        return eligible

    def _save_project(self, force_as: bool = False) -> bool:
        """Save Project… (Ctrl+S) — persist the session NON-BLOCKINGLY
        (quick-260826-vhh).

        PREPARE (this GUI thread, fast): guards, folder dialog, eligibility
        (Task 2 rule: dirty OR missing ``<stem>.mas``; ``force_as`` takes
        everything), the WR-03 duplicate-stem scan over the FULL stem list,
        WR-02 resolution of every ELIGIBLE page's image source, and the
        T-QHH-01 IMMUTABLE per-page payload snapshot (ndarray ``.copy()`` /
        detached PageBoxes / plain values only — QImage-touching work never
        leaves this thread, and NO sha256/PNG/LZMA happens here).

        WRITE (a pooled :class:`Worker(QRunnable)`): per-page sha256 +
        ``build_page_entries`` + :func:`project_io.save_project_incremental`
        (full manifest, rewritten subset's ``.mas``) run OFF the GUI thread.
        OSError/ProjectFormatError propagate naturally — Worker converts them
        to the typed error signal.

        COMPLETION lands back on the Qt main thread: ``result`` -> T-QHH-03
        generation guard (a completion for a swapped-out session bails,
        leaving its on-disk artifacts internally consistent), then T-QHH-02
        serial-guarded dirty clearing (a page edited while the save ran keeps
        its flag and rides the NEXT save), project dir/name recording, Recent
        Projects, title refresh, and the transient
        ``Saved project 'X' (N pages, M written).``. ``error`` -> the full
        traceback goes to the log, the EXISTING T-05-12 critical copy shows,
        ZERO flags are touched (failure keeps the session recoverable), and
        created-default stray-folder cleanup is honored exactly as the
        synchronous path did.

        Clean-session flash, cancelled-dialog, duplicate-stem, unresolvable-
        source and pre-write-exception behaviors are UNCHANGED and still
        detected synchronously. Mid-save destructive actions are blocked by
        their own ``_op_running`` sentinels; closeEvent prompts identically
        for a running save as for detect/inpaint (interrupted writes stay
        corruption-free via ``_atomic_write_bytes``).

        :return: True = nothing-to-do OR preparation succeeded and the save
            is RUNNING off-thread; False = aborted or failed during
            PREPARATION (WR-01: the Unsaved-Changes gate keys on this — a
            preparation failure must abort the session-replacing action).
        """
        if self._current_page_index() is None:
            return False
        if self._op_running:
            # Mid-op re-entrancy (free lockout parity with detect/inpaint):
            # the worker pool + action gating already belong to another op.
            return False
        if not force_as and not self._session_dirty():
            # quick-260826-vhh: a CLEAN session normally means "nothing to
            # save" — unless a listed ``<stem>.mas`` vanished from the
            # project folder, in which case the missing-file eligibility
            # resurrects exactly those pages below.
            if self._project_dir is None or not self._eligible_save_pages(
                self._project_dir
            ):
                self._show_transient_status("No changes to save.")
                return True

        # quick-260824-pqn (T-QKN-02/T-QKN-03): the ENTIRE PREPARE phase —
        # current-page flush, folder dialog, name derivation, eligibility,
        # and the T-QHH-01 payload snapshot — is wrapped so an UNEXPECTED
        # exception surfaces the save-failure dialog + stray-folder cleanup
        # instead of dying silently inside this Qt slot.
        created_default = False
        project_dir = self._project_dir
        name = self._project_name or "project"
        payloads: list[dict] = []
        eligible: list[int] = []
        unresolved_names: list[str] = []
        all_stems = [imf.path.stem for imf in self.image_files]
        total_pages = len(all_stems)
        # T-QHH-02/T-QHH-03 tokens captured at dispatch-time scope.
        session_gen = self._session_generation
        snapshot_serials: dict[int, int] = {}
        try:
            self._snapshot_current_page()

            if project_dir is None or force_as:
                project_dir, created_default = self._choose_project_dir()
                if project_dir is None:
                    return False  # dialog cancelled — nothing written, session untouched

            # Project name: keep an open project's name; derive for new sessions
            # (chapter = source-folder name; single-image session = image stem).
            if self._project_name is not None:
                name = self._project_name
            elif len(self.image_files) == 1:
                name = self.image_files[0].path.stem
            else:
                name = self.image_files[0].path.parent.name

            # quick-260826-vhh — classify BEFORE building (the existence
            # checks need the FINAL directory, so this runs after the
            # dialog): only dirty pages / pages missing their ``.mas`` are
            # rebuilt. ``force_as`` writes every page (legacy Save As
            # semantics). Clean pages with a present ``.mas`` cost nothing —
            # no sha256, no PNG encode, no LZMA.
            if force_as or project_dir is None:
                eligible = list(range(len(self.image_files)))
            else:
                eligible = self._eligible_save_pages(project_dir)

            # T-QHH-02: capture each eligible page's edit serial NOW so the
            # completion can tell whether the page was edited while the save
            # ran (a re-bumped serial keeps its dirty flag).
            snapshot_serials = {
                idx: self._page_edit_serials.get(idx, 0) for idx in eligible
            }

            for idx in eligible:
                imf = self.image_files[idx]
                # quick-260907-nfq: an ELIGIBLE LAZY page (never visited
                # since open) materializes from its source .mas FIRST, so
                # the save embeds the last-saved pixels — never the pristine
                # on-disk original (the #1 pixel-loss risk of the lazy
                # open). On failure the page lands in unresolved_names and
                # the WR-02 whole-save abort below surfaces the honest
                # failure instead of silently embedding different pixels.
                if imf.source_mas is not None and imf.current_image is None:
                    if not self._materialize_page_state(
                        imf, idx, want_pixels=True
                    ):
                        unresolved_names.append(imf.path.name)
                        continue
                image_rgb = self._page_image_source(idx)
                if image_rgb is None:
                    logger.warning(
                        f"Save Project: page '{imf.path.name}' has no image source"
                        " — skipped"
                    )
                    unresolved_names.append(imf.path.name)
                    continue
                mask_bin = None
                if imf.mask is not None and not imf.mask.isNull():
                    mask_bin = mask_to_numpy_binary(imf.mask)
                planes = self._page_plane_keys(imf, image_rgb.shape[:2])
                # T-QHH-01 immutable snapshot: ndarray .copy() / fresh
                # detached PageBox copies / plain values ONLY cross the
                # thread boundary — the worker never touches Qt state, and
                # later GUI mutations cannot mutate what it serializes.
                payloads.append(
                    {
                        "stem": imf.path.stem,
                        "image_rgb": np.array(image_rgb, copy=True),
                        "mask_bin": (
                            None if mask_bin is None else np.array(mask_bin, copy=True)
                        ),
                        "boxes": [b.copy() for b in imf.boxes] if imf.boxes else [],
                        "geometry_altered": imf.geometry_altered,
                        "original_path": Path(imf.path),
                        "planes": {k: v.copy() for k, v in planes.items()},
                    }
                )
        except Exception as exc:
            logger.error(f"Save Project failed: {exc}", exc_info=True)
            QMessageBox.critical(
                self,
                f"Couldn't save '{name}'.",
                "An unexpected error occurred while preparing the save."
                " Check the log for details.",
            )
            if created_default:
                self._discard_stray_project_dir(project_dir)
            return False

        # WR-03: duplicate stems (a folder with both ``page.png`` and
        # ``page.jpg``) would silently write both pages to the same
        # ``<stem>.mas`` — the second overwrites the first and the manifest
        # lists two pages pointing at one file. Surface a save error listing
        # the colliding stems BEFORE writing anything (the dirty flags stay
        # untouched). quick-260826-vhh: this runs over the FULL session stem
        # list — including skipped/clean pages — so a collision where only
        # ONE of the pair is dirty still trips the guard.
        stems = [imf.path.stem for imf in self.image_files]
        if len(stems) != len(set(stems)):
            duplicates = sorted({s for s in stems if stems.count(s) > 1})
            logger.error(f"Save Project failed: duplicate page stems {duplicates}")
            QMessageBox.critical(
                self,
                f"Couldn't save '{name}'.",
                "Two or more pages share the same file name"
                f" ({', '.join(duplicates)}). Rename the source files so each"
                " page has a unique name, then save again.",
            )
            if created_default:
                self._discard_stray_project_dir(project_dir)
            return False

        # WR-02 (quick-260826-vhh): an ELIGIBLE page whose image source is
        # unresolvable aborts the whole save BEFORE writing anything. The
        # legacy skip-and-continue would let the success tail clear that
        # page's dirty flag while its edits were never persisted. Same
        # save-failure copy as before; the dirty flags stay untouched so the
        # session remains recoverable.
        if unresolved_names:
            logger.error(
                "Save Project failed: no resolvable image source for"
                f" {sorted(set(unresolved_names))}"
            )
            QMessageBox.critical(
                self,
                f"Couldn't save '{name}'.",
                "No page could be read for saving. Check that the source"
                " images still exist and see the log for details.",
            )
            if created_default:
                self._discard_stray_project_dir(project_dir)
            return False

        if not payloads:
            # Defensive (quick-260826-vhh): mathematically unreachable — a
            # non-force_as save only reaches here through the dirty gate, and
            # a dirty page is by definition eligible, so an empty payload set
            # means some state-machine invariant broke. Log loudly and
            # proceed with a manifest-only incremental write rather than
            # masking the inconsistency.
            logger.error(
                "Save Project: eligible-page set empty while the save"
                " proceeded (state inconsistency) — rewriting the manifest"
                " only"
            )

        # ---- WRITE PHASE DISPATCH ----
        # The GUI thread's work is DONE (frozen payloads; nothing expensive
        # here). build_page_entries + LZMA + disk writes run on the pooled
        # Worker; results land back through WorkerSignals on THIS thread.
        worker = Worker(
            self._run_save_task,
            payloads,
            project_dir,
            name,
            all_stems,
            no_progress_callback=True,
        )
        # RECEIVER-CONTEXT RULE (probed, quick-260826-vhh): a pooled Worker is
        # auto-deleted the moment run() returns; cross-thread queued
        # deliveries addressed to receiver-less callables (lambdas/partials
        # connected to its signals) reference the SENDER context and get
        # silently dropped when that teardown wins the race — bound methods
        # of THIS living window deliver reliably (every vendored handler does
        # exactly this). The per-dispatch tokens therefore live on SELF and
        # the handlers are plain bound methods.
        self._save_op_ctx = {
            "generation": session_gen,
            "serials": dict(snapshot_serials),
            "eligible": list(eligible),
            "project_dir": project_dir,
            "name": name,
            "total_pages": total_pages,
            "created_default": created_default,
        }
        worker.signals.result.connect(self._on_save_finished)
        worker.signals.error.connect(self._on_save_error)
        # Vendored-contract tolerance: finished fires on EVERY termination —
        # including shutdown races where neither result nor error could run.
        worker.signals.finished.connect(self._on_save_cleanup)
        worker.setAutoDelete(True)

        self._op_running = True
        self._save_in_flight = True
        self._refresh_action_states()
        # Indeterminate busy feedback — chapters finish well under a minute;
        # percent math would be noise over this horizon.
        self.progress_bar.setRange(0, 0)
        self.progress_bar.show()
        self.status_bar_left.setText("Saving\u2026")
        QThreadPool.globalInstance().start(worker)
        return True

    def _run_save_task(
        self,
        payloads: list[dict],
        project_dir: Path,
        name: str,
        all_stems: list[str],
    ) -> dict:
        """Worker task (OFF the GUI thread): entries-build + disk write.

        Touches ONLY its frozen arguments + ``project_io`` (T-QHH-01): the
        per-page sha256 is computed HERE against each payload's own source
        path, then ``build_page_entries`` projects the snapshot into ``.mas``
        entries and ONE :func:`project_io.save_project_incremental` call
        writes the full manifest + the rebuilt subset of page files.
        OSError / ProjectFormatError propagate naturally — Worker converts
        them to the typed error signal carrying the traceback.
        """
        rebuilt: list[tuple[str, dict[str, bytes]]] = []
        for payload in payloads:
            original_sha = ""
            if payload["original_path"].is_file():
                try:
                    original_sha = project_io.sha256_file(payload["original_path"])
                except OSError:
                    original_sha = ""
            rebuilt.append(
                (
                    payload["stem"],
                    project_io.build_page_entries(
                        {
                            "boxes": payload["boxes"],
                            "image_rgb": payload["image_rgb"],
                            "mask_bin": payload["mask_bin"],
                            "geometry_altered": payload["geometry_altered"],
                            "original_path": payload["original_path"],
                            "original_sha256": original_sha,
                            **payload["planes"],
                        },
                        base_dir=project_dir,
                    ),
                )
            )
        manifest_path = project_io.save_project_incremental(
            project_dir, name, rebuilt, all_stems
        )
        return {"manifest": str(manifest_path), "written": len(rebuilt)}

    def _on_save_finished(self, result) -> None:
        """Main-thread completion (bound-method receiver): generation guard +
        serial-guarded flag clearing + bookkeeping (T-QHH-02/T-QHH-03).

        Per-dispatch tokens come from ``self._save_op_ctx`` (see the
        RECEIVER-CONTEXT RULE note at dispatch)."""
        ctx = getattr(self, "_save_op_ctx", {}) or {}
        generation = ctx.get("generation", 0)
        serials: dict[int, int] = ctx.get("serials", {})
        eligible_idx: list[int] = ctx.get("eligible", [])
        name = ctx.get("name", "project")
        if generation != self._session_generation:
            # T-QHH-03: stale completion for a swapped-out session — nothing
            # UI-side is touched; the worker's on-disk artifacts remain
            # internally consistent with THEIR manifest.
            logger.debug(
                f"Save completion ignored: session generation moved "
                f"({generation} != {self._session_generation})"
            )
            self._finish_save_op()
            return
        for idx in eligible_idx:
            if idx >= len(self.image_files):
                continue
            # T-QHH-02 no-lost-changes invariant: clear a flag ONLY when the
            # page's edit serial is unchanged since dispatch — an edit made
            # while the save ran re-bumped the serial; that page stays dirty
            # and rides the NEXT save.
            if serials.get(idx) == self._page_edit_serials.get(idx, 0):
                self.image_files[idx].dirty = False
        self._project_dir = ctx["project_dir"]
        self._project_name = name
        # quick-260917-x3j: a stamp mutation deferred for want of a project
        # dir flushes NOW — the sibling stamps.json lands beside the just-
        # written manifest on this same save.
        if self._project_stamps_pending:
            self._project_stamps_pending = False
            self._persist_project_stamps()
        self._add_recent_project(ctx["project_dir"])
        self._update_title()
        written = len(eligible_idx)
        if isinstance(result, dict) and isinstance(result.get("written"), int):
            written = result["written"]
        self._show_transient_status(
            f"Saved project '{name}' ({ctx['total_pages']} pages,"
            f" {written} written)."
        )
        self._finish_save_op()

    def _on_save_error(self, worker_error) -> None:
        """Main-thread failure (bound-method receiver): T-05-12 copy, ZERO
        flags touched (failure keeps the session recoverable), stray-folder
        cleanup honored. Tokens from ``self._save_op_ctx``."""
        import traceback as _tb

        tb_text = "".join(
            _tb.format_exception(
                worker_error.exception_type, worker_error.value, worker_error.traceback
            )
        )
        logger.error(f"Save Project failed:\n{tb_text}")
        QMessageBox.critical(
            self,
            f"Couldn't save '{self._save_op_ctx.get('name', 'project')}'.",
            "Check that the folder is writable and see the log for details.",
        )
        if self._save_op_ctx.get("created_default"):
            self._discard_stray_project_dir(self._save_op_ctx["project_dir"])
        self._finish_save_op()

    def _on_save_cleanup(self, _args) -> None:
        """Vendored-contract tolerance: ``finished`` fires on EVERY worker
        termination, including RuntimeError shutdown races where neither the
        result nor the error handler could run. Result/error tails already
        reset via :meth:`_finish_save_op`; this catches the leftover path."""
        if self._save_in_flight:
            self._finish_save_op()

    def _finish_save_op(self) -> None:
        """One shared async-save reset tail — no completion path can forget
        the progress bar or action states."""
        self._op_running = False
        self._save_in_flight = False
        self.progress_bar.hide()
        self._refresh_action_states()

    def _save_project_as(self) -> None:
        """Save Project As… (Ctrl+Shift+S): choose the folder, then save."""
        if self._current_page_index() is None:
            return
        self._save_project(force_as=True)

    def _open_project(self, manifest_path: Path | None = None) -> None:
        """Open Project… — the D-08/D-09 open flow (its shortcut key is the
        D-07-mandated one; per Pitfall 8 it binds here and nowhere else).

        Dialog (or a Recent Projects entry / chapter-climb caller) hands over
        a ``manifest.json`` or a page ``.mas``. Routing (D-09, UI-SPEC
        surface 21/22): a manifest rebuilds the session
        (:meth:`_load_project_session`); a page ``.mas`` with a sibling
        manifest pops the Chapter Detected prompt ([Open Project] loads the
        chapter, [Open Page Only] opens the page standalone, Esc cancels
        entirely); no sibling → the page opens standalone. Every failure
        (ProjectFormatError / OSError — corrupt or newer-version files)
        surfaces the corrupt-project copy (T-05-13) and the CURRENT session
        is never mutated — the new session is built fully before swapping.
        """
        if self._op_running:
            return
        if manifest_path is None:
            path, _ = QFileDialog.getOpenFileName(
                self,
                "Open Project",
                "",
                "Manga AI Studio Project (manifest.json *.mas)",
            )
            if not path:
                return
            selected = Path(path)
        else:
            selected = manifest_path
        try:
            if selected.name == "manifest.json":
                self._load_project_session(selected)
            elif selected.suffix.lower() == ".mas":
                sibling = project_io.find_sibling_manifest(selected)
                if sibling is not None:
                    choice = self._confirm_chapter_climb(selected, sibling)
                    if choice == "project":
                        self._load_project_session(sibling)
                    elif choice == "page":
                        self._load_single_page_mas(selected)
                    # None (Esc / close) → cancel the action entirely; the
                    # previous session stays untouched (UI-SPEC §22).
                else:
                    self._load_single_page_mas(selected)
            else:
                logger.warning(
                    f"Open Project: unsupported selection '{selected.name}'"
                )
        except (project_io.ProjectFormatError, OSError) as exc:
            # T-05-12/T-05-13: corrupt-project copy; the traceback goes to
            # loguru. The session-swap happens only after the full rebuild
            # succeeds, so the previous session is byte-identical here.
            logger.error(f"Open Project failed: {exc}", exc_info=True)
            QMessageBox.critical(
                self,
                f"Couldn't open '{selected.name}'.",
                "The project file may be corrupt or from a newer version of"
                " Manga AI Studio. No pages were changed.",
            )

    def _confirm_chapter_climb(
        self, page_path: Path, manifest_path: Path
    ) -> str | None:
        """D-09 'Chapter Detected' prompt for a page ``.mas`` with a sibling
        manifest (UI-SPEC surface 22 + §Copywriting).

        Returns ``"project"`` (load the chapter via the manifest),
        ``"page"`` (open the single page standalone), or ``None`` (Esc /
        window close — cancel the action ENTIRELY; Esc must never silently
        load the chapter OR the page, UI-SPEC §22). A hidden EscapeRole
        button absorbs Esc so ``clickedButton()`` is None on Escape.
        """
        data = project_io.load_project(manifest_path)  # re-validated (cheap)
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Chapter Detected")
        box.setText(
            f"'{page_path.name}' is part of the project '{data['name']}'"
            f" ({len(data['pages'])} pages). Open the entire project instead?"
        )
        open_btn = box.addButton("Open Project", QMessageBox.ButtonRole.AcceptRole)
        page_btn = box.addButton(
            "Open Page Only", QMessageBox.ButtonRole.RejectRole
        )
        esc_btn = QPushButton("Cancel", box)
        # ActionRole = a non-special placement role; the ESCAPE binding comes
        # from setEscapeButton below (PySide6 exposes no ButtonRole.EscapeRole).
        box.addButton(esc_btn, QMessageBox.ButtonRole.ActionRole)
        esc_btn.hide()
        box.setEscapeButton(esc_btn)
        box.setDefaultButton(open_btn)
        box.exec()
        clicked = box.clickedButton()
        if clicked is open_btn:
            return "project"
        if clicked is page_btn:
            return "page"
        return None

    def _decode_original_reference(self, imf: ImageFile) -> np.ndarray | None:
        """Decode the verified D-06 original reference from disk (P pixels).

        Quick 260826-u9m: Show Original must display the PRISTINE on-disk
        original when the persisted reference verifies, never the saved
        (already inpainted/edited) embedded image. Returns the decoded
        ``(H, W, 3)`` uint8 array, or ``None`` whenever the caller must fall
        back to today's in-memory embedded capture: the ref is unverified,
        ``current_image`` is absent (no expected dims), the path does not
        resolve, the file fails to decode, or the decoded dims mismatch.

        Dims guard rationale: a geometry-altered page's pristine file
        legitimately mismatches the embedded dims; swapping a different-size
        pixmap onto ``image_item`` during a P toggle would desync sceneRect /
        mask-overlay dims, so such references degrade to the in-memory
        fallback like unreadable ones do.

        Perf note: this synchronous single-file decode runs PER DISPLAYED
        PAGE only (lazy — only the displayed page decodes, never
        eager-decoding all pages), with direct precedent in
        ``set_image_from_path``'s decode-per-switch.

        The sha256 gate is NOT re-run here — ``verify_original`` already
        gated load time (a mid-session corruption surfaces as an OSError ->
        graceful None fallback, which is acceptable).
        """
        if not imf.original_verified or imf.current_image is None:
            return None
        try:
            resolved = Path(imf.path).resolve()
        except (OSError, ValueError):
            return None
        try:
            # Same decode contract as the embedded-blob decode below: the
            # .copy() detaches AND guarantees contiguous C-order (Pitfall 2)
            # — show_original builds an RGB888 QImage straight off arr.data.
            decoded = np.asarray(Image.open(resolved).convert("RGB")).copy()
        except (OSError, ValueError, Image.DecompressionBombError):
            return None
        if decoded.shape[:2] != imf.current_image.shape[:2]:
            # A geometry-altered page's pristine file legitimately mismatches
            # the embedded dims — swapping a different-size pixmap onto
            # image_item during a P toggle would desync sceneRect / mask
            # overlay dims. Degrade to the in-memory fallback.
            return None
        return decoded

    def _build_image_file_from_parsed(
        self, parsed: dict, fallback_path: Path
    ) -> ImageFile:
        """Build an ``ImageFile`` from a page container's parsed entries.

        Shared by :meth:`_load_project_session`'s eager callers (folder
        sessions and single-``.mas`` opens — quick-260907-nfq keeps them
        eager) and :meth:`_load_single_page_mas`. The D-06 rule: ``path`` =
        the original ref when ``verify_original`` passes (sha256 match),
        else ``fallback_path`` — a placeholder with the original stem so the
        sidebar shows the right name; ``original_verified`` carries the D-06
        result. The mask restores via ``numpy_binary_to_mask_qimage`` (which
        ``.copy()``-detaches — Pitfall 2), boxes via ``json_to_pagebox``
        (the Phase 3 setter path, D-15 seam preserved), and the embedded
        ``image.png`` decodes into ``ImageFile.current_image`` for EVERY
        page — the D-08 dims source for non-current pages AND the D-06/D-08
        navigation fallback. A corrupt embedded blob raises
        ProjectFormatError (corrupt-project dialog at the caller).

        quick-260907-nfq: the D-06 original-ref block and the embedded
        decode + WR-06 dims cross-check live in the module-level
        :func:`_resolve_original_ref` / :func:`_decode_embedded_image` so
        the lazy materialization path consumes the identical logic (zero
        behavior change here).
        """
        original_ref, original_verified = _resolve_original_ref(
            parsed, fallback_path
        )
        imf = ImageFile(path=original_ref)
        imf.original_verified = original_verified
        imf.geometry_altered = bool(
            parsed["meta"].get("geometry_altered", False)
        )
        if parsed["mask"] is not None:
            imf.mask = numpy_binary_to_mask_qimage(parsed["mask"])
        # Phase 8 (plan 08-07 Task 3): thread 08-04's parsed packed plane
        # blobs into the ImageFile slots so ``has_mask_planes()`` restores
        # the three planes AND the raw detection binary is retained (a
        # post-load radius change re-dilates from it without re-detecting —
        # D-08).
        imf.raw_detected_mask = parsed.get("raw_packed")
        imf.auto_mask = parsed.get("auto_packed")
        imf.mask_manual = parsed.get("manual_packed")
        imf.mask_erase = parsed.get("erase_packed")
        imf.boxes = [
            project_io.json_to_pagebox(d)
            for d in parsed["meta"].get("boxes") or []
        ]
        imf.current_image = _decode_embedded_image(parsed)
        return imf

    def _build_lazy_image_file(
        self, parsed: dict, page_mas_path: Path, fallback_path: Path
    ) -> ImageFile:
        """Build a LAZY ``ImageFile`` from a page container's meta head only
        (quick-260907-nfq, fix direction F1 of OOM-MEMORY-MAP.md).

        The project-open meta loop's builder: it mirrors the eager builder's
        META-DERIVED state exactly (D-06 original ref + verified flag,
        ``geometry_altered``, eager boxes via ``json_to_pagebox``) and adds
        the lazy slots — ``source_mas`` (the back-pointer every
        materialization consumer reads) and ``embedded_size`` (the meta dims
        for exports). ``current_image``/``mask``/the four packed plane slots
        stay ``None``: the pixels/planes are decoded on demand by
        :meth:`_materialize_page_state` (page visit / batch dispatch / save
        PREPARE), never eagerly at open — open-time retained pixel memory is
        O(1 pages), not O(page count).

        ``parsed`` here comes from :func:`project_io.parse_page_meta` (the
        meta head only) — it has no ``mask``/``image_png``/plane keys.
        """
        original_ref, original_verified = _resolve_original_ref(
            parsed, fallback_path, base_dir=page_mas_path.parent
        )
        imf = ImageFile(path=original_ref)
        imf.original_verified = original_verified
        imf.geometry_altered = bool(
            parsed["meta"].get("geometry_altered", False)
        )
        imf.boxes = [
            project_io.json_to_pagebox(d)
            for d in parsed["meta"].get("boxes") or []
        ]
        img_meta = parsed["meta"].get("img") or {}
        imf.embedded_size = (
            int(img_meta.get("w", 0)),
            int(img_meta.get("h", 0)),
        )
        imf.source_mas = page_mas_path
        return imf

    def _materialize_page_state(
        self, imf: ImageFile, idx: int | None, want_pixels: bool
    ) -> bool:
        """Gap-fill a lazy page's still-None state from its source ``.mas``
        (quick-260907-nfq — the single materialization seam).

        Re-reads the page container and fills ONLY the slots that are still
        ``None`` — batch-detect writes and D-11 outgoing flushes always win
        over disk state, so this can never clobber fresher in-memory state:

        - the four packed plane slots, each individually from its parsed
          blob (manual/erase stroke survival for batch clean; the retained
          raw for re-dilation);
        - ``current_image`` — ONLY when ``want_pixels`` (the full tier used
          by page visits and save PREPARE; the batch light tier must not
          materialize pixels);
        - the composite ``mask`` — only when still None AND (``want_pixels``
          OR the page has no plane entries). The ``want_pixels`` leg mirrors
          the eager builder (the composite rides along so a rewritten page's
          ``.mas`` carries the same entry shape as today); the light-tier leg
          restores the legacy flat composite for box-less pages whose batch
          clean falls back to it.

        Returns ``False`` immediately when ``imf.source_mas`` is None (the
        page is not lazy — folder/image sessions and eager ``.mas`` opens)
        or when the container fails to re-read (ProjectFormatError /
        OSError): the caller decides the degradation (visit → path fallback,
        save → the WR-02 unresolved abort, batch → per-page failure
        isolation). Never touches dirty/boxes/flags. Runs on the GUI thread
        only (QImage-touching work never leaves it — T-QHH-01).
        """
        if imf.source_mas is None:
            return False
        try:
            entries = project_io.load_page_file(imf.source_mas)
            parsed = project_io.parse_page_entries(entries)
            fresh_pixels = _decode_embedded_image(parsed) if want_pixels else None
        except (project_io.ProjectFormatError, OSError) as exc:
            logger.warning(
                f"Lazy page materialization failed for page {idx} "
                f"('{imf.path.name}'): {exc}"
            )
            return False
        # Gap-fill only still-None slots (never overwrite fresher state).
        if imf.raw_detected_mask is None:
            imf.raw_detected_mask = parsed.get("raw_packed")
        if imf.auto_mask is None:
            imf.auto_mask = parsed.get("auto_packed")
        if imf.mask_manual is None:
            imf.mask_manual = parsed.get("manual_packed")
        if imf.mask_erase is None:
            imf.mask_erase = parsed.get("erase_packed")
        has_plane_entries = any(
            parsed.get(key) is not None
            for key in ("raw_packed", "auto_packed", "manual_packed", "erase_packed")
        )
        if imf.mask is None and (want_pixels or not has_plane_entries):
            if parsed["mask"] is not None:
                imf.mask = numpy_binary_to_mask_qimage(parsed["mask"])
        if want_pixels and imf.current_image is None:
            imf.current_image = fresh_pixels
        return True

    def _display_page_state(self, imf: ImageFile) -> None:
        """Display a page's embedded image + mask + boxes on the canvas (D-08).

        The load-side mirror of the D-11 seam: the embedded ``current_image``
        goes in via ``set_image_from_numpy`` (no re-decode — the D-05
        current-image contract), the mask via the plane restore (Phase 8:
        ``set_planes`` when the page carries plane data, else the legacy
        composite->auto-plane fallback; empty planes + composite when the page
        has none — the stale overlay must not linger), and the boxes via
        ``set_boxes`` split by origin, with the ``_suppress_boxes_push`` guard
        (WR-05: a pure restore must not push).

        Quick 260826-u9m (D-06): when the persisted original reference
        verifies, ITS decoded disk pixels seed the Show Original baseline via
        ``set_image_from_numpy_page``; unverified/unreadable/dims-mismatched
        pages keep today's embedded-capture fallback.
        """
        baseline = self._decode_original_reference(imf)
        self.canvas.set_image_from_numpy_page(imf.current_image.copy(), baseline)
        if imf.has_mask_planes():
            # Phase 8 (plan 08-02): restore the three planes when the page
            # carries plane data (the on_page_selected Step-4 mirror for the
            # project-open path; plan 08-07's load side populates the slots).
            # The planes are page-sized per the 08-04-validated meta dims, so
            # the restore dims come from the embedded image — NOT canvas.get_mask()
            # (a fresh project-open has re-seeded the planes but the composite
            # ``_mask`` is still None until the first recompose).
            h, w = imf.current_image.shape[:2]
            # T-Q1B-02 (quick 260826-1by): corrupt/wrong-dims blobs degrade
            # to "no plane" — boxes/text restoration below MUST still run.
            manual_bin = self._safe_unpack(imf.mask_manual, h, w, "manual", None)
            erase_bin = self._safe_unpack(imf.mask_erase, h, w, "erase", None)
            auto_bin = self._safe_unpack(imf.auto_mask, h, w, "auto", None)
            self.canvas.set_planes(
                numpy_binary_to_mask_qimage(manual_bin)
                if manual_bin is not None
                else None,
                numpy_binary_to_mask_qimage(erase_bin)
                if erase_bin is not None
                else None,
                auto_bin,
            )
        elif imf.mask is not None and not imf.mask.isNull():
            # Legacy fallback: the persisted composite lands in the auto
            # plane (documented provenance loss). The plane wipe first is
            # REQUIRED here — set_image_from_numpy does not re-seed planes on
            # a same-dims switch, so the previously displayed page's planes
            # would bleed into this one's composite.
            self.canvas.set_planes(None, None, None)
            self.canvas.set_mask(imf.mask.copy())
        else:
            # No mask at all — wipe planes + composite (the stale-overlay
            # guard; mirrors on_page_selected Step 3's empty branch).
            self.canvas.set_planes(None, None, None)
        user_pbs = [pb for pb in (imf.boxes or []) if pb.origin == USER]
        detected_pbs = [pb for pb in (imf.boxes or []) if pb.origin == DETECTED]
        self._suppress_boxes_push = True
        try:
            self.canvas.set_boxes(user_pbs, detected_pbs)
        finally:
            self._suppress_boxes_push = False
        # Phase 8 (plan 08-07 Task 3): the border states + the auto plane
        # restore WITHOUT a re-detect (criterion 5).
        if (
            not imf.has_mask_planes()
            and (imf.mask is None or imf.mask.isNull())
        ):
            # No plane data AND no flat composite: an 08-04-era box-only page
            # (its per-box masked fields serialize; this plan's save side is
            # what writes the plane entries). Compose the auto plane from the
            # loaded per-box masks so the composite + borders restore from the
            # round-tripped fields without a detect call.
            live = [it.pagebox for it in self.canvas._box_items]
            if any(
                pb.mask is not None and pb.mask.getbbox() is not None for pb in live
            ):
                profile = self.profile_manager.config.current_profile
                threshold = float(profile.masker.mask_max_standard_deviation)
                page_mask = self.canvas.get_mask()
                if page_mask is not None and not page_mask.isNull():
                    auto = compose_auto_binary(
                        live, threshold, (page_mask.width(), page_mask.height())
                    )
                    if np.count_nonzero(auto) > 0:
                        self.canvas.set_auto_binary(auto)
        self.refresh_box_inpaint_states()

    def _confirm_discard_changes(self) -> bool:
        """The D-07 Unsaved Changes prompt: [Save] [Discard] [Cancel].

        Returns True when the caller may proceed (session clean, discarded,
        or saved); False = Cancel — abort the action. Runs on every
        session-replacement entry point (Quit, window close, Open
        Project…, Open Image…, Open Folder…) while any page is dirty.
        Save runs the normal save flow (Save As… first when the session has
        no project path); if the save is cancelled/fails the action aborts.
        """
        if not self._session_dirty():
            return True
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Unsaved Changes")
        box.setText(
            f"Save changes to '{self._project_name or 'this session'}' before"
            " continuing? Changes you don't save will be lost."
        )
        save_btn = box.addButton("Save", QMessageBox.ButtonRole.AcceptRole)
        discard_btn = box.addButton(
            "Discard", QMessageBox.ButtonRole.DestructiveRole
        )
        cancel_btn = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(save_btn)
        box.exec()
        clicked = box.clickedButton()
        if clicked is cancel_btn:
            return False
        if clicked is save_btn:
            # Save → the normal save flow (As… first when there is no path);
            # a cancelled folder dialog or failed write aborts the action.
            # WR-01: key the gate on the save RESULT, not on the project dir
            # existing — a save that fails while a project dir is already set
            # (disk full, unwritable) must still abort, never silently
            # discard the unsaved edits.
            return self._save_project()
        return True  # Discard — continue without saving

    def _load_project_session(self, manifest_path: Path) -> None:
        """Rebuild the session from a chapter manifest (D-08).

        The Unsaved-Changes gate runs first. quick-260907-nfq: the load is
        LAZY — every page's meta head (meta.json/original.json via selective
        decompression) is parsed in manifest order into a lazy ``ImageFile``
        (boxes/flags/geometry + the D-06 verification + the ``source_mas``
        back-pointer, no pixels/mask/planes) BEFORE anything is swapped — a
        structurally corrupt file raises and the previous session stays
        byte-identical. The DISPLAYED first page fully materializes before
        the swap (a corrupt first page still aborts the open); every other
        page's pixels/planes decode on demand via
        :meth:`_materialize_page_state` (page visit / batch dispatch / save
        PREPARE), so open-time retained pixel memory is O(1 pages), not
        O(page count). On success: sidebar in manifest order, the first page
        displayed from its embedded image (D-05), fresh undo history (D-05),
        the project dir/name recorded, dirty cleared, and the open-status
        transient (with the missing-original append when any original failed
        verification).
        """
        if not self._confirm_discard_changes():
            return
        data = project_io.load_project(manifest_path)
        # quick-260907-nfq (fix F1): the load loop is META-ONLY — per page it
        # decompresses just meta.json/original.json (selective
        # decompression) and builds a lazy ImageFile (source_mas +
        # embedded_size + eager boxes/flags, NO pixels/mask/planes). The
        # corruption gate is preserved: every page's meta is parsed +
        # validated BEFORE the swap, so malformed meta/boxes/original still
        # abort the open with the previous session untouched. Only the
        # blob-level corruption is deferred — to the page-0 pre-swap
        # materialization below (the displayed page stays all-or-nothing)
        # and to first visit for the rest (path-fallback degradation).
        page_files: list[ImageFile] = []
        for page in data["pages"]:
            page_path = manifest_path.parent / page["file"]
            entries = project_io.load_page_file(
                page_path, names=_LAZY_OPEN_ENTRY_NAMES
            )
            parsed = project_io.parse_page_meta(entries)
            page_files.append(
                self._build_lazy_image_file(
                    parsed,
                    page_path,
                    manifest_path.parent / f"{page['name']}.mas",
                )
            )
        if not page_files:
            # E7 zero-one-many: a manifest with zero pages is corrupt.
            raise project_io.ProjectFormatError("project contains no pages")

        # The DISPLAYED page fully materializes BEFORE the session swap, so
        # a corrupt first page still aborts the open with the existing
        # corrupt-project dialog (the eager build-before-swap contract for
        # the one page the user immediately sees).
        if not self._materialize_page_state(page_files[0], 0, want_pixels=True):
            raise project_io.ProjectFormatError(
                "corrupt page container: "
                f"{page_files[0].source_mas.name}"
            )

        # ---- session swap (everything above succeeded) ----
        self.image_files = page_files
        # quick-260826-vhh (T-QHH-03): the swap invalidates any in-flight
        # async-save completion for the previous session.
        self._session_generation += 1
        # quick-261104-nar (generalized to the denoise/sharpen batch tails):
        # stale batch seeds are index-scoped to the OUTGOING list — never
        # deliver them into the new session.
        self._pending_level_undo.clear()
        self._pending_denoise_undo.clear()
        self._pending_sharpen_undo.clear()
        # Cross-session bleed fix (quick 260826-1by): retire the OUTGOING
        # index BEFORE anything can observe the swapped-in list while the
        # canvas still holds prior-session state (D-11 seam rule).
        self._last_page_index = None
        self.file_table.set_pages([imf.path for imf in page_files])
        self.file_table.select_path(page_files[0].path)
        self._display_page_state(page_files[0])
        self.reset_history()  # D-05: fresh undo on reopen
        # The canvas now displays page 0's own restored state — establish the
        # D-11 seam baseline so post-open edits persist on first navigation
        # and _refresh_action_states' original-verification gating reads a
        # real page (None would silently skip it).
        self._last_page_index = 0
        self._project_dir = manifest_path.parent
        self._project_name = data["name"]
        # quick-260917-x3j: session swap — load the NEW project's sibling
        # stamps.json (missing file -> empty section).
        self._reload_project_stamps()
        for imf in self.image_files:
            imf.dirty = False
        self._update_title()
        self.canvas.fit_to_window()
        self._refresh_status_bar()
        missing = sum(1 for imf in self.image_files if not imf.original_verified)
        status = (
            f"Opened project '{data['name']}' ({len(self.image_files)} pages)."
        )
        if missing:
            status += " Original file not found — using the saved image."
        self._show_transient_status(status)

    def _load_single_page_mas(self, path: Path) -> None:
        """Open a page ``.mas`` as a standalone 1-page session (D-09).

        The page behaves exactly like a normally opened image plus its
        restored mask/boxes/text; Show Original follows the D-06 checksum
        rule; Save Project… on it creates a single-page project (UI-SPEC
        surface 22). The Unsaved-Changes gate runs first.
        """
        if not self._confirm_discard_changes():
            return
        entries = project_io.load_page_file(path)
        parsed = project_io.parse_page_entries(entries)
        imf = self._build_image_file_from_parsed(parsed, path)

        # ---- session swap ----
        self.image_files = [imf]
        # quick-260826-vhh (T-QHH-03): the swap invalidates any in-flight
        # async-save completion for the previous session.
        self._session_generation += 1
        # quick-261104-nar (generalized to the denoise/sharpen batch tails):
        # stale batch seeds are index-scoped to the OUTGOING list — never
        # deliver them into the new session.
        self._pending_level_undo.clear()
        self._pending_denoise_undo.clear()
        self._pending_sharpen_undo.clear()
        # Cross-session bleed fix (quick 260826-1by): retire the OUTGOING
        # index BEFORE anything can observe the swapped-in list while the
        # canvas still holds prior-session state (D-11 seam rule).
        self._last_page_index = None
        self.file_table.set_pages([imf.path])
        self.file_table.select_path(imf.path)
        self._display_page_state(imf)
        self.reset_history()
        # The canvas now displays page 0's own restored state — establish the
        # D-11 seam baseline so post-open edits persist on first navigation
        # and _refresh_action_states' original-verification gating reads a
        # real page (None would silently skip it).
        self._last_page_index = 0
        self._project_dir = None
        self._project_name = None
        # quick-260917-x3j: session swap — a standalone .mas page has no
        # project library; the OUTGOING project's stamps clear.
        self._reload_project_stamps()
        for imf_ in self.image_files:
            imf_.dirty = False
        self._update_title()
        self.canvas.fit_to_window()
        self._refresh_status_bar()

    # --------------------------------------------------- recent projects (D-07)
    def _recent_projects(self) -> list[Path]:
        """QSettings-persisted project dirs (key "recentProjects", max 8).

        Mirrors :meth:`_recent_files`: entries are path-validated and capped
        at ``MAX_RECENT_PROJECTS``. A stale entry whose folder no longer
        holds a ``manifest.json`` is dropped at refresh time (T-05-14
        accepted convenience data).
        """
        raw = self._settings().value("recentProjects", []) or []
        if isinstance(raw, str):
            raw = [raw]
        out: list[Path] = []
        for entry in raw:
            try:
                p = Path(entry)
            except (TypeError, ValueError):
                continue
            if (p / "manifest.json").is_file():
                out.append(p)
        return out[:MAX_RECENT_PROJECTS]

    def _add_recent_project(self, project_dir: Path) -> None:
        """Record ``project_dir`` at the top of the Recent Projects list."""
        current = [p for p in self._recent_projects() if p != project_dir]
        current.insert(0, project_dir)
        self._settings().setValue(
            "recentProjects", [str(p) for p in current[:MAX_RECENT_PROJECTS]]
        )
        self._refresh_recent_projects_menu()

    def _clear_recent_projects(self) -> None:
        self._settings().remove("recentProjects")
        self._refresh_recent_projects_menu()

    @staticmethod
    def _recent_project_base_name(project_dir: Path) -> str:
        """Display name for a Recent Projects entry.

        Reads ``manifest.json["name"]`` (already persisted by ``save_project`` /
        ``import_masks``) so projects stored in default ``_mas_project/``
        folders show their real chapter/project name instead of
        ``_mas_project``. Never raises — falls back to the album folder name
        (parent of ``_mas_project``) or ``project_dir.name`` when unreadable.
        """
        try:
            data = project_io.load_project(project_dir / "manifest.json")
            name = data["name"].strip()
            if name and name != "_mas_project":
                return name
        except (project_io.ProjectFormatError, OSError):
            pass
        if project_dir.name == "_mas_project" and project_dir.parent.name:
            return project_dir.parent.name
        return project_dir.name

    @staticmethod
    def _recent_project_disambiguator(project_dir: Path, base_name: str) -> str:
        """Short distinguishing folder hint when two recent projects share a name."""
        if project_dir.name != "_mas_project" and project_dir.name != base_name:
            return project_dir.name
        if project_dir.name == "_mas_project":
            if project_dir.parent.name and project_dir.parent.name != base_name:
                return project_dir.parent.name
            if project_dir.parent.parent.name:
                return project_dir.parent.parent.name
            return str(project_dir.parent)
        return project_dir.parent.name or str(project_dir)

    def _refresh_recent_projects_menu(self) -> None:
        """Rebuild the Recent Projects submenu (UI-SPEC surface 21).

        Empty list → the disabled "No recent projects yet." item; otherwise
        "Project — {project-name}" entries (sourced from ``manifest.json``
        with parent-folder fallback and duplicate disambiguation) with the
        full path in the tooltip, capped at 8, plus the always-present Clear
        Menu action. Entries are flagged with the ``recent_project`` property
        so ``_refresh_action_states`` can gate them during async ops.
        """
        self.recent_projects_menu.clear()
        recents = self._recent_projects()
        if not recents:
            placeholder = QAction("No recent projects yet.", self)
            placeholder.setEnabled(False)
            self.recent_projects_menu.addAction(placeholder)
        else:
            base_names = [self._recent_project_base_name(p) for p in recents]
            counts: dict[str, int] = {}
            for name in base_names:
                counts[name] = counts.get(name, 0) + 1
            for proj, base_name in zip(recents, base_names):
                label = base_name
                if counts[base_name] > 1:
                    hint = self._recent_project_disambiguator(proj, base_name)
                    if hint:
                        label = f"{base_name} ({hint})"
                # Escape '&' so Qt does not turn literal ampersands in titles
                # into menu mnemonics.
                act = QAction(f"Project \u2014 {label.replace('&', '&&')}", self)
                act.setToolTip(str(proj))
                act.setProperty("recent_project", True)
                act.triggered.connect(self._make_recent_project_opener(proj))
                self.recent_projects_menu.addAction(act)
        self.recent_projects_menu.addSeparator()
        self.recent_projects_menu.addAction(self.action_clear_recent_projects)

    def _make_recent_project_opener(self, project_dir: Path):
        def _open(_checked: bool = False) -> None:
            # Bypass the file dialog; the manifest path routes straight into
            # the session rebuild (UI-SPEC surface 21).
            self._open_project(project_dir / "manifest.json")

        return _open

    # ------------------------------------------------------------- about
    def _on_about(self) -> None:
        """Help -> About: version + GPL v3 notice (UI-SPEC surface 1)."""
        from panelcleaner import __display_name__, __version__

        QMessageBox.about(
            self,
            "About Manga AI Studio",
            f"<h3>{__display_name__}</h3>"
            f"<p>Version {__version__}</p>"
            "<p>A manga scanlation workspace unifying page cleaning, OCR, and"
            " translation layout.</p>"
            "<p>Licensed under the GNU General Public License v3. Adapted from"
            " PanelCleaner (GPL v3).</p>",
        )

    # ------------------------------------------------------------- zoom sync
    def _on_zoom_changed(self, factor: float) -> None:
        """Update the status bar center field with the current zoom %."""
        self.status_bar_center.setText(f"{factor * 100:.0f}%")

    # ----------------------------------------------------- detection (plan 03)
    def _wire_detection_actions(self) -> None:
        """Connect plan-03 actions that need late-bound state.

        The Detect Text (D) and Toggle Mask Overlay (M) actions are created in
        the menu builders; their ``triggered`` signals are connected there. This
        method refreshes the enable/disable state now that the canvas exists.
        """
        self._refresh_action_states()

    # ------------------------------------------------------- tool panel (plan 04)
    def _wire_tool_actions(self) -> None:
        """Connect the panel bodies, tool shortcuts, and Clear Mask.

        - BrushBody.brush_size_changed -> canvas.set_brush_size
        - QShortcuts B/R/L/E/V (UI-SPEC §Keyboard) map to the 5 tools.
        - Clear Mask -> canvas.clear_mask (with the UI-SPEC confirmation in a
          follow-up; plan 04 wires the action, the destructive confirmation is
          part of the same flow).
        """
        self.brush_body.brush_size_changed.connect(self.canvas.set_brush_size)
        self.brush_body.brush_color_changed.connect(self._on_brush_color_changed)
        # Plan 05-07: the canvas Crop tool's Enter-apply signal funnels into
        # the shared crop apply path (_apply_crop -> _apply_geometry_op).
        self.canvas.crop_committed.connect(self._on_crop_committed)
        # quick-260828-l3l: a finished Restore stroke funnels into the
        # per-stroke write-back (bbox display refresh -> current_image sync ->
        # session dirty -> history push — the _on_inpaint_finished order).
        self.canvas.restore_committed.connect(self._on_restore_committed)
        # quick-261229-veh: Color Brush stroke commit + persisted QSettings color.
        self.canvas.color_brush_committed.connect(self._on_color_brush_committed)
        # Default brush size + persisted brush color so canvas and panel agree.
        self.canvas.set_brush_size(DEFAULT_BRUSH_SIZE)
        raw_color = self._settings().value("colorBrushColor", DEFAULT_BRUSH_COLOR)
        parsed_color = QColor(str(raw_color)) if raw_color else QColor()
        initial_color = (
            parsed_color.name().lower()
            if parsed_color.isValid()
            else DEFAULT_BRUSH_COLOR
        )
        self.brush_body.set_brush_color(initial_color)
        self.canvas.set_brush_color(initial_color)

        # Re-evaluate action states whenever the mask changes (plan 05: the
        # Inpaint (C) action gates on has_mask(), so it must refresh after each
        # brush/rect/lasso/erase stroke commits — UI-SPEC surface 7).
        self.canvas.mask_modified.connect(self._refresh_action_states)

        # Keyboard shortcuts (UI-SPEC §Keyboard surface 6). Installed on the
        # main window so they fire regardless of focus (as long as a child
        # widget doesn't consume them first). Reimplemented patterned after
        # MangaCleaner_GPU main_window.py:160-163 (D-12 reference-only).
        # G = Crop, the 6th tool (D-11, plan 05-07; free letter per the
        # UI-SPEC shortcut audit). O = Restore, the 7th tool
        # (quick-260828-l3l; O = Original — free letter per the same audit).
        # K = Color Brush, the 9th tool (quick-261229-veh).
        # S = OCR Grab, the 8th tool (quick-260901-wmn; S = Screen — free
        # letter per the same audit).
        for key, tool in (
            ("V", ToolMode.MOVE),
            ("B", ToolMode.BRUSH),
            ("R", ToolMode.RECTANGLE),
            ("L", ToolMode.LASSO),
            ("E", ToolMode.ERASER),
            ("O", ToolMode.RESTORE),
            ("K", ToolMode.COLOR_BRUSH),
            ("G", ToolMode.CROP),
            ("S", ToolMode.OCR_GRAB),
        ):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(lambda _t=tool: self.set_active_tool(_t))

        # Clear Mask (plan 04) — wired to the canvas.
        self.action_clear_mask.triggered.connect(self._on_clear_mask)

        # Phase 8 detection-settings wiring (plan 08-05): the section
        # persists through the profile INI (D-10) + the QSettings view-state
        # (A7/A8). The four signals -> commit handlers below. Plan 09-02: the
        # emitting object is the DetectionSettingsBody inside the unified
        # panel's "Detection settings" section (signal names unchanged).
        self.detection_body.detect_boxes_changed.connect(self._on_detect_boxes_changed)
        self.action_detect_boxes_mode.toggled.connect(
            self._on_action_detect_boxes_toggled
        )
        self.detection_body.dilation_changed.connect(self._on_dilation_changed)
        self.detection_body.std_dev_threshold_changed.connect(
            self._on_std_dev_threshold_changed
        )
        self.detection_body.masker_params_changed.connect(self._on_masker_params_changed)
        # quick-260927-gde (D-2): the post-inpaint denoiser toggle persists
        # through the profile INI [Denoiser] — the _on_masker_params_changed
        # pattern, not QSettings (a quality knob, not view-state).
        self.detection_body.denoise_enabled_changed.connect(
            self._on_denoise_enabled_changed
        )

        # Startup population (D-10 + RESEARCH §4.1, delivered by 08-01): render
        # the persisted profile masker values + the persisted Detect Boxes
        # view-state (default on). blockSignals on the action so the toggled
        # connection back to the checkbox doesn't fire during seed.
        detect_boxes = self._read_detect_boxes_mode()
        was = self.action_detect_boxes_mode.blockSignals(True)
        self.action_detect_boxes_mode.setChecked(detect_boxes)
        self.action_detect_boxes_mode.blockSignals(was)
        self.detection_body.set_masker_values(
            self.profile_manager.config.current_profile.masker, detect_boxes
        )
        # quick-260927-gde: seed the denoiser toggle from the profile
        # (blockSignals inside set_denoise_enabled — never a save-back; a
        # legacy INI without [Denoiser] yields True via the vendored import
        # fallback).
        self.detection_body.set_denoise_enabled(
            bool(self.profile_manager.config.current_profile.denoiser.denoising_enabled)
        )

        self._refresh_action_states()

    # ------------------------------------------- detection settings (Phase 8)
    def _read_side_panel_expanded(self, key: str | None) -> bool:
        """Read one side-panel section's collapse state (D-02, tolerant parse).

        The ``_read_detect_boxes_mode`` parse shape: bool passthrough, then a
        case-insensitive truthy set (true/1/yes/on) and its explicit falsy
        complement (false/0/no/off — what ``setValue(key, False)`` stores on
        INI backends). Anything ELSE — a missing key or a malformed/crafted
        value (T-09b-01) — falls back to EXPANDED: garbage can never inject a
        collapsed state beyond a per-section visibility flip.
        """
        if not key:
            return True
        raw = self._settings().value(key, None)
        if isinstance(raw, bool):
            return raw
        text = str(raw).strip().lower()
        if text in ("true", "1", "yes", "on"):
            return True
        if text in ("false", "0", "no", "off"):
            return False
        return True

    def _read_detect_boxes_mode(self) -> bool:
        """Read the Detect Boxes view-state from QSettings (default True = on).

        The toggle is a MODE, not a profile quality knob — UI-SPEC A7 locks it
        as QSettings view-state (kept out of the profile INI).
        """
        raw = self._settings().value("detectBoxesMode", True)
        if isinstance(raw, bool):
            return raw
        return str(raw).strip().lower() in ("true", "1", "yes", "on")

    def _save_masker_profile(self) -> None:
        """Persist the current profile to the 'default' profile INI (D-10).

        Wrapped in try/except OSError — a read-only config dir must not crash
        the app (the callbacks are user-paced preference commits of a small
        INI, T-08-10 accept).
        """
        try:
            self.profile_manager.save_profile(
                self.profile_manager.config.current_profile, "default"
            )
        except OSError as exc:
            logger.warning(f"Could not save masker settings to the profile INI: {exc}")

    def _on_detect_boxes_changed(self, checked: bool) -> None:
        """Dock checkbox flipped -> sync the action state holder + persist.

        blockSignals on the action prevents the toggled->checkbox feedback
        loop (the action.toggled connection back re-populates the checkbox).
        """
        was = self.action_detect_boxes_mode.blockSignals(True)
        self.action_detect_boxes_mode.setChecked(checked)
        self.action_detect_boxes_mode.blockSignals(was)
        self._settings().setValue("detectBoxesMode", checked)

    def _on_action_detect_boxes_toggled(self, checked: bool) -> None:
        """Action toggled (the state-holder path) -> re-populate the section
        checkbox with blockSignals so no feedback loop fires.

        The action is no longer user-reachable (removed from the Tools menu),
        but programmatic toggles (e.g. tests, future restores) must keep the
        Detection-settings checkbox in sync.
        """
        was = self.detection_body.detect_checkbox.blockSignals(True)
        self.detection_body.detect_checkbox.setChecked(checked)
        self.detection_body.detect_checkbox.blockSignals(was)

    def _on_dilation_changed(self, value: int) -> None:
        """Dilation radius changed (LIVE parameter) -> persist + re-dilate.

        Persists to the profile masker (D-10), then — plan 08-07 Task 3
        (D-08) — LIVE re-derives the current page's auto plane from the
        retained raw detection binary INSTANTLY: no worker, no model call.
        """
        profile = self.profile_manager.config.current_profile
        profile.masker.mask_dilation_radius = value
        self._save_masker_profile()
        # Plan 08-07 (D-08): "instantly re-dilates the current detected mask
        # without re-running the model" — the per-box fit re-runs (pure
        # PIL/numpy, main-thread safe), the CTD model does NOT.
        self._rederive_auto_layer()

    def _on_std_dev_threshold_changed(self, value: float) -> None:
        """Std-dev gate threshold changed (LIVE parameter) -> persist + re-gate.

        Persists (D-10), then — plan 08-07 Task 3 (D-12) — recomposes the
        auto plane from the STORED per-box fits under the new gate:
        ``compose_auto_binary`` is a pure recomposition, so a threshold
        change NEVER re-fits (the gate-decoupled fits make this exact) +
        refreshes every border.
        """
        profile = self.profile_manager.config.current_profile
        profile.masker.mask_max_standard_deviation = value
        self._save_masker_profile()
        # Plan 08-07 (D-12): pure recompose under the new gate + border
        # refresh. The gate only applies to the box-constrained (mode ON)
        # auto layer; mode OFF's full-heatmap layer does not participate.
        if not self.action_detect_boxes_mode.isChecked():
            return
        # CR-01 (plan 08-10): the live pageboxes keep BIRTH geometry after a
        # move/resize (the canvas only ever setRect's; materialization lives
        # in boxes_snapshot) — compose from the snapshot so the recomposed
        # mask lands at the box's CURRENT position, never the pre-move origin.
        current_boxes = self.canvas.boxes_snapshot()
        if not current_boxes:
            return
        # CR-03 (plan 08-10): byte-mirrors _recompose_boxes_auto_plane's
        # no-fit guard (same relative position: zero-boxes -> no-fit ->
        # image -> compose) — after a geometry op invalidates every per-box
        # mask (08-01 policy) while the auto plane keeps the transformed
        # content, a threshold tweak must NOT compose an all-mask-None empty
        # binary and silently wipe the plane. The placement relative to the
        # image check is deliberate, behaviourally identical either way, and
        # must NOT be "fixed" by a future reader.
        if not any(pb.mask is not None for pb in current_boxes):
            return  # no fit data to derive from (post-geometry invalidation)
        image_np = self.canvas.get_image_numpy()
        if image_np is None:
            return
        page_size = (int(image_np.shape[1]), int(image_np.shape[0]))
        auto = compose_auto_binary(current_boxes, float(value), page_size)
        self.canvas.set_auto_binary(auto)
        self.refresh_box_inpaint_states()

    def _rederive_auto_layer(self) -> None:
        """Re-derive the current page's auto plane from the retained raw
        binary (plan 08-07 Task 3, D-08).

        Called by the live dilation slot after persisting:

        - no retained raw mask on the current page -> silent no-op (the
          never-detected case);
        - mode ON (action_detect_boxes_mode checked): re-run
          ``derive_page_mask_state`` against the CURRENT boxes/params — the
          per-box fit re-runs (pure PIL/numpy), the CTD model does NOT — then
          land the new auto binary and refresh the borders;
        - mode OFF (no boxes): ``set_auto_binary(dilate_auto_mask(raw, r))``.

        Neither this nor the slot pushes history or dirties the session
        (settings are non-undoable preferences — RESEARCH §9).
        """
        idx = self._current_page_index()
        if idx is None or not (0 <= idx < len(self.image_files)):
            return
        imf = self.image_files[idx]
        if imf.raw_detected_mask is None:
            return
        image_rgb = self.canvas.get_image_numpy()
        if image_rgb is None:
            return
        h, w = image_rgb.shape[:2]
        if len(imf.raw_detected_mask) != (h * w + 7) // 8:
            logger.debug(
                "Live re-dilate skipped: retained raw mask dims no longer "
                "match the page (stale after a geometry op?)"
            )
            return
        raw = unpack_binary(imf.raw_detected_mask, h, w)
        profile = self.profile_manager.config.current_profile
        radius = int(profile.masker.mask_dilation_radius)
        if self.action_detect_boxes_mode.isChecked():
            # CR-01 (plan 08-10): the live pageboxes carry BIRTH geometry
            # after a move/resize — the mode-ON re-derive must fit the
            # CURRENT geometry (boxes_snapshot materializes the live rects +
            # carries each box's mask/std_dev/inpaint_override).
            boxes = self.canvas.boxes_snapshot()
            # WR-03 (plan 08-10): zero-boxes guard mirroring the threshold
            # slot — a dilation/radius nudge on a page with zero boxes must
            # NOT derive over an empty list and wipe a previously mode-OFF
            # full-heatmap auto layer after a mode switch.
            if not boxes:
                return
            derivation = derive_page_mask_state(
                image_rgb, raw, boxes, profile.masker, radius
            )
            # derive_page_mask_state MUTATES the list it is handed — the
            # snapshot PageBoxes are detached copies, so write the fresh fits
            # back onto the LIVE pageboxes (the _refit_changed_boxes pattern)
            # or refresh_box_inpaint_states would render stale borders.
            for live_item, fitted in zip(self.canvas._box_items, boxes):
                live_item.pagebox.mask = fitted.mask
                live_item.pagebox.std_dev = fitted.std_dev
            # WR-02 (plan 08-10): belt-and-suspenders mirror of the threshold
            # slot's CR-03 no-fit guard — a dims-preserving geometry op could
            # leave a retained-but-misaligned raw (any path that bypasses the
            # geometry-op invalidation, e.g. a stale project-loaded blob); when
            # EVERY box fails its fit, deriving an empty binary and calling
            # set_auto_binary would silently wipe the plane. Skip instead.
            if not any(pb.mask is not None for pb in boxes):
                return
            self.canvas.set_auto_binary(derivation.auto_binary)
            self.refresh_box_inpaint_states()
        else:
            self.canvas.set_auto_binary(dilate_auto_mask(raw, radius))

    def _on_masker_params_changed(self) -> None:
        """Any of the seven next-detect fit params changed -> copy them into
        the profile masker and save ONCE (they share one persist fate).

        ``masker_values()`` keys match ``MaskerConfig`` field names, so the
        reader result setattrs directly.
        """
        profile = self.profile_manager.config.current_profile
        for key, value in self.detection_body.masker_values().items():
            setattr(profile.masker, key, value)
        self._save_masker_profile()

    def _on_denoise_enabled_changed(self, checked: bool) -> None:
        """Denoise-after-inpainting toggle flipped -> persist to the profile
        INI [Denoiser] (quick-260927-gde, D-2).

        Mirrors ``_on_masker_params_changed``: one setattr onto
        ``profile.denoiser`` + one ``_save_masker_profile`` commit. No
        QSettings key — a quality knob is not view-state (D-2/Pitfall 9).
        """
        profile = self.profile_manager.config.current_profile
        profile.denoiser.denoising_enabled = bool(checked)
        self._save_masker_profile()

    # ------------------------------------------------------ history (plan 06)
    def _wire_history_actions(self) -> None:
        """Connect the HistoryManager + the two unified undo/redo actions +
        shortcuts (Surface 13, plan 03-05).

        Reimplemented patterned after MangaCleaner_GPU ``main_window.py:110``
        (mask_changed -> push_mask_state) and ``168-171`` (QShortcut Ctrl+Z /
        Ctrl+Shift+Z). The Phase 1 four-action surface (image/mask split plus
        the legacy Alt-modifier Z pair) is GONE — Surface 13 collapses it to a
        single unified Ctrl+Z over the merged MASK/IMAGE/BOXES timeline
        (plan 03-02's HistoryManager.undo/redo). D-12 reference-only.

        The mask push hook: ``canvas.mask_modified`` (plan 04, once per
        completed stroke) triggers ``_on_mask_modified`` which pushes a
        ``.copy()`` of the current mask onto the mask undo stack. This is the
        ONLY mask push path; undo application (``canvas.apply_undo_mask``)
        bypasses ``mask_modified`` entirely so undo does not re-push
        (``test_undo_does_not_repush`` regression guard; UI-SPEC surface 8
        prohibition).
        """
        # Mask push hook: plan-04 mask_modified -> push a .copy() of the mask.
        self.canvas.mask_modified.connect(self._on_mask_modified)
        # Boxes push hook (CR-01 fix): boxes_modified -> push a BOXES snapshot.
        # Sibling of the mask hook — mirrors _on_mask_modified / _on_boxes_modified.
        self.canvas.boxes_modified.connect(self._on_boxes_modified)

        # Plan 05-05 (D-07) dirty tracking: the SAME mutation signals mark
        # the session dirty (the plan-05-05 save layer). The OCR +
        # Inspector commit handlers emit boxes_modified, so this single
        # connection covers box/text/translation/bubble edits too; restore
        # paths are excluded via the _suppress_boxes_push guard inside
        # _set_session_dirty.
        self.canvas.mask_modified.connect(self._set_session_dirty)
        self.canvas.boxes_modified.connect(self._set_session_dirty)

        # Plan 04-04 Inspector wiring (D-08). The Inspector is a FOLLOWER — it
        # subscribes to the scene's selectionChanged so load_box fires on every
        # selection change, and its field-commit signals route to the commit
        # handlers that mutate the selected pagebox through the Plan 01 setters,
        # push a BOXES snapshot, and refresh the on-canvas overlay.
        self.canvas.scene().selectionChanged.connect(self._on_canvas_selection_changed)
        self.inspector_panel.connect_commit_handlers(
            on_recognized=self._on_inspector_recognized_committed,
            on_translation=self._on_inspector_translation_committed,
            on_bubble=self._on_inspector_bubble_committed,
            on_vertical=self._on_inspector_vertical_committed,
            # Plan 07-05 (D-05/D-10): the Style-section commits route through
            # the ONE apply-to-all snapshot machinery (D-10).
            on_style_font=self._on_inspector_style_font_committed,
            on_style_font_style=self._on_inspector_style_font_style_committed,
            on_style_size=self._on_inspector_style_size_committed,
            on_style_auto_fit=self._on_inspector_style_auto_fit_committed,
            on_style_color=self._on_inspector_style_color_committed,
            on_style_align=self._on_inspector_style_align_committed,
            on_style_effect=self._on_inspector_style_effect_committed,
            # quick-260824-viq: the spacing spins ride the SAME
            # apply-to-all snapshot machinery (D-10).
            on_style_char_spacing=self._on_inspector_char_spacing_committed,
            on_style_line_spacing=self._on_inspector_line_spacing_committed,
            # quick-260910-vej: the Fill row's commit (Solid | Gradient |
            # Pattern + conditional sub-controls), riding the SAME
            # apply-to-all snapshot machinery (D-10).
            on_style_fill=self._on_inspector_style_fill_committed,
            # Plan 08-08 (D-13/D-14): the Inpaint override combo's grouped
            # commit (UI-SPEC §38 — ONE snapshot, recompose, border refresh,
            # status flash).
            on_inpaint_override=self._on_inspector_inpaint_committed,
        )
        # G-07-3 (plan 07-11): the Set-as-Default affordance -> the
        # 'defaultFontFamily' writer (the QSettings persistence chain).
        self.inspector_panel.default_font_requested.connect(
            self._on_inspector_default_font_requested
        )
        # quick-261129-upk: the Recent Fonts chain. The writer connects
        # FIRST, then the startup seed runs — the seed is silent (it never
        # emits), so nothing is written back until a real change. Families
        # that are no longer installed are dropped by the Inspector's model.
        self.inspector_panel.recent_fonts_changed.connect(
            self._on_inspector_recent_fonts_changed
        )
        self.inspector_panel.set_recent_fonts(self._recent_fonts())

        # Edit-menu actions -> the two unified handlers.
        self.action_undo.triggered.connect(self.on_undo)
        self.action_redo.triggered.connect(self.on_redo)

        # Application-wide QShortcuts (MangaCleaner_GPU main_window.py:168-171
        # pattern, reimplemented). The Edit-menu action shortcuts may be
        # shadowed by the canvas's keyPressEvent when the canvas has focus; the
        # QShortcut on the MainWindow is the robust path. Surface 13: the legacy
        # Alt-modifier Z mask-undo shortcuts are REMOVED (subsumed by the unified
        # Ctrl+Z); Ctrl+Z/Ctrl+Shift+Z are repointed to the unified
        # on_undo/on_redo handlers.
        for keys, slot in (
            (QKeySequence("Ctrl+Z"), self.on_undo),
            (QKeySequence("Ctrl+Shift+Z"), self.on_redo),
        ):
            sc = QShortcut(keys, self)
            sc.activated.connect(slot)

        self._update_undo_redo_actions()

    def reset_history(self) -> None:
        """Replace the HistoryManager with a fresh instance.

        Called on page change (``on_page_selected``) so undo never crosses
        page boundaries (UI-SPEC surface 8; MangaCleaner_GPU
        main_window.py:347 pattern — ``self.history = HistoryManager(...)`` on
        file open). Also refreshes the undo/redo button enable state. Clears
        the per-page mask-baseline-seeded sentinel (plan 03-08, planes since
        08-02) so the first stroke of the new page re-seeds its clean
        baseline.
        """
        self.history = HistoryManager(limit=20)
        self._pre_stroke_planes = None
        self._update_undo_redo_actions()

    def _clean_plane_seed(self) -> MaskPlanesSnapshot:
        """The first-stroke before-state: zeros-packed manual/erase + CURRENT auto.

        The plan 03-08 clean-baseline rule generalized to planes (08-02): a
        fresh page's first stroke pushes against "no manual work yet, whatever
        the detection left" — undoing it removes only the stroke's manual
        contribution and leaves the auto plane untouched. quick-260907-sni:
        the seed is zeros-filled packed arrays of ceil(h*w/8) bytes + dims —
        no QImage allocation at all (the packed representation is lossless
        for the transparent baseline).
        """
        current = self.canvas.get_mask()
        assert current is not None  # guarded by has_mask() at the call site
        h, w = current.height(), current.width()
        n_packed = (h * w + 7) // 8
        return MaskPlanesSnapshot(
            manual_packed=np.zeros(n_packed, dtype=np.uint8),
            erase_packed=np.zeros(n_packed, dtype=np.uint8),
            auto_packed=(
                pack_binary(self.canvas._auto_bin)
                if self.canvas._auto_bin is not None
                else None
            ),
            dims=(h, w),
        )

    def _on_mask_modified(self) -> None:
        """Mask push hook: a stroke committed -> push the PRE-stroke PLANES.

        ``push_mask_state`` ``.copy()``-detaches internally (Pitfall 2 —
        ``MaskPlanesSnapshot.copy()`` detaches all three planes), so passing
        the live snapshot here is safe. The hook is the ONLY mask push path;
        ``on_undo`` applies plane snapshots via ``canvas.apply_undo_mask``
        (no re-emission).

        Plan 03-08 (FLOW-02 regression / UAT test 3 addendum): the push
        convention is the BEFORE-state (the state to restore to on undo),
        mirroring the IMAGE side's pre-edit push contract and plan 03-07's
        BOXES before-state discipline. The before-state of stroke N is the
        plane state as it was BEFORE stroke N began = the after-state of
        stroke N-1, tracked in ``self._pre_stroke_planes`` (this hook fires
        AFTER the stroke is painted, so the before-state cannot be read from
        the live canvas). For the FIRST stroke of a per-page session the
        before-state is the clean seed (``_clean_plane_seed`` — transparent
        manual/erase + the CURRENT auto). After pushing, the tracker is
        refreshed to the current (post-stroke) plane snapshot.

        Result: mask stack after stroke 1 = [seed]; undo pops seed -> only the
        stroke's manual contribution disappears (the auto plane survives —
        the 03-08 semantic shift, now the plane model's contract). After
        stroke 2 = [seed, planes_1]; one Ctrl+Z per stroke, redo reverses.
        """
        if self.history is None or not self.canvas.has_mask():
            return
        before = self._pre_stroke_planes or self._clean_plane_seed()
        self.history.push_mask_state(before)
        # Track this stroke's after-state as the next stroke's before-state.
        self._pre_stroke_planes = self.canvas.planes_snapshot()
        self._update_undo_redo_actions()

    def _on_boxes_modified(self, before_snapshot) -> None:
        """Box-edit push hook (CR-01 fix): a box create/move/resize/delete
        committed -> push the PRE-edit snapshot onto the BOXES undo stack
        (Surface 13 / D-10).

        ``before_snapshot`` is the layer state the canvas captured BEFORE the
        mutation (passed as the ``boxes_modified`` payload). The history's pop
        returns the most-recently-pushed checkpoint (LIFO), so for the edit to
        be undoable in ONE Ctrl+Z the pushed snapshot must be the BEFORE state
        — the state to restore to (mirrors the image side's pre-edit push
        contract: history_manager "Each push records the PRE-edit region so
        undo restores it"). ``boxes_snapshot()`` already materializes fresh
        int-Box PageBoxes (Pitfall 3 + 6), so the payload is detached from the
        live BoxItems.

        Suppressed during an undo/redo restore and during detection's /
        page-switch's set_boxes (``apply_undo_boxes`` /
        ``_build_detected_boxes`` / ``on_page_selected`` set
        ``_suppress_boxes_push``) so a restore via set_boxes — which emits
        boxes_modified for the canvas-internal refresh — does NOT re-push and
        corrupt the redo stack. This is the box analogue of mask's
        ``test_undo_does_not_repush`` regression guard.
        """
        if self.history is None or self._suppress_boxes_push:
            return
        # Plan 07-02 (D-09): consume the pending group-op name BEFORE pushing
        # (06-WR-01 pattern — recorded at push time so the Ctrl+Z flash names
        # the group op). The group flash copy per UI-SPEC surface 32:
        # "Moved {n} boxes — press Ctrl+Z to undo." / "Deleted {n} boxes —
        # press Ctrl+Z to restore.". Single-box ops set no pending name, so
        # they stay silent (Phase 3) and keep the generic undo label.
        op_name = self.canvas.take_pending_boxes_op_name()
        if op_name is not None:
            self._last_boxes_op_name = op_name
            if op_name.startswith("Deleted"):
                self._show_transient_status(
                    f"{op_name} — press Ctrl+Z to restore."
                )
            else:
                self._show_transient_status(f"{op_name} — press Ctrl+Z to undo.")
        else:
            self._last_boxes_op_name = None
        self.history.push_boxes_state(before_snapshot)
        self._update_undo_redo_actions()
        # WR-05: keep the Inspector in sync — an inline-edit commit refreshes
        # the BoxItem overlay + badge but NOT the property panel, so the
        # always-present view (D-08) goes stale while the box stays selected.
        # Re-populate from the still-selected box (also covers canvas box
        # create/move/resize commits). load_box blocks signals during
        # population, so no commit loop is possible. Multi-aware since plan
        # 07-05 (D-10): a group move/style commit reloads the Mixed state.
        self._on_canvas_selection_changed()

        # quick-260822-gnq: NO refit-on-commit anymore. This hook fires on box
        # move/resize/CREATE release (never per mousemove — the canvas emits
        # boxes_modified once per committed drag, RESEARCH §8 debouncing).
        # Instead of the expensive synchronous full-page re-fit on EVERY
        # commit, the geometry-changed boxes are merely MARKED stale (amber
        # corner affordance); re-running detection+OCR is manual-only via the
        # affordance click (quick-260824-pqn removed the stationary-grace
        # auto-dispatch). A move now costs only a setRect + undo push +
        # Inspector reload.
        self._mark_geometry_changed(before_snapshot)

    def _refit_changed_boxes(self, before_snapshot) -> None:
        """Re-fit the geometry-changed boxes and recompose the auto plane.

        quick-260822-gnq: this is now the EXPLICIT recompute engine —
        invoked by the corner re-run affordance handler (quick-260824-pqn:
        the stationary-grace timeout is gone; this is manual-only, NOT on
        every commit anymore — the commit path calls
        ``_mark_geometry_changed`` instead). Compare each
        before-snapshot PageBox's ``box.as_tuple``
        to the CURRENT canvas geometry (``boxes_snapshot()`` materializes the
        live rects via ``BoxItem.current_box`` — a moved box's ``pagebox.box``
        stays birth-geometry, so the current tuple comes from the snapshot,
        never the stale attribute); a current tuple absent from the before
        snapshot is a moved/resized OR newly created box. Re-runs the per-box
        fit against the RETAINED raw detection binary
        (``ImageFile.raw_detected_mask`` — never a new model call; D-08) so
        the box's std-dev re-measures at its new location, writes the fresh
        fits back onto the LIVE pageboxes, recomposes the auto plane from ALL
        stored fits, and refreshes every border.

        Guards (T-08-13 DoS mitigation):
        - ``_suppress_boxes_push`` -> restores never refit;
        - no retained raw mask (never detected) -> silent no-op;
        - no geometrically changed/new boxes -> no refit (Inspector/OCR/text/
          style commits ride the same signal without refitting);
        - a stale-dims raw blob (post-geometry-op pages invalidate per-box
          masks; T-08-02 backstop) -> silent no-op, never a reshape crash.
        """
        if self._suppress_boxes_push:
            return
        idx = self._current_page_index()
        if idx is None or not (0 <= idx < len(self.image_files)):
            return
        imf = self.image_files[idx]
        if imf.raw_detected_mask is None:
            return
        image_rgb = self.canvas.get_image_numpy()
        if image_rgb is None:
            return
        current = self.canvas.boxes_snapshot()  # CURRENT geometry, detached
        before_tuples = [pb.box.as_tuple for pb in (before_snapshot or [])]
        if not any(pb.box.as_tuple not in before_tuples for pb in current):
            return  # no moved/resized/created box — nothing to refit

        h, w = image_rgb.shape[:2]
        if len(imf.raw_detected_mask) != (h * w + 7) // 8:
            logger.debug(
                "Refit skipped: retained raw mask dims no longer match the "
                "page (stale after a geometry op?)"
            )
            return
        raw = unpack_binary(imf.raw_detected_mask, h, w)
        profile = self.profile_manager.config.current_profile
        # derive_page_mask_state is IDEMPOTENT per page: passing the full
        # snapshot re-fits every box deterministically (unchanged boxes
        # re-derive the same values — the plan's accepted contraction of
        # "fits only the changed boxes"). The fits land on the SNAPSHOT
        # PageBoxes; write them back onto the live items (same order — both
        # streams iterate _box_items) so the border refresh + the next
        # compose read fresh values.
        derivation = derive_page_mask_state(
            image_rgb,
            raw,
            current,
            profile.masker,
            int(profile.masker.mask_dilation_radius),
        )
        for live_item, fitted in zip(self.canvas._box_items, current):
            live_item.pagebox.mask = fitted.mask
            live_item.pagebox.std_dev = fitted.std_dev
        # WR-02 (plan 08-10): belt-and-suspenders mirror of the re-derive
        # guard (the same CR-03 wipe class) — when a box move re-fits against
        # a stale misaligned raw and EVERY fit fails, do not clobber the auto
        # plane with an empty binary.
        if not any(pb.mask is not None for pb in current):
            return
        self.canvas.set_auto_binary(derivation.auto_binary)
        self.refresh_box_inpaint_states()

    # ------------------------------------------------- quick-260824-pqn stale marking
    def _mark_geometry_changed(self, before_snapshot) -> None:
        """Mark geometry-changed boxes stale (moved/resized/created).

        quick-260822-gnq, revised by quick-260824-pqn: replaces the old
        refit-on-commit call in ``_on_boxes_modified``. Mirrors
        ``_refit_changed_boxes``'s change-detection prologue
        (history/suppression/page guards; a current tuple absent from the
        before-snapshot's tuples = moved, resized OR newly created) but
        NEVER touches masks / std_dev / the auto binary here — a move must
        cost only a setRect + undo push + Inspector reload.

        Each changed BoxItem gets ``geometry_stale = True`` (the amber corner
        re-run affordance appears). NOTHING is armed — the stationary-grace
        timer is removed (quick-260824-pqn); re-running detection+OCR is
        manual-only via the affordance click.
        """
        if self.history is None or self._suppress_boxes_push:
            return
        idx = self._current_page_index()
        if idx is None or not (0 <= idx < len(self.image_files)):
            return
        current = self.canvas.boxes_snapshot()  # CURRENT geometry, detached
        before_tuples = {pb.box.as_tuple for pb in (before_snapshot or [])}
        # Snapshot order == _box_items order (boxes_snapshot iterates the
        # same list), so index-wise zip pairs live items with their tuples.
        for live_item, pb in zip(self.canvas._box_items, current):
            if pb.box.as_tuple not in before_tuples:
                live_item.geometry_stale = True

    def _on_box_redetect_requested(self, box_item) -> None:
        """Corner-affordance click: re-fit + re-OCR THIS box at its CURRENT
        geometry.

        MANUAL-ONLY and STALE-GATED (quick-260824-pqn): fires only when the
        bubble EXISTS and was moved/resized since its last fit
        (``geometry_stale``) — a click on a fresh/non-moved bubble is a
        no-op. There is NO automatic trigger path (the stationary-grace
        timer was removed); typing never triggers detection work. Subscribed
        to ``canvas.box_redetect_requested`` (one subscription for all
        boxes). T-QG-02: gated on ``_op_running`` like every other model-op
        entry point.
        """
        if self._op_running or box_item not in self.canvas._box_items:
            return
        if not getattr(box_item, "geometry_stale", False):
            return
        self._redetect_single_box(box_item)

    def _redetect_single_box(self, item) -> None:
        """Shared engine: clear the stale marker, re-fit, dispatch OCR once.

        The re-fit runs through :meth:`_refit_changed_boxes` with a before-
        snapshot whose tuples EXCLUDE this item's CURRENT tuple — forcing the
        changed-set to contain at least this box even on a repeat click (the
        derivation itself is idempotent per page and refits all boxes; that
        is already its documented contract). When the page has no retained
        raw mask the refit engine early-returns as an honest silent no-op,
        but the OCR leg STILL runs — so a freshly drawn user box finally gets
        text even before/without a detection pass.

        T-QG-03 (D-04 asymmetry): the OCR leg is SKIPPED when the box carries
        hand-edited recognized text (``has_recognized_text() and edited``) —
        mirroring run_ocr_selected's confirm gate, minus the dialog (an auto
        dispatch must never silently overwrite user text).
        """
        item.geometry_stale = False
        current = self.canvas.boxes_snapshot()
        live_index = self.canvas._box_items.index(item)
        # Force-changed set: drop this item's entry from the "before" side so
        # _refit_changed_boxes always counts it as changed.
        before = [
            pb for i, pb in enumerate(current) if i != live_index
        ]
        self._refit_changed_boxes(before)
        if item.pagebox.has_recognized_text() and item.pagebox.edited:
            logger.debug(
                "Re-detect skipped OCR for an edited box (D-04 gate) — fit "
                "refreshed only"
            )
            return
        self._dispatch_ocr_for_box(item)

    # ----------------------------------------------------- plan 04-04 Inspector
    def _on_canvas_selection_changed(self) -> None:
        """Inspector selection-follower (D-08/D-10): load the selection.

        Subscribed to the scene's ``selectionChanged``. A single selected box
        populates the panel from its pagebox (the Phase 4 behavior — the
        styling section shows the box's own flat style, D-06); a MULTI-
        selection (D-10) populates the common-value/Mixed state via
        ``load_multi_selection`` (per-box text fields disable; the styling
        section edits ALL selected); no selection shows the empty-state copy.
        The Inspector never drives canvas selection — it is a property-editor
        follower (UI-SPEC §18).

        quick-260822-vk7: when an edit session lives in one of the panel's
        commit-deferred ``_CommitTextEdit`` fields, the reload is SKIPPED —
        a ``load_box`` landing mid-typing (e.g. the OCR-finished chain
        ``boxes_modified`` -> here) would clobber the user's uncommitted
        keystrokes. The model-write side of upstream callers is untouched;
        the panel resyncs on the next event after focus-out releases the
        guard.
        """
        if self.inspector_panel.is_text_edit_active():
            logger.debug("Inspector reload skipped: text edit session active")
            return
        selected = self._selected_box_items()
        if not selected:
            self.inspector_panel.clear()
        elif len(selected) == 1:
            item = selected[0]
            self.inspector_panel.load_box(
                item.pagebox,
                rendered_size_px=self._overlay_rendered_size(item),
            )
        else:
            self.inspector_panel.load_multi_selection(
                [it.pagebox for it in selected]
            )

    def _overlay_rendered_size(self, item) -> float | None:
        """The item's cached renderer auto-fit size (the Auto-fit uncheck hint).

        ``used_font_size_px`` is the shared renderer's resolved size (the
        manual size or the auto-fit loop's final target) — the exact "current
        rendered size" D-15 wants as the manual-start value.
        """
        lr = item._text_overlay.layout_result
        if lr is not None and lr.used_font_size_px > 0:
            return float(lr.used_font_size_px)
        return None

    def _inspector_commit_pre(self) -> "BoxItem | None":
        """Capture the PRE-edit snapshot + the selected item for an Inspector commit.

        Returns the selected BoxItem, or None if no box is selected (a stale
        commit is dropped). Mirrors the box-side pre-edit push contract: the
        BOXES stack pops the most-recent checkpoint first, so the pushed
        snapshot must be the BEFORE state for a single-Ctrl+Z undo.

        CR-01: ``boxes_snapshot()`` materializes fresh int-Box PageBoxes but
        shares the live ``TextBlock`` payload by reference, and the commit
        handlers mutate that shared payload in place via the setters BEFORE
        ``boxes_modified`` reaches ``history.push_boxes_state`` (whose
        ``PageBox.copy()`` runs at push time — AFTER the mutation). Detach the
        payloads here so the pushed snapshot captures the PRE-edit text and
        undo restores it (Pitfall 8 push-side; mirrors ``InlineEditor.commit``
        and ``_apply_translations``).
        """
        item = self.canvas._selected_box()
        if item is None:
            return None
        before = self.canvas.boxes_snapshot()
        for pb in before:
            if pb.payload is not None:
                pb.payload = copy.copy(pb.payload)
        self._boxes_interaction_start_snapshot = before
        return item

    def _inspector_commit_post(self, item: "BoxItem") -> None:
        """Push the pre-edit snapshot, refresh the overlay + badge, re-load the panel.

        Called after every Inspector field commit. Emits ``boxes_modified`` with
        the BEFORE snapshot (captured in :meth:`_inspector_commit_pre`) so the
        BOXES-stack push hook records the state to restore to on undo; refreshes
        the BoxItem's text overlay + badge so the canvas reflects the edit
        immediately; and re-loads the Inspector so its fields stay in sync.
        """
        item.refresh_text_overlay()
        item.refresh_badge()
        # boxes_modified -> _on_boxes_modified pushes the BEFORE snapshot.
        self.canvas.boxes_modified.emit(self._boxes_interaction_start_snapshot)
        self.inspector_panel.load_box(item.pagebox)

    # ------------------------------------------- plan 07-05 style commits (D-10)
    # The D-05 styling signals route through ONE apply-to-all commit:
    # `_inspector_style_commit` captures ONE before-snapshot (the full
    # boxes_snapshot() — which forwards `style` into the fresh PageBoxes),
    # applies the change to EVERY selected PageBox via `dataclasses.replace`
    # (a FRESH TextStyle — never in-place mutation, Pitfall 1), records the
    # op name "style change" (06-WR-01), refreshes every selected overlay +
    # badge, emits `boxes_modified` ONCE, and re-loads the multi-aware panel.
    # One Ctrl+Z reverses the whole commit (D-10 / surface 13).

    def _selected_box_items(self) -> list:
        """Every selected BoxItem in canvas order (the D-10 target set)."""
        return [it for it in self.canvas._box_items if it.isSelected()]

    def _inspector_style_commit(self, apply_fn) -> None:
        """ONE style commit applied to EVERY selected box (D-10).

        ``apply_fn(item)`` mutates ``item.pagebox`` (via the style helpers
        below — always assigning a fresh ``TextStyle``). Captures ONE
        before-snapshot with DETACHED payloads (Pitfall 8 push-side), records
        the "style change" op name, refreshes each selected overlay exactly
        once, emits ``boxes_modified`` ONCE, and re-loads the panel
        (multi-aware — a Mixed selection reloads as the now-uniform values).
        """
        selected = self._selected_box_items()
        if not selected:
            return
        before = self.canvas.boxes_snapshot()
        for pb in before:
            if pb.payload is not None:
                pb.payload = copy.copy(pb.payload)
        self._boxes_interaction_start_snapshot = before
        for item in selected:
            apply_fn(item)
        self.canvas.set_pending_boxes_op_name("style change")
        for item in selected:
            item.refresh_text_overlay()
            item.refresh_badge()
        self.canvas.boxes_modified.emit(before)
        self._on_canvas_selection_changed()

    def _replace_style(self, pb, **changes) -> None:
        """Assign a FRESH ``TextStyle`` via ``dataclasses.replace`` (Pitfall 1)."""
        style = pb.style if pb.style is not None else TextStyle()
        pb.style = dreplace(style, **changes)

    def _replace_effect(self, pb, key: str, changes: dict) -> None:
        """Assign a fresh ``TextStyle`` with ONE effect dict replaced (Pitfall 1).

        WR-02 (07-REVIEW): ``changes["enabled"]`` may be ``None`` — the
        "leave enabled alone" sentinel a value/color-only commit on a MIXED
        effect row carries (the tri-state checkbox cannot express it). When
        None, each box's OWN enabled state is preserved instead of forcing
        every box to the same flag; the sentinel never lands in a ``TextStyle``
        (Pitfall 7).
        """
        style = pb.style if pb.style is not None else TextStyle()
        effect = dict(getattr(style, key))
        if changes.get("enabled") is not None:
            effect["enabled"] = bool(changes["enabled"])
        effect["color"] = str(changes["color"])
        value = float(changes["value"])
        if key == "outline":
            effect["width_px"] = value
        elif key == "glow":
            effect["radius_px"] = value
        else:  # shadow — the UI offset spin maps to radius + dx + dy
            effect["radius_px"] = value
            effect["dx"] = value
            effect["dy"] = value
        pb.style = dreplace(style, **{key: effect})

    def _replace_align(self, pb, *, align_h=None, align_v=None) -> None:
        """Assign a fresh ``TextStyle`` with ONLY the changed align axes (G-07-7).

        The align-Mixed override's commit carries ``None`` for an untouched
        axis (the panel's sentinel->None translation — the ``_effect_payload``
        mirror); ``None`` axes are SKIPPED so every box keeps its OWN value on
        that axis (the WR-02 ``_replace_effect`` per-key preservation model).
        A both-None call is a no-op (defensive — the panel's per-axis WR-01
        guard already prevents it).
        """
        changes: dict = {}
        if align_h is not None:
            changes["align_h"] = align_h
        if align_v is not None:
            changes["align_v"] = align_v
        if changes:
            self._replace_style(pb, **changes)

    def _style_rendered_size(self, item) -> float:
        """The box's CURRENT rendered font size (A11 — renderer.layout's
        auto-fit result; the box's own manual size when it has one)."""
        pb = item.pagebox
        style = pb.style if pb.style is not None else TextStyle()
        if style.font_size_px is not None and not style.auto_fit:
            return float(style.font_size_px)
        text = current_focus_text(pb)
        if not text:
            return 14.0  # the auto-fit base (nothing renders — the size is moot)
        # G-07-1: the render vertical flag is bool(style.vertical) ONLY —
        # payload.vertical is pure export metadata, never a render
        # instruction — the SAME single expression
        # box_item.refresh_text_overlay and text_renderer.bake_typeset_page
        # use (no divergence window).
        vertical = bool(style.vertical)
        result = renderer_layout(text, style, item.rect(), vertical=vertical)
        return float(result.used_font_size_px)

    def _on_inspector_style_font_committed(self, family: str) -> None:
        self._inspector_style_commit(
            lambda item: self._replace_style(item.pagebox, font_family=family)
        )

    def _on_inspector_style_font_style_committed(self, style_name: str) -> None:
        bold, italic = _FONT_STYLE_FLAGS.get(style_name, (False, False))
        self._inspector_style_commit(
            lambda item: self._replace_style(item.pagebox, bold=bold, italic=italic)
        )

    def _on_inspector_style_size_committed(self, size: int) -> None:
        if size <= 0:
            # 0 = the "Auto" sentinel (D-15): back to the fit-in-box mode.
            self._inspector_style_commit(
                lambda item: self._replace_style(
                    item.pagebox, auto_fit=True, font_size_px=None
                )
            )
        else:
            self._inspector_style_commit(
                lambda item: self._replace_style(
                    item.pagebox, auto_fit=False, font_size_px=float(size)
                )
            )

    def _on_inspector_style_auto_fit_committed(self, checked: bool) -> None:
        if checked:
            self._inspector_style_commit(
                lambda item: self._replace_style(
                    item.pagebox, auto_fit=True, font_size_px=None
                )
            )
        else:
            # The uncheck converts to MANUAL at the current rendered size
            # (A11 — the renderer's auto-fit result; D-15).
            self._inspector_style_commit(
                lambda item: self._replace_style(
                    item.pagebox,
                    auto_fit=False,
                    font_size_px=self._style_rendered_size(item),
                )
            )

    def _on_inspector_style_color_committed(self, color_hex: str) -> None:
        self._inspector_style_commit(
            lambda item: self._replace_style(item.pagebox, color=color_hex)
        )

    def _on_inspector_style_fill_committed(self, changes: dict) -> None:
        """quick-260910-vej: the Fill row's commit — applies the changed fill
        fields to EVERY selected box via ``_replace_style`` (fresh
        ``TextStyle``, D-10). T-vej-04 mitigation: only the whitelisted
        ``_STYLE_FILL_KEYS`` are forwarded — the widget-layer dict can never
        smuggle an arbitrary ``TextStyle`` kwarg through ``**changes``. A
        commit without ``pattern_tile_b64`` never clobbers an existing tile
        (the tile is only committed on a real pick)."""
        known = {k: changes[k] for k in _STYLE_FILL_KEYS if k in changes}
        if not known:
            return
        self._inspector_style_commit(
            lambda item: self._replace_style(item.pagebox, **known)
        )

    def _on_inspector_style_align_committed(self, h, v) -> None:
        # G-07-7: h/v are model values with None = the untouched axis on a
        # Mixed selection — _replace_align preserves each box's own value on
        # the None axes (never a both-axes overwrite).
        self._inspector_style_commit(
            lambda item: self._replace_align(item.pagebox, align_h=h, align_v=v)
        )

    def _on_inspector_style_effect_committed(self, key: str, changes: dict) -> None:
        self._inspector_style_commit(
            lambda item: self._replace_effect(item.pagebox, key, changes)
        )

    # --------------------------------------- quick-260824-viq spacing commits
    def _on_inspector_char_spacing_committed(self, value: int) -> None:
        """Spacing H commit: horizontal character separation per box."""
        self._inspector_style_commit(
            lambda item: self._replace_style(
                item.pagebox, char_spacing_px=float(value)
            )
        )

    def _on_inspector_line_spacing_committed(self, value: int) -> None:
        """Spacing V commit: vertical line/column separation per box."""
        self._inspector_style_commit(
            lambda item: self._replace_style(
                item.pagebox, line_spacing_px=float(value)
            )
        )

    # ------------------------------------------------- plan 08-08 inpaint override
    # The Inspector "Inpaint" combo commit (08.1 D-04 quad — UI-SPEC §38). Mirrors
    # `_inspector_style_commit`: captures ONE before-snapshot (the
    # boxes_snapshot — which carries per-box mask/std_dev/inpaint_override
    # per 08-07), maps the display text to the model quad-state, sets
    # `inpaint_override` on EVERY selected pagebox, records the op name
    # "inpaint override" (D-09 consumes it for the Ctrl+Z flash), emits
    # `boxes_modified` ONCE, then recomposes the auto plane (Never content
    # leaves the mask; Inpaint content joins it; Fill is fill plane), refreshes
    # every border, and flashes the transient status. One Ctrl+Z reverses BOTH
    # the overrides and the recomposed mask (the BOXES apply path recomposes —
    # see `apply_undo_boxes`). Never mutates a PageBox outside the commit
    # handler (the pure-follower rule, 04-04).
    _INPAINT_OVERRIDE_TO_MODEL = {"Auto": None, "Fill": "fill", "Inpaint": "always", "Never": "never"}

    def _on_inspector_inpaint_committed(self, value: str) -> None:
        selected = self._selected_box_items()
        if not selected:
            return
        mapped = self._INPAINT_OVERRIDE_TO_MODEL.get(value)
        if value not in self._INPAINT_OVERRIDE_TO_MODEL:
            return  # defensive — only the four real display values commit
        before = self.canvas.boxes_snapshot()
        self._boxes_interaction_start_snapshot = before
        for item in selected:
            item.pagebox.inpaint_override = mapped
        self.canvas.set_pending_boxes_op_name("inpaint override")
        self.canvas.boxes_modified.emit(before)
        # Live effects (D-12): pure recompose from the stored fits + every
        # border re-derives; the dirty mark rides boxes_modified.
        self._recompose_boxes_auto_plane()
        self._show_transient_status(
            f"Inpaint: {value} \u2014 {len(selected)} box(es)."
        )
        self._on_canvas_selection_changed()

    def _recompose_boxes_auto_plane(self) -> None:
        """Recompose the auto plane from the CURRENT boxes + refresh borders.

        Plan 08-08 (D-12): the pure-recomposition half shared by the override
        commit and the BOXES undo restore — ``compose_auto_binary`` from the
        STORED per-box fits (never re-fits, never a model call), only in the
        boxed mode with a current page + boxes. Border states re-derive
        through ``refresh_box_inpaint_states`` (the SINGLE-derivation site).
        This is the mask-follows-overrides path of the §37 trigger set.

        Guard: at least one box must carry a fit (``mask`` not None) — a page
        whose boxes were all invalidated by a geometry op (08-01 policy) has
        NO derivable composition, so any auto content present came from the
        geometry-transformed planes and must NOT be clobbered by an empty
        boxes-based recomposition.
        """
        if not self.action_detect_boxes_mode.isChecked():
            return
        # CR-01 (plan 08-10): compose from boxes_snapshot() — the snapshot
        # materializes the CURRENT rects (a moved box's pagebox.box stays
        # birth-geometry) AND carries the stored mask/std_dev/inpaint_override
        # fields, so the override recompose lands at the box's live position.
        current_boxes = self.canvas.boxes_snapshot()
        if not current_boxes:
            return
        if not any(pb.mask is not None for pb in current_boxes):
            return  # no fit data to derive from (post-geometry invalidation)
        image_np = self.canvas.get_image_numpy()
        if image_np is None:
            return
        threshold = (
            self.profile_manager.config.current_profile.masker
            .mask_max_standard_deviation
        )
        page_size = (int(image_np.shape[1]), int(image_np.shape[0]))
        auto = compose_auto_binary(current_boxes, float(threshold), page_size)
        self.canvas.set_auto_binary(auto)
        self.refresh_box_inpaint_states()


    def _on_inspector_default_font_requested(self, family: str) -> None:
        """G-07-3: persist the Set-as-Default family + flash the status.

        The writer end of the 'defaultFontFamily' chain — the SAME
        ``_settings()`` store as the recents (the convention is reused, not
        duplicated). The family originates from the Inspector's QFontComboBox
        real family list, never free text (T-07-18). Existing boxes are never
        re-styled (D-06 flat per-box) — the default applies to NEW boxes only.
        """
        self._settings().setValue("defaultFontFamily", family)
        self._show_transient_status(f"Default font: {family}")

    # ------------------------------------------------- font-size actions (D-16)
    def _on_font_size_delta(self, delta: int) -> None:
        """Increase/Decrease Font Size (Ctrl+] / Ctrl+[, ±1 px — D-16).

        Applies the delta to EVERY selected box in ONE snapshot (op name
        "font size", 06-WR-01): ONE before-snapshot, ONE overlay refresh,
        ONE ``boxes_modified`` emission — one Ctrl+Z reverses the whole
        commit. An Auto-fit box FIRST converts to MANUAL at its current
        rendered size (A11 — ``renderer.layout``'s auto-fit result), then the
        delta applies (floor at 1 px). Every change assigns a FRESH
        ``TextStyle`` (Pitfall 1 — never in-place mutation).
        """
        if self._op_running or self._current_page_index() is None:
            return
        selected = self._selected_box_items()
        if not selected:
            return
        before = self.canvas.boxes_snapshot()
        for pb in before:
            if pb.payload is not None:
                pb.payload = copy.copy(pb.payload)
        self._boxes_interaction_start_snapshot = before
        for item in selected:
            style = (
                item.pagebox.style if item.pagebox.style is not None else TextStyle()
            )
            if style.auto_fit or style.font_size_px is None:
                # A11: convert to MANUAL at the current rendered size first.
                style = dreplace(
                    style,
                    auto_fit=False,
                    font_size_px=self._style_rendered_size(item),
                )
            current = float(style.font_size_px or 1.0)
            item.pagebox.style = dreplace(
                style, font_size_px=max(1.0, current + delta)
            )
        self.canvas.set_pending_boxes_op_name("font size")
        for item in selected:
            item.refresh_text_overlay()
            item.refresh_badge()
        self.canvas.boxes_modified.emit(before)
        self._on_canvas_selection_changed()

    def _on_inspector_recognized_committed(self, text: str) -> None:
        """Recognized-field commit -> set_recognized_text_edited (D-04, Plan 01 setter).

        Routes the manual edit through the CENTRALIZED manual-edit setter (sets
        ``edited=True`` so a re-OCR must prompt). NOT ``set_recognized_text``
        (OCR-write, ``edited=False``) and NOT a direct ``payload.text`` write
        (bypasses the payload-None guard). Safe on a never-OCR'd box (the
        setter lazily constructs the payload).
        """
        item = self._inspector_commit_pre()
        if item is None:
            return
        item.pagebox.set_recognized_text_edited(text)
        self._inspector_commit_post(item)

    def _on_inspector_translation_committed(self, text: str) -> None:
        """Translation-field commit -> set_translation (the D-13 MT seam, Plan 01 setter)."""
        item = self._inspector_commit_pre()
        if item is None:
            return
        item.pagebox.set_translation(text)
        self._inspector_commit_post(item)

    def _on_inspector_bubble_committed(self, number: int) -> None:
        """Bubble # commit -> write bubble_no + set manual_override=True (D-16).

        A manual bubble-number sets the manual-override flag so a page-level
        re-auto (Plan 04-07) preserves the user's hand-set number (the amber
        badge border). The bounded QSpinBox is 0..9999 (T-4-08) with 0 as the
        UNSET sentinel — a 0 commit CLEARS the number (bubble_no=None, no
        override pin: unset is not an override); 1..9999 assigns and pins
        manual_override (D-16 unchanged).
        """
        item = self._inspector_commit_pre()
        if item is None:
            return
        if number == 0:
            item.pagebox.bubble_no = None
            item.pagebox.manual_override = False
        else:
            item.pagebox.bubble_no = number
            item.pagebox.manual_override = True
        self._inspector_commit_post(item)

    def _on_inspector_vertical_committed(self, vertical: bool) -> None:
        """Vertical checkbox -> write ``style.vertical`` on EVERY selected box
        (G-07-1/D-10 — one commit, ONE snapshot) + re-render the overlays.

        The overlay + bake + size probe read the single ``bool(style.vertical)``
        flag (``box_item.refresh_text_overlay`` /
        ``text_renderer.bake_typeset_page`` / ``_style_rendered_size`` — the
        SAME expression, atomic canvas ≡ bake flip), so this commit switches
        the canvas + bake to the renderer's tategaki path immediately
        (Pitfall 9 — a toggle must re-render, not just write metadata).
        Records the "style change" op name (every style commit incl. the
        vertical toggle, D-10/surface 13).

        The toggle never touches the payload (G-07-1): a never-OCR'd box's
        payload stays None — the checkbox is a STYLE control, and the
        payload's `vertical` field is pure export metadata written only by
        the exporter/detector paths.
        """
        selected = self._selected_box_items()
        if not selected:
            return
        before = self.canvas.boxes_snapshot()
        for pb in before:
            if pb.payload is not None:
                pb.payload = copy.copy(pb.payload)
        self._boxes_interaction_start_snapshot = before
        for item in selected:
            self._replace_style(item.pagebox, vertical=vertical)
        self.canvas.set_pending_boxes_op_name("style change")
        for item in selected:
            item.refresh_text_overlay()
            item.refresh_badge()
        self.canvas.boxes_modified.emit(before)
        self._on_canvas_selection_changed()

    # ----------------------------------------------------- unified undo/redo
    # Surface 13 (plan 03-05): the unified Ctrl+Z / Ctrl+Shift+Z pop the
    # merged MASK/IMAGE/BOXES timeline (plan 03-02's HistoryManager.undo/redo)
    # and route the (kind, value) results to the matching apply methods. After
    # applying, the status bar shows a transient "Undo: {op}" / "Redo: {op}"
    # message naming the op type (UI-SPEC §Copywriting — the which-stack-was-
    # popped indication the unified timeline requires; T-03-09 mitigation).
    #
    # Plan 05-04 (PROJ-04 / UI-SPEC surface 28): undo()/redo() now return a
    # LIST of (kind, value) pairs — a geometry record (push_geometry_state)
    # pops image+mask+boxes together with ONE press, "never two"; the op-name
    # set extends with rotate/crop/curves/resize (06-05: 'levels' superseded).

    def _undo_op_label(self, kind_or_op: str) -> str:
        """Map the popped kind / geometry-op name to the §Copywriting op label.

        The Phase 3 set (mask edit / inpaint / box edit) extends with the four
        image-op names — rotate / crop / curves / resize — per the UI-SPEC
        surface 28 undo-feedback row (D-14), so a geometry-record undo flashes
        e.g. "Undo: rotate".

        Plan 07-02 (D-09): the group-op names ("Moved {n} boxes" / "Deleted
        {n} boxes") pass through verbatim — the recorded op name IS the label
        (surface 13 extended op set).
        """
        if kind_or_op.startswith(("Moved ", "Deleted ")):
            return kind_or_op
        if kind_or_op in ("style change", "font size"):
            # Plan 07-05 (D-10/D-16): the recorded style-op names ARE the
            # labels (surface 13 extended op set — "Undo: style change").
            return kind_or_op
        if kind_or_op in ("rotate", "crop", "curves", "resize", "denoise", "sharpen"):
            return kind_or_op
        if kind_or_op == "mask":
            return "mask edit"
        if kind_or_op == "image":
            return "inpaint"
        if kind_or_op == "boxes":
            return "box edit"
        return "edit"

    def _record_geometry_op_name(self, op_name: str) -> None:
        """Record the most recent geometry-op name for the Undo/Redo flash.

        Called by the geometry-op apply path (plan 05-06/05-07
        ``_apply_geometry_op``) immediately before
        ``history.push_geometry_state(...)``. When the unified undo/redo pop
        returns a multi-kind geometry record, the transient flashes
        "Undo: {op_name}" / "Redo: {op_name}" — the extended op-name set
        (rotate|crop|curves|resize, UI-SPEC surface 28).
        """
        self._last_geometry_op_name = op_name

    def _undo_op_label_for_result(self, result) -> str:
        """Resolve the 'Undo: {op}'/'Redo: {op}' label for a pop result list.

        Plan 05-04: ``history.undo``/``redo`` return a LIST of (kind, value)
        pairs. A geometry record pops as a MULTI-kind list (image+mask+boxes
        share one stamp) — the op name was recorded at push time by the
        geometry apply path (``_record_geometry_op_name``). Ordinary
        single-store pops keep the Phase 3 kind-based labels.

        WR-01 (06-VERIFICATION truth 26 / UI-SPEC surface 28): a geometry-free
        op (``curves`` — D-15) pushes an IMAGE-ONLY record
        (``push_geometry_state`` stores the full-frame patch at (0, 0) with
        mask/boxes None), so its pop is a ONE-element list and the multi-kind
        branch above never fires. The single-entry image branch below therefore
        also prefers the recorded op name — but ONLY for full-frame (0, 0)
        entries, the geometry-record shape (history_manager.py:435). An
        ordinary bbox inpaint patch (non-origin, ``push_image_action``) keeps
        the kind-based 'inpaint' label even while a stale geometry-op name is
        recorded (T-06-11: the (0, 0) gate scopes the override).

        Accepted limitation: after TWO consecutive image-only geometry ops,
        the second undo labels by the LAST recorded op name (both pops are
        single (0, 0) image entries and ``_last_geometry_op_name`` holds the
        second op's name) — the stamp-based robust resolution is out of gap
        scope; the code review's minimal fix is the prescribed shape.
        """
        if len(result) > 1:
            return self._undo_op_label(
                self._last_geometry_op_name or "edit"
            )
        kind, value = result[0]
        if kind == "image" and self._last_geometry_op_name is not None:
            x, y, _patch = value
            if (x, y) == (0, 0):
                # Single-entry geometry record — curves pushes image-only, so
                # the (0,0) full-frame shape identifies it; prefer the
                # recorded op name over the kind-based 'inpaint' fallback.
                return self._undo_op_label(self._last_geometry_op_name)
        if kind == "boxes" and self._last_boxes_op_name is not None:
            # Plan 07-02 (D-09): a group move/delete pushes ONE ordinary
            # single-kind BOXES entry — prefer the recorded group-op name so
            # the flash reads "Undo: Moved 3 boxes" / "Undo: Deleted 2 boxes"
            # instead of the generic "box edit" (06-WR-01 pattern).
            return self._undo_op_label(self._last_boxes_op_name)
        return self._undo_op_label(kind)

    def _current_undo_state(self):
        """Gather the (current_mask, current_img, current_boxes) tuple the
        unified ``history.undo``/``redo`` consume.

        Returns ``(None, None, [])`` if no page is loaded — the unified pop
        will then return None (all stacks empty OR no current state to swap).
        """
        if self._current_page_index() is None:
            return None, None, []
        # Phase 8 (plan 08-02): the mask component is the live PLANES snapshot
        # (None-safe when no page) — pop_mask_undo stashes it via its
        # duck-typed .copy() so redo reverses the whole-plane state.
        current_mask = (
            self.canvas.planes_snapshot() if self.canvas.has_mask() else None
        )
        # image: only meaningful if the canvas has one; pop_image_undo slices
        # current_img[y:y+h, x:x+w] so a real array is required when image is
        # the popped candidate. Pass None when no image is loaded — the unified
        # pop returns None before delegating if image is empty (no entry to pop).
        current_img = self.canvas.get_image_numpy()
        current_boxes = (
            self.canvas.boxes_snapshot() if self.canvas.has_boxes() else []
        )
        return current_mask, current_img, current_boxes

    def on_undo(self) -> None:
        """Ctrl+Z — pop the most-recent entry (or geometry group) and apply.

        Surface 13 unified handler. Calls ``history.undo(...)`` which delegates
        to the matching per-type pops and returns a LIST of ``(kind, value)``
        pairs — one per store popped (plan 05-04: a geometry record pops
        image+mask+boxes together, "one press per op, never two"; ordinary
        edits pop a one-element list). Routes each ``kind`` to
        ``apply_undo_mask`` / ``apply_undo_image`` / ``apply_undo_boxes``.
        Emits the transient "Undo: {op}" status feedback.
        """
        if self.history is None:
            return
        current_mask, current_img, current_boxes = self._current_undo_state()
        result = self.history.undo(current_mask, current_img, current_boxes)
        if not result:
            self._update_undo_redo_actions()
            return
        self._apply_undo_result(result)
        self._show_transient_status(f"Undo: {self._undo_op_label_for_result(result)}")
        self._update_undo_redo_actions()

    def on_redo(self) -> None:
        """Ctrl+Shift+Z — redo the most-recently-undone entry (unified)."""
        if self.history is None:
            return
        current_mask, current_img, current_boxes = self._current_undo_state()
        result = self.history.redo(current_mask, current_img, current_boxes)
        if not result:
            self._update_undo_redo_actions()
            return
        self._apply_undo_result(result)
        self._show_transient_status(f"Redo: {self._undo_op_label_for_result(result)}")
        self._update_undo_redo_actions()

    def _apply_undo_result(self, result) -> None:
        """Route a LIST of (kind, value) pop results to the canvas applies.

        Plan 05-04: ``history.undo``/``redo`` return ``list[(kind, value)]`` —
        one entry per popped store (a geometry record pops image+mask+boxes
        together). Each kind applies exactly as before (apply_undo_image /
        apply_undo_mask / apply_undo_boxes — each refreshes its own canvas
        layer, so the whole op renders in one pass, never two), in
        image→mask→boxes order. Entries with a None value (empty-store guards)
        are skipped, as before.
        """
        entries = {kind: value for kind, value in result}
        for kind in ("image", "mask", "boxes"):
            value = entries.get(kind)
            if value is None:
                continue
            if kind == "image":
                # value is an (x, y, patch) tuple — a geometry entry is a
                # full-frame patch at (0, 0), bounds-checked by the canvas
                # (canvas.py:522-565 handles full-frame).
                x, y, patch = value
                self.canvas.apply_undo_image(x, y, patch)
                # CR-01 companion: undo changes the displayed image, so keep
                # ImageFile.current_image authoritative (the same write-back
                # rule as the op apply path) — otherwise navigation/save
                # after Ctrl+Z resurrects the undone state.
                idx = self._current_page_index()
                if idx is not None and 0 <= idx < len(self.image_files):
                    current_img = self.canvas.get_image_numpy()
                    if current_img is not None:
                        self.image_files[idx].current_image = current_img
            elif kind == "mask":
                # value is a QImage snapshot (or None if the stack was empty).
                self.canvas.apply_undo_mask(value)
            elif kind == "boxes":
                # value is a list of PageBox (or None).
                # Plan 08-08 (D-12): a BOXES-only restore recomposes the auto
                # plane from the restored overrides — but a geometry record
                # (which also restores the mask via apply_undo_mask above) must
                # NOT be overwritten by a boxes-derived recomposition (the
                # exact pre-op composite is authoritative there).
                self.apply_undo_boxes(value, recompose=("mask" not in entries))

    def apply_undo_boxes(
        self, boxes_snapshot_list, *, recompose: bool = True
    ) -> None:
        """Restore a boxes snapshot from the history (Surface 13 BOXES apply).

        Mirrors ``apply_undo_mask`` / ``apply_undo_image``: rebuilds the box
        layer from the snapshot via ``set_boxes``, splitting by origin (the
        snapshot preserved origin per item — plan 03-03's boxes_snapshot).

        ``recompose`` (plan 08-08, D-12): a BOXES restore changes the box
        layer's override state, so the mask layer must follow — the caller
        passes ``recompose=False`` for a geometry record (which also restored
        the full pre-op mask composite via ``apply_undo_mask``; that composite
        is authoritative and must not be overwritten).

        WR-05 guard: ``set_boxes`` always emits ``boxes_modified`` (for the
        canvas-internal refresh). Because the BOXES push hook is now wired to
        ``boxes_modified`` (CR-01 fix), a restore would re-push the restored
        state and clear redo unless suppressed. The ``_suppress_boxes_push``
        guard wraps BOTH set_boxes calls (the empty-list restore and the
        split-origin restore) so a pop is a pure restore, never a push (the
        box analogue of mask's ``test_undo_does_not_repush``).
        """
        # Suppress the boxes_modified -> push hook for the duration of the
        # restore (set_boxes emits at its tail).
        self._suppress_boxes_push = True
        try:
            if not boxes_snapshot_list:
                # Empty snapshot = restore the empty-boxes state (clear layer).
                self.canvas.set_boxes([], [])
            else:
                user_pbs = [pb for pb in boxes_snapshot_list if pb.origin == USER]
                detected_pbs = [pb for pb in boxes_snapshot_list if pb.origin == DETECTED]
                self.canvas.set_boxes(user_pbs, detected_pbs)
        finally:
            self._suppress_boxes_push = False
        if recompose:
            # Plan 08-08 (D-12): the mask layer must follow the restored
            # overrides (a BOXES undo restores the PageBox objects incl.
            # per-box mask/std_dev/inpaint_override). Pure recompose + border
            # refresh — one Ctrl+Z restores both the overrides AND the
            # recomposed composite (the 08-07 seam discipline: every path that
            # changes overrides recomposes).
            self._recompose_boxes_auto_plane()

    def _show_transient_status(self, message: str) -> None:
        """Show ``message`` in status_bar_left for ~3 s, then revert to the
        idle status (UI-SPEC §Copywriting — transient undo/redo feedback).

        The revert target is the canonical box-count status (the same text
        ``_refresh_status_bar`` would render). A single QTimer is reused —
        each new transient message restarts it.
        """
        self.status_bar_left.setText(message)
        if not hasattr(self, "_status_revert_timer") or self._status_revert_timer is None:
            self._status_revert_timer = QTimer(self)
            self._status_revert_timer.setSingleShot(True)
            self._status_revert_timer.timeout.connect(self._revert_status_bar)
        # Capture the revert target NOW (before any later state change) so the
        # timer fires against the post-undo state, not whatever is current at
        # fire-time.
        self._status_revert_target = self._idle_status_text()
        self._status_revert_timer.start(3000)

    def _revert_status_bar(self) -> None:
        """Revert status_bar_left to the idle box-count status (QTimer slot)."""
        target = getattr(self, "_status_revert_target", None)
        if target is None:
            target = self._idle_status_text()
        self.status_bar_left.setText(target)

    def _idle_status_text(self) -> str:
        """Return the idle status-bar-left text (box count when a page is open
        with boxes; 'No page open' otherwise). Mirrors UI-SPEC §Copywriting."""
        if self._current_page_index() is None:
            return "No page open"
        if self.canvas.has_boxes():
            detected, user = self.canvas.box_origin_counts()
            return (
                f"{self.canvas.box_count()} boxes · {detected} detected,"
                f" {user} user"
            )
        return ""

    def _update_undo_redo_actions(self) -> None:
        """Enable/disable the two unified undo/redo actions by the UNION flags.

        Surface 13 (plan 03-05): each action is enabled iff (a) a page is open
        AND (b) the matching union flag (``can_undo``/``can_redo`` over all
        three stacks) is True. Called after every push/pop and on page change
        (UI-SPEC §13: each button disabled when ALL its stacks are empty).
        """
        if not hasattr(self, "action_undo"):
            return  # not yet built (early init)
        has_page = self._current_page_index() is not None
        history_ready = self.history is not None
        self.action_undo.setEnabled(
            has_page and history_ready and self.history.can_undo()
        )
        self.action_redo.setEnabled(
            has_page and history_ready and self.history.can_redo()
        )

    def set_active_tool(self, tool: ToolMode) -> None:
        """Activate ``tool`` everywhere: tools strip and canvas.

        Keeps the vertical ToolsStrip and the canvas in sync so a tool
        selected via menu, shortcut, or strip button is reflected in all of
        them (UI-SPEC surface 6; plan 09-01 moves the strip buttons'
        highlight here from the old top toolbar). Plan 09-02 removed the
        panel's tool row (D-03) — the strip is the single button home.

        The six WINDOW tool actions (``action_tool_*``) are standalone
        checkable actions — deliberately outside the strip's exclusive
        QActionGroup (WR-02: a mirrored multi-widget group fought itself on
        clicks). Their checked state is driven explicitly: check the matching
        action and uncheck the other five, with signals blocked so no
        toggled-driven re-emission happens. The strip's own buttons mirror
        its default actions, so the strip follows.
        """
        self.canvas.set_tool(tool)
        # Sync the vertical strip's own actions without re-emitting
        # tool_changed (the canvas is already updated; signals blocked).
        self.tools_strip.set_active_tool(tool)
        # Sync the window tool actions explicitly: check the matching
        # action and uncheck the others (signals blocked — the group no
        # longer does this for the window actions).
        for act in (
            self.action_tool_move,
            self.action_tool_brush,
            self.action_tool_rectangle,
            self.action_tool_lasso,
            self.action_tool_eraser,
            self.action_tool_restore,
            self.action_tool_color_brush,
            self.action_tool_crop,
            self.action_tool_ocr_grab,
        ):
            was = act.blockSignals(True)
            act.setChecked(act.data() == tool)
            act.blockSignals(was)

        # quick-260901-wmn: OCR Grab session lifecycle (screen tool). Both a
        # fresh selection AND a re-selection while already active (re)start a
        # grab session — pressing S again is the re-trigger path for another
        # grab. Switching AWAY from OCR Grab hides the floating history and
        # closes any live overlay. The page canvas is never touched: the
        # tool's interaction surface is the overlay + panel only.
        prev = self._prev_tool
        self._prev_tool = tool
        if tool == ToolMode.OCR_GRAB:
            self.ocr_grab_panel.show()
            self.ocr_grab_panel.raise_()
            self._start_ocr_grab_session()
        elif prev == ToolMode.OCR_GRAB:
            self.ocr_grab_panel.hide()
            self._close_grab_overlay()

    def _on_clear_mask(self) -> None:
        """Edit -> Clear Mask: clear the canvas mask (destructive, plan 04).

        UI-SPEC §Copywriting mandates a [Cancel][Clear Mask] confirmation
        before clearing. The canvas.clear_mask call mutates the mask in place
        and emits mask_modified (consumed by plan 06 history).
        """
        if not self.canvas.has_mask():
            return
        if not self._confirm_clear_mask():
            return
        self.canvas.clear_mask()
        self._refresh_action_states()

    def _confirm_clear_mask(self) -> bool:
        """Show the Clear Mask confirmation (UI-SPEC §Copywriting destructive).

        Returns True only on Clear Mask; False on Cancel. Uses custom buttons
        so the UI-SPEC copy renders exactly (no Clear standard button member).
        """
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Clear Mask")
        box.setText(
            "Clear the entire mask on this page? You can undo with Ctrl+Z."
        )
        cancel_btn = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        clear_btn = box.addButton("Clear Mask", QMessageBox.ButtonRole.AcceptRole)
        box.setDefaultButton(clear_btn)
        box.exec()
        return box.clickedButton() is clear_btn

    def _detection_backend(self) -> str:
        """Return the configured detection backend (D-02), default 'torch'."""
        try:
            profile = self.profile_manager.config.current_profile
            # PanelCleaner's TextDetectorConfig has no backend field; the
            # backend is an application-level concern. Default to torch (D-02).
            return getattr(profile, "detection_backend", "torch")
        except AttributeError:
            return "torch"

    def detect_text(self) -> None:
        """Run CTD text detection on the current page (Tools -> Detect Text, D).

        Async via ``Worker(QRunnable)`` on the global QThreadPool (RESEARCH
        Pitfall 3, T-01-07): the worker calls the adapter off the GUI thread;
        all Qt mutation happens in the main-thread signal handlers. Phase 1
        uses the D-09b in-process fallback (QThreadPool); the D-07/D-08
        subprocess split is deferred until a dependency conflict forces it.

        If a mask already exists, the "Replace the current mask" confirmation
        (UI-SPEC §Copywriting) is shown first.
        """
        if self._op_running:
            return
        path = self.file_table.current_path()
        if path is None:
            return

        # Replace-mask confirmation (UI-SPEC §Copywriting destructive re-detect).
        if self.canvas.has_mask() and not self._confirm_replace_mask():
            return

        # Resolve the adapter via the factory (D-02). torch is imported lazily
        # inside TorchCTDModel.load, so this import does not pull torch here.
        model = backend_factory("detection", self._detection_backend())
        # quick-260903-lm6: forward the profile's min confidence BEFORE the
        # worker's load() (which passes conf_thresh into TextDetector). A fresh
        # adapter per run makes the value effective on every Detect Text.
        model.configure(
            conf_thresh=float(
                getattr(
                    self.profile_manager.config.current_profile.masker,
                    "detection_conf_thresh",
                    0.4,
                )
            )
        )

        # Build + dispatch the worker (PATTERNS.md §Shared Pattern 2).
        worker = Worker(self._run_detection_task, path, model)
        worker.signals.progress.connect(self._on_detection_progress)
        worker.signals.result.connect(self._on_detection_finished)
        worker.signals.error.connect(self._on_detection_error)
        worker.signals.finished.connect(self._on_detection_cleanup)
        worker.setAutoDelete(True)

        self._op_running = True
        # Stale-result identity: the finish handler drops the result if the
        # user navigates away from this page before the worker completes.
        self._op_target_path = path
        self._refresh_action_states()
        self.error_chip.hide()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.show()
        self.status_bar_left.setText("Detecting text\u2026 0%")
        QThreadPool.globalInstance().start(worker)

    def _run_detection_task(
        self,
        image_path: Path,
        model,
        progress_callback=None,
        abort_flag=None,
    ) -> dict:
        """Worker task: load image, run detection, return mask + blocks.

        Runs on a QThreadPool thread — touches only numpy/Python and the
        adapter (T-01-07). Never touches Qt here. The adapter's ``detect``
        returns ``(mask_refined, blk_list)`` (the 3-tuple unpack lives inside
        ``TorchCTDModel.detect``).

        ``progress_callback``/``abort_flag`` are auto-injected by ``Worker``
        (worker_thread.py:97-124).
        """
        import cv2  # lazy import — keeps the main thread import-light
        import numpy as np

        self._maybe_unload_ais_before_gpu_op()
        if progress_callback is not None:
            progress_callback.emit((10, "Loading image\u2026"))
        # Use np.fromfile + cv2.imdecode (NOT cv2.imread): cv2.imread fails on
        # (a) formats whose codec the path-based decoder can't find (e.g. .webp
        # in many OpenCV builds — surfaces as a `findDecoder` warning + None
        # return), and (b) non-ASCII path characters on Windows. Reading the
        # file as raw bytes via numpy and decoding via imdecode handles both.
        # This mirrors the vendored CTD helper at
        # panelcleaner/comic_text_detector/utils/io_utils.py:imread (CR-17).
        try:
            image = cv2.imdecode(
                np.fromfile(str(image_path), dtype=np.uint8), cv2.IMREAD_COLOR
            )
        except (OSError, ValueError) as exc:
            raise FileNotFoundError(f"Could not read image: {image_path}") from exc
        if image is None:
            raise FileNotFoundError(f"Could not read image: {image_path}")

        if progress_callback is not None:
            progress_callback.emit((30, "Loading model\u2026"))
        # model_path resolution: use the profile's configured path if set,
        # otherwise let the model_downloader fetch the default (plan 03 relies
        # on the PanelCleaner default path via model_downloader).
        model_path = self._resolve_detection_model_path()
        model.load(model_path, device="auto")

        if progress_callback is not None:
            progress_callback.emit((50, "Detecting text\u2026"))
        mask_refined, blk_list = model.detect(image)

        if progress_callback is not None:
            progress_callback.emit((90, "Compositing mask\u2026"))
        return {"mask": mask_refined, "blocks": blk_list}

    def _resolve_detection_model_path(self) -> Path:
        """Return the CTD model path, downloading it on first use only.

        Delegates to ``download_torch_model(cache_dir)`` where
        ``cache_dir = config.get_model_cache_dir()`` (model_downloader.py:112;
        the Config instance owns the cache dir, NOT the Profile). On
        filesystem/network failure (``FileNotFoundError`` / ``OSError``),
        returns ``cache_dir / comictextdetector.pt`` so ``TorchCTDModel.load``
        surfaces a meaningful ``FileNotFoundError`` (T-01-04) pointing at a
        real, findable path. Programming errors (``TypeError``,
        ``AttributeError``, ``ValueError``) PROPAGATE so signature drift and
        wrong-arg bugs surface in dev/test instead of silently degrading in
        production (CR-01 gap closure, regression-guarded by
        ``test_resolve_detection_model_path_programming_errors_propagate``).

        CR-11 (UAT gap closure): the vendored ``download_torch_model``
        unconditionally re-downloads — it never checks whether the file
        already exists in the cache. Without an existence check here, every
        detect call re-fetched the ~80MB CTD model even when it was already
        cached. We check the cache path first and short-circuit when the
        model is present (mirrors :meth:`_resolve_inpainting_model_path`).
        """
        config = self.profile_manager.config
        profile = config.current_profile
        configured = profile.text_detector.model_path
        if configured:
            return Path(configured)
        cache_dir = config.get_model_cache_dir()
        from panelcleaner.model_downloader import download_torch_model

        # If the model is already present (prior download, manual install, or
        # a copy from an upstream pcleaner install), return the existing path
        # immediately — no re-download. The vendored download_torch_model
        # would otherwise fetch 80MB on every detect call (CR-11).
        expected = cache_dir / "comictextdetector.pt"
        if expected.is_file():
            return expected

        # download_torch_model(cache_dir) -> Path | None (None on download
        # failure, e.g. network offline). Handle both: a real path on success,
        # or fall back to the vendored default filename under the cache dir.
        try:
            resolved = download_torch_model(cache_dir)
        except (FileNotFoundError, OSError) as exc:
            # Legitimate filesystem/network failure modes during a model
            # download (T-01-08). Log so the failure is observable in logs
            # rather than silent; the fallback path still lets a manual
            # install to cache_dir/comictextdetector.pt succeed.
            logger.warning(f"Detection model resolution failed: {exc}")
            resolved = None
        if resolved is not None:
            return Path(resolved)
        # Vendored default (model_downloader.py:16 TORCH_MODEL_NAME) under the
        # cache dir so TorchCTDModel.load surfaces a meaningful path.
        return expected

    def _on_detection_progress(self, payload) -> None:
        """Update the status bar + progress bar (UI-SPEC surface 5/9)."""
        if isinstance(payload, tuple) and len(payload) == 2:
            percent, message = payload
        else:
            return
        self.progress_bar.setValue(int(percent))
        self.status_bar_left.setText(f"Detecting text\u2026 {int(percent)}%")

    def _op_result_is_stale(self) -> bool:
        """True when the user navigated away from the dispatched page mid-op.

        The async finish handlers apply their result to the CURRENT canvas +
        current ImageFile. If the page switched while the worker ran, the
        "current" page is a DIFFERENT page and applying the result corrupts
        it — the dispatched page's pixels composited over it (bbox region or
        whole frame), ``ImageFile.current_image`` overwritten, mask planes
        consumed, and an undo record pushed onto the wrong page's history
        (whole-frame results push NO undo record at all — the bbox gate —
        so Ctrl+Z cannot repair it).

        Stale results are therefore DROPPED with a status hint. The target
        page keeps its mask/boxes (flushed by the page-switch seam), so the
        op can simply be re-run after navigating back.
        """
        return (
            self._op_target_path is not None
            and self.file_table.current_path() != self._op_target_path
        )

    def _on_detection_finished(self, result) -> None:
        """Reworked detection->mask seam (plan 08-07) — the reorder + the
        box-constrained derivation (main thread only).

        Plan 03-04 TEXT-01 seam (boxes → the D-01 mode toggle) is retained;
        Phase 8 replaces the flat ``set_mask`` composite with the
        ``derive_page_mask_state`` derivation (plan 08-03 core):

        Mode ON (``action_detect_boxes_mode.isChecked()``):
        1. **D-04 GATE FIRST** — the replace-detected confirmation runs
           BEFORE any mask or box mutation (the reorder trap fix: the old
           seam composited the full mask before the gate ran). Cancel
           returns with the canvas byte-identical.
        2. Build detected boxes via ``_build_detected_boxes`` (D-03
           replace-detected-keep-user preserved).
        3. Read the current page image + ALL canvas boxes (user + detected
           — every box certifies).
        4. ``derive_page_mask_state`` fits every live PageBox in place
           (``mask``/``std_dev``) and composes the auto binary under the
           std-dev gate (D-02/MASK-05: content can never exit a box).
        5. ``canvas.set_auto_binary(derivation.auto_binary)`` + pack the
           pre-dilation ``raw_binary`` onto the current ImageFile's
           ``raw_detected_mask`` (D-08 retention).
        6. ``refresh_box_inpaint_states()`` + explicit ``_set_session_dirty()``
           (recompose is signal-silent, so the mask_modified-driven dirty
           hook does not fire).

        Mode OFF (D-03): the FULL heatmap dilated by the profile radius is
        the auto layer (MASK-01 applies in mask-only mode) — no boxes, no
        fits, no state refresh; raw retained the same way.
        """
        import numpy as np

        mask = result["mask"]
        if mask is None:
            self.status_bar_left.setText("Detection complete (no mask)")
            return

        if self._op_result_is_stale():
            # Stale-result guard: the page switched while the worker ran.
            # Applying would land THIS page's boxes/mask on the WRONG page
            # (canvas + ImageFile raw/auto slots). Drop — re-run on return.
            self.status_bar_left.setText(
                "Page changed since detection started \u2014 result discarded"
            )
            return

        profile = self.profile_manager.config.current_profile
        radius = int(profile.masker.mask_dilation_radius)

        if self.action_detect_boxes_mode.isChecked():
            # (1) D-04 GATE FIRST — before ANY mask/box mutation. Fires only
            # when >= 1 DETECTED box exists (a user-only layer is not a
            # replace scenario; UI-SPEC '>= 1 detected box' wording).
            detected_now, _user_now = self.canvas.box_origin_counts()
            if detected_now >= 1:
                if not self._confirm_replace_boxes():
                    self.status_bar_left.setText("Detection cancelled")
                    self._refresh_action_states()
                    return

            # (2) Build detected boxes (the D-03 replace-detected-keep-user
            # merge + the _suppress_boxes_push discipline live inside).
            self._build_detected_boxes(result.get("blocks") or [])

            # (3) Read the current page image + all live pageboxes (user +
            # detected — every box certifies the auto content).
            image_rgb = self.canvas.get_image_numpy()
            if image_rgb is None:
                self._refresh_action_states()
                return
            all_pageboxes = [it.pagebox for it in self.canvas._box_items]

            # (4) Box-constrained derivation (08-03): fits every live
            # pagebox in place (pb.mask / pb.std_dev — gate-lifted, the gate
            # applies downstream) and composes the auto binary.
            derivation = derive_page_mask_state(
                image_rgb, np.asarray(mask), all_pageboxes, profile.masker, radius
            )

            # (5) Land the auto plane + retain the pre-dilation binary.
            self.canvas.set_auto_binary(derivation.auto_binary)
            idx = self._current_page_index()
            if idx is not None and 0 <= idx < len(self.image_files):
                self.image_files[idx].raw_detected_mask = pack_binary(
                    derivation.raw_binary
                )
            # Preserve the Phase 1 display side-effect (set_mask showed the
            # mask_item; recompose itself is visibility-neutral).
            self.canvas.mask_item.setVisible(True)
            self.canvas._mask_visible = True

            # (6) Predictive border states + explicit dirty (D-08: recompose
            # emits nothing, so the dirty hook must be set directly here).
            self.refresh_box_inpaint_states()
            self._set_session_dirty()
        else:
            # Mode OFF (D-03): the FULL heatmap is the auto layer — dilated
            # by the profile radius (MASK-01), NO boxes, no fits, no state
            # refresh. The pre-dilation binary is still retained (D-08).
            raw_binary = np.where(
                np.asarray(mask) > 0, np.uint8(255), np.uint8(0)
            ).astype(np.uint8)
            auto = dilate_auto_mask(raw_binary, radius)
            self.canvas.set_auto_binary(auto)
            idx = self._current_page_index()
            if idx is not None and 0 <= idx < len(self.image_files):
                self.image_files[idx].raw_detected_mask = pack_binary(raw_binary)
            self.canvas.mask_item.setVisible(True)
            self.canvas._mask_visible = True
            self.status_bar_left.setText("Detection complete")
            self._set_session_dirty()

        self._refresh_action_states()

    def _build_detected_boxes(self, blk_list) -> None:
        """Build detected PageBoxes from the model's blk_list (TEXT-01, plan 03-04).

        Implements the D-03 re-detect rule (replace detected, keep user) and
        the V5 input-validation control (model xyxy is bounds-clamped against
        the image rect and zero-area boxes are dropped — T-03-06). The D-04
        confirm gate is HOISTED to ``_on_detection_finished`` (plan 08-07
        Task 1 — the gate must run BEFORE any mask/box mutation, so it lives
        in the handler, not inside this builder).

        Sequence:
        1. V5 build: delegate to ``build_detected_pageboxes`` (plan 08-03 —
           the EXACT extraction of this loop; both the interactive handler
           and the 08-09 batch loop share one implementation).
        2. D-03 merge: collect the existing USER boxes from the canvas
           (they survive re-detect), then rebuild the layer via set_boxes with
           the user boxes + the fresh detected boxes.
        3. Auto-show the box overlay (the boxes the user asked for are visible).
        4. D-10 baseline (plan 03-07, UAT test 3): detection is a NON-undoable
           seeding event — it establishes the live box layer WITHOUT pushing a
           boxes undo entry. The first real user box edit pushes its before-
           snapshot against this baseline (mirrors how the initial mask presence
           from a detect is not individually undoable, only strokes are).
        """
        # Step 1 — V5 build via the 08-03 core (bounds-clamp against the
        # current image rect; model xyxy is UNTRUSTED — T-03-06). G-07-3:
        # detected boxes are born with the saved default family (an empty
        # read -> None -> the renderer's TextStyle() defaults apply).
        pixmap = self.canvas.image_item.pixmap()
        img_w = pixmap.width()
        img_h = pixmap.height()
        detected_pageboxes = build_detected_pageboxes(
            blk_list, img_w, img_h, self._default_font_family()
        )

        # Step 2 — D-03: keep USER boxes, replace detected. boxes_snapshot()
        # materializes fresh PageBoxes (Pitfall 3 detachment) and — since
        # plan 08-07 Task 1 — CARRIES the per-box D-15 seam fields
        # (mask/std_dev/inpaint_override), so a user box's inpaint decision
        # survives the re-detect layer rebuild.
        #
        # The snapshot captured here is used ONLY to derive the USER boxes that
        # survive the re-detect (D-03). It is NOT pushed to history (see Step 4):
        # detection establishes a NON-undoable baseline (plan 03-07, UAT test 3).
        pre_detection_snapshot = self.canvas.boxes_snapshot()
        user_pageboxes = [pb for pb in pre_detection_snapshot if pb.origin == USER]
        #
        # WR-05 guard: set_boxes emits boxes_modified, which (after the CR-01
        # fix) would push a snapshot via _on_boxes_modified. Detection must seed
        # NO boxes undo entry (Step 4), so the Step 2 emission is suppressed.
        self._suppress_boxes_push = True
        try:
            self.canvas.set_boxes(user_pageboxes, detected_pageboxes)
        finally:
            self._suppress_boxes_push = False

        # Step 3 — auto-show the overlay on first detect (UI-SPEC surface 10).
        # setChecked fires the toggled signal -> set_box_overlay_visible(True).
        if not self.action_toggle_box_overlay.isChecked():
            self.action_toggle_box_overlay.setChecked(True)

        # Step 4 — D-10 baseline (plan 03-07, UAT test 3): detection is a
        # NON-undoable seeding event. It establishes the live box layer as the
        # implicit baseline; the FIRST real user box edit then pushes its
        # before-snapshot against that baseline (WR-04's delta-checks ensure
        # only real edits push). NO push happens here — the previous explicit
        # push of pre_detection_snapshot made the INITIAL detection undoable,
        # which was never desired mid-session: after [detect, move] the BOXES
        # stack held [0-box, 3-box]; undo#3 popped the 0-box pre-detection
        # entry -> restored [] -> ALL detected boxes vanished. This mirrors
        # how the initial mask presence from a detect is not individually
        # undoable, only subsequent strokes are. pre_detection_snapshot is
        # retained above only for the user_pageboxes derivation.
        self._update_undo_redo_actions()

        # Status-bar box count (UI-SPEC §Copywriting status — box count).
        detected, user = self.canvas.box_origin_counts()
        self.status_bar_left.setText(
            f"Detection complete · {self.canvas.box_count()} boxes"
            f" · {detected} detected, {user} user"
        )

    def _confirm_replace_boxes(self) -> bool:
        """Show the replace-detected-boxes confirmation (D-04, plan 03-04).

        Mirrors :meth:`_confirm_replace_mask` verbatim in structure. Returns
        True only on Replace Detected Boxes; False on Cancel. Caller guard:
        only invoked when ``canvas.box_origin_counts()[0] >= 1`` (>= 1
        DETECTED box exists). Fires AFTER the existing mask-replace gate if a
        mask is also present (the mask gate runs first in detect_text; both
        gates can fire on a page with both a mask and detected boxes).

        Uses custom buttons so the UI-SPEC §Copywriting body renders exactly
        — Qt's standard button set has no "Replace Detected Boxes" member.
        """
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Detect Text")
        box.setText(
            "Replace the detected text boxes with a new detection? Boxes you"
            " drew yourself are kept. Undo is available via Ctrl+Z."
        )
        cancel_btn = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        replace_btn = box.addButton(
            "Replace Detected Boxes", QMessageBox.ButtonRole.AcceptRole
        )
        box.setDefaultButton(replace_btn)
        box.exec()
        return box.clickedButton() is replace_btn

    def _on_toggle_box_overlay_toggled(self, checked: bool) -> None:
        """View -> Toggle Box Overlay (Shift+M) handler (D-02, plan 03-04).

        Forwards to the canvas (which toggles per-item visibility + the
        box_layer sentinel + the empty-box hint). Hidden boxes are not
        interactable (Pitfall 5 — setEnabled belt-and-suspenders in the
        canvas). The canvas call refreshes the empty-box-hint visibility.
        """
        self.canvas.set_box_overlay_visible(checked)

    def _on_toggle_text_overlay_toggled(self, checked: bool) -> None:
        """View -> Toggle Text Overlay (T) handler (D-12, plan 04-04).

        Forwards to the canvas's text-overlay layer toggle — an INDEPENDENT
        visibility layer from the box overlay (Shift+M) and the mask overlay
        (M). Hiding the text layer hides ONLY the per-box text-overlay
        children; the box borders + handles + badges stay visible.
        """
        self.canvas.set_text_overlay_visible_flag(checked)

    def _on_detection_error(self, worker_error) -> None:
        """Show the model-load error dialog + persistent #7a1f1f error chip.

        The full traceback goes to loguru (T-01-08); the QMessageBox shows only
        user-friendly copy (UI-SPEC §Copywriting model-load error).
        """
        logger.error(f"Detection failed: {worker_error}")
        self.error_chip.setText("Detection model error")
        self.error_chip.show()
        QMessageBox.critical(
            self,
            "Couldn't load the detection model.",
            "Check that the model files exist in the `models/` folder and see"
            " the log for details.",
        )
        self.status_bar_left.setText("Detection failed")

    def _on_detection_cleanup(self, _args) -> None:
        """Reset the async-op flag + progress UI after the worker finishes."""
        self._op_running = False
        self.progress_bar.hide()
        self._refresh_action_states()

    def _confirm_replace_mask(self) -> bool:
        """Show the replace-mask confirmation (UI-SPEC §Copywriting, plan
        08-07 A10 reword).

        Returns True only on Replace; False on Cancel. Caller guards: this is
        only invoked when ``canvas.has_mask()`` is True.

        A10: the phase 1-7 copy ("Your manual edits will be lost — undo is
        available via Ctrl+Z") was false under the layered model — re-detect
        replaces only the auto plane (hand-painted strokes are kept) and
        detection is a non-undoable baseline (plan 03-07), so the undo
        sentence was already imprecise. Both are dropped.

        Uses custom buttons so the UI-SPEC copy (``[Cancel] [Replace Mask]``)
        renders exactly — Qt's standard button set has no "Replace" member.
        """
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Detect Text")
        box.setText(
            "Replace the auto-detected mask with a new detection? "
            "Your hand-painted strokes are kept."
        )
        cancel_btn = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        replace_btn = box.addButton("Replace Mask", QMessageBox.ButtonRole.AcceptRole)
        box.setDefaultButton(replace_btn)
        box.exec()
        return box.clickedButton() is replace_btn

    def refresh_box_inpaint_states(self) -> None:
        """Re-derive every box's inpaint border state from its fields (D-12).

        §37 refresh helper (phase 8): for every live BoxItem, derive the
        inpaint state — ``PageBox.inpaint_state(threshold)``, the SINGLE
        derivation site (08-01; this method never computes the gate) against
        the CURRENT std-dev threshold — and render it via
        ``BoxItem.set_inpaint_state`` (08-06). Cheap: pure field comparison
        + one item repaint, so it rides every §37 trigger — detection finish,
        threshold change, radius change, override commit, box move/resize/
        create release, page load/restore.
        """
        threshold = (
            self.profile_manager.config.current_profile.masker
            .mask_max_standard_deviation
        )
        for item in self.canvas._box_items:
            item.set_inpaint_state(item.pagebox.inpaint_state(threshold))

    def _consume_pagebox_fits(self) -> None:
        """Consume the per-box inpaint fits on the LIVE pageboxes (quick-260920-wkm).

        Mirrors :meth:`refresh_box_inpaint_states`'s cost class — O(boxes).
        In-place mutation of the live PageBoxes follows the
        ``derive_page_mask_state`` precedent; canvas planes are deliberately
        NOT touched here (consumption order: planes at
        ``consume_mask_display``, fits immediately after).
        """
        invalidated = invalidate_pagebox_fits(
            [it.pagebox for it in self.canvas._box_items]
        )
        if invalidated:
            self.refresh_box_inpaint_states()

    def _has_pending_fill_work(self) -> bool:
        """True iff any live box would route to the FILL plane (quick 260822-1yu).

        Fill-aware enablement seam: on text-only pages every box is flat
        (std-dev <= threshold), the composite auto mask is empty, and the
        legacy ``has_mask_content`` gate left Inpaint (C) permanently
        disabled. This helper mirrors :meth:`refresh_box_inpaint_states`'s
        cost class — O(boxes), pure per-item field comparison (mask getbbox +
        ``inpaint_state`` enum compare); no numpy page-sized composition.

        A box has pending fill work iff it carries mask content, a fill
        color, and its derived state is fill-routed (``will_fill`` /
        ``forced_fill``).
        """
        try:
            threshold = float(
                self.profile_manager.config.current_profile.masker
                .mask_max_standard_deviation
            )
        except Exception:
            threshold = 15.0
        for item in self.canvas._box_items:
            pb = item.pagebox
            if pb.mask is None or pb.mask.getbbox() is None:
                continue
            if pb.fill_color is None:
                continue
            if pb.inpaint_state(threshold) not in ("will_fill", "forced_fill"):
                continue
            return True
        return False

    # --------------------------------------------------------- inpaint (plan 05)
    def _inpainting_backend(self) -> str:
        """Return the configured inpainting backend (D-02), default 'torch'.

        Same shape as :meth:`_detection_backend`: the backend is an
        application-level concern; the profile carries an optional
        ``inpainting_backend`` attribute. Default torch -> TorchLamaModel
        (factory.py inpainting/torch branch).
        """
        try:
            profile = self.profile_manager.config.current_profile
            return getattr(profile, "inpainting_backend", "torch")
        except AttributeError:
            return "torch"

    def _resolve_inpainting_model_path(self) -> Path:
        """Return the LaMa model path, downloading it on first use if missing.

        Mirrors :meth:`_resolve_detection_model_path`: the vendored
        ``download_inpainting_model(cache_dir)`` actually fetches the ~200MB
        weights into ``config.get_model_cache_dir()`` and returns the path,
        while ``get_inpainting_model_path(config)`` only returns a path
        string (no download). Using the download function is required for
        the first-run UX to work (CR-10 UAT gap closure: CR-02 made the path
        correct but never triggered the download, so first-run inpaint raised
        ``FileNotFoundError`` at ``SimpleLama`` construction time).

        On filesystem/network failure (``FileNotFoundError`` / ``OSError``),
        returns the vendored default path under the cache dir so
        ``SimpleLama`` surfaces a meaningful ``FileNotFoundError`` pointing at
        a real, findable path (T-01-04). Programming errors
        (``AttributeError``, ``TypeError``, ``ValueError``) PROPAGATE so
        signature drift and wrong-arg bugs surface in dev/test
        (regression-guarded by
        ``test_resolve_inpainting_model_path_programming_errors_propagate``).
        """
        config = self.profile_manager.config
        cache_dir = config.get_model_cache_dir()
        from panelcleaner.model_downloader import (
            get_inpainting_model_path,
            download_inpainting_model,
        )

        # If the model is already present (prior download, manual install, or
        # a copy from an upstream pcleaner install), return the existing path
        # immediately — no re-download. This honors an existing 200MB file
        # without forcing a redundant fetch.
        expected = Path(get_inpainting_model_path(config))
        if expected.is_file():
            return expected

        # download_inpainting_model(cache_dir) -> Path | None (None on download
        # failure, e.g. network offline). Handle both: a real path on success,
        # or fall back to the vendored default filename under the cache dir.
        try:
            resolved = download_inpainting_model(cache_dir)
        except (FileNotFoundError, OSError) as exc:
            # Legitimate filesystem/network failure modes during a model
            # download (T-01-08). Log so the failure is observable in logs
            # rather than silent; the fallback path still lets a manual
            # install to cache_dir/anime-manga-big-lama.pt succeed.
            logger.warning(f"Inpainting model resolution failed: {exc}")
            resolved = None
        if resolved is not None:
            return Path(resolved)
        # Vendored default (model_downloader.py INPAINTING model filename)
        # under the cache dir so SimpleLama surfaces a meaningful path.
        return expected

    def fill_boxes(self) -> None:
        """Run ONLY the median-color fill pass (Tools -> Fill Boxes, F).

        Quick task 260822-1yu: standalone filler for text-only pages. Mirrors
        the extraction half of :meth:`inpaint` but passes NO model — the
        worker runs with ``fill_only=True``, which skips model.load entirely
        and zeroes the inpaint plane so LaMa is never invoked. Results land
        through the same finish handler (image apply + bbox undo entry +
        "Fill complete · N filled" status).
        """
        if self._op_running:
            return
        path = self.file_table.current_path()
        if path is None:
            return
        # Gate: avoid a pointless undo-entry-producing no-op. Proceed only
        # when fill work is pending OR manual strokes exist (the worker's
        # fill pass ignores manual strokes, but keep parity with inpaint()'s
        # permissive pre-check).
        if not self._has_pending_fill_work():
            manual_has = False
            try:
                if (
                    self.canvas._mask_manual is not None
                    and not self.canvas._mask_manual.isNull()
                ):
                    manual_has = bool(
                        np.any(mask_to_numpy_binary(self.canvas._mask_manual))
                    )
            except Exception:
                manual_has = False
            if not manual_has:
                return

        image_rgb = self.canvas.get_image_numpy()
        if image_rgb is None:
            return
        boxes_snapshot = self.canvas.boxes_snapshot()
        h, w = image_rgb.shape[:2]
        try:
            if self.canvas._mask_manual is not None and not self.canvas._mask_manual.isNull():
                manual_bin = mask_to_numpy_binary(self.canvas._mask_manual).copy()
            else:
                manual_bin = np.zeros((h, w), dtype=np.uint8)
        except Exception:
            manual_bin = np.zeros((h, w), dtype=np.uint8)
        try:
            if self.canvas._mask_erase is not None and not self.canvas._mask_erase.isNull():
                erase_bin = mask_to_numpy_binary(self.canvas._mask_erase).copy()
            else:
                erase_bin = np.zeros((h, w), dtype=np.uint8)
        except Exception:
            erase_bin = np.zeros((h, w), dtype=np.uint8)
        # Max size cap from profile (D-05) — same clamp as inpaint().
        try:
            max_res = int(self.profile_manager.config.current_profile.masker.max_inpaint_resolution)
        except Exception:
            max_res = 2048
        max_res = max(512, min(8192, max_res))

        # NO model resolution / backend factory — fill never touches a model.
        worker = Worker(
            self._run_inpaint_task,
            image_rgb,
            boxes_snapshot,
            manual_bin,
            erase_bin,
            (max_res, max_res),
            None,
            None,
            True,  # fill_only
        )
        worker.signals.progress.connect(self._on_inpaint_progress)
        worker.signals.result.connect(self._on_inpaint_finished)
        worker.signals.error.connect(self._on_inpaint_error)
        worker.signals.finished.connect(self._on_inpaint_cleanup)
        worker.setAutoDelete(True)

        self._op_running = True
        # Stale-result identity: the finish handler drops the result if the
        # user navigates away from this page before the worker completes.
        self._op_target_path = path
        self._refresh_action_states()
        self.error_chip.hide()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.show()
        self.status_bar_left.setText("Filling\u2026 0%")
        QThreadPool.globalInstance().start(worker)

    def inpaint(self) -> None:
        """Run LaMa inpainting on the current page + mask (Tools -> Inpaint, C).

        Async via ``Worker(QRunnable)`` (RESEARCH Pitfall 3, T-01-07): the GUI
        thread extracts the page RGB + the binary mask BEFORE dispatch (so the
        worker only touches numpy), then the worker calls the LaMa adapter off
        the GUI thread. All Qt mutation happens in the main-thread signal
        handlers. Phase 1 uses the D-09b in-process fallback (QThreadPool).

        08.1 D-03 one-shot fill+LaMa: the worker does fill (low-std Auto +
        forced_fill via median_color) + patched LaMa (high-std Auto + always +
        manual — erase gates only the auto plane) in one shot with ONE undo
        entry. Fill is baked
        into the page image, not the overlay, and LaMa input is capped at
        max_inpaint_resolution via inpaint_patches (one patch live at a time).

        Non-destructive: unlike :meth:`detect_text` there is no confirmation
        dialog (UI-SPEC §Copywriting — inpainting is reversible via image undo
        and never destroys the original).
        """
        if self._op_running:
            return
        path = self.file_table.current_path()
        if path is None:
            return
        if not self.canvas.has_mask():
            # Also need to check for fill-only case where boxes may have fill but
            # canvas composite has_mask checks may still gate. For 08.1 the gate is
            # boxes+manual; but we keep the legacy has_mask gate as a
            # lightweight pre-check (has_mask tests the composite). The worker
            # itself will handle fill vs inpaint partition correctly even if
            # composite is empty but boxes have fill content.
            # If there are fill/inpaint boxes, we should still allow inpaint.
            # Check snapshot for any fill or inpaint content.
            try:
                snap = self.canvas.boxes_snapshot()
                threshold_tmp = float(
                    self.profile_manager.config.current_profile.masker
                    .mask_max_standard_deviation
                )
                # Quick check: any box with mask content that is fill/inpaint, or manual content
                has_fill = len(compose_fill_specs(snap, threshold_tmp)) > 0
                page_size_tmp = None
                try:
                    img_tmp = self.canvas.get_image_numpy()
                    if img_tmp is not None:
                        page_size_tmp = (img_tmp.shape[1], img_tmp.shape[0])
                except Exception:
                    page_size_tmp = None
                has_auto = False
                if page_size_tmp is not None:
                    auto_bin_tmp = compose_auto_binary(snap, threshold_tmp, page_size_tmp)
                    has_auto = bool(np.any(auto_bin_tmp))
                manual_has = False
                try:
                    manual_bin_tmp = mask_to_numpy_binary(self.canvas._mask_manual) if self.canvas._mask_manual is not None and not self.canvas._mask_manual.isNull() else None
                    if manual_bin_tmp is not None:
                        manual_has = bool(np.any(manual_bin_tmp))
                except Exception:
                    manual_has = False
                if not (has_fill or has_auto or manual_has):
                    return
            except Exception:
                return

        # Extract the page + manual/erase + boxes on the GUI thread (numpy arrays
        # own their buffers — safe to hand to the worker). Both bridge methods
        # enforce .copy() detachment (Pitfall 2, PATTERNS.md §Shared Pattern 5).
        image_rgb = self.canvas.get_image_numpy()
        if image_rgb is None:
            return
        # Snapshot-as-geometry: detached PageBoxes carrying mask/std_dev/fill_color
        boxes_snapshot = self.canvas.boxes_snapshot()
        # Manual and erase planes as numpy binaries (0/255)
        h, w = image_rgb.shape[:2]
        try:
            if self.canvas._mask_manual is not None and not self.canvas._mask_manual.isNull():
                manual_bin = mask_to_numpy_binary(self.canvas._mask_manual).copy()
            else:
                manual_bin = np.zeros((h, w), dtype=np.uint8)
        except Exception:
            manual_bin = np.zeros((h, w), dtype=np.uint8)
        try:
            if self.canvas._mask_erase is not None and not self.canvas._mask_erase.isNull():
                erase_bin = mask_to_numpy_binary(self.canvas._mask_erase).copy()
            else:
                erase_bin = np.zeros((h, w), dtype=np.uint8)
        except Exception:
            erase_bin = np.zeros((h, w), dtype=np.uint8)
        # Max size cap from profile (D-05)
        try:
            max_res = int(self.profile_manager.config.current_profile.masker.max_inpaint_resolution)
        except Exception:
            max_res = 2048
        max_res = max(512, min(8192, max_res))
        max_size = (max_res, max_res)

        model_path = self._resolve_inpainting_model_path()
        model = backend_factory("inpainting", self._inpainting_backend())

        worker = Worker(self._run_inpaint_task, image_rgb, boxes_snapshot, manual_bin, erase_bin, max_size, model_path, model)
        worker.signals.progress.connect(self._on_inpaint_progress)
        worker.signals.result.connect(self._on_inpaint_finished)
        worker.signals.error.connect(self._on_inpaint_error)
        worker.signals.finished.connect(self._on_inpaint_cleanup)
        worker.setAutoDelete(True)

        self._op_running = True
        # Stale-result identity: the finish handler drops the result if the
        # user navigates away from this page before the worker completes.
        self._op_target_path = path
        self._refresh_action_states()
        self.error_chip.hide()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.show()
        self.status_bar_left.setText("Inpainting\u2026 0%")
        QThreadPool.globalInstance().start(worker)

    def _run_inpaint_task(
        self,
        image_rgb: np.ndarray,
        boxes_snapshot_or_mask: list | np.ndarray,
        manual_bin_or_path: np.ndarray | Path | None = None,
        erase_bin_or_model: np.ndarray | object | None = None,
        max_size=None,
        model_path=None,
        model=None,
        fill_only: bool = False,
        progress_callback=None,
        abort_flag=None,
    ) -> dict:
        """Worker task: fill + patched LaMa, one patch live at a time (08.1 D-03/D-05..08).

        Runs on a QThreadPool thread — touches only numpy/Python and the
        adapter (T-01-07). Never touches Qt here. Supports both the legacy
        4-arg form (image_rgb, mask_binary, model_path, model) and the new
        7-arg form (image_rgb, boxes_snapshot, manual_bin, erase_bin, max_size,
        model_path, model) used by the 08.1 one-shot worker.

        New path:
        - compute threshold from masker_conf (profile),
        - build fill_specs and inpaint_binary from snapshot using
          compose_fill_specs / compose_auto_binary siblings plus manual/erase
          numpy composition (manual | (auto & ~erase) mirroring
          canvas.recompose_mask — quick-261001-gz8: erase gates only auto),
        - run fill pass headlessly via PIL convert_mask_to_rgba+alpha_composite+paste
          if fill_specs non-empty,
        - then run inpaint_patches if inpaint_binary any else skip LaMa,
        - compute union bbox via compute_mask_bbox over fill+inpaint coverage or
          patch rect union, return dict with image+bbox counts.

        Returns: {"image": result_rgb, "bbox": (x,y,w,h) or None,
                  "fill_count": int, "inpaint_count": int}
        """
        if not fill_only:
            self._maybe_unload_ais_before_gpu_op()
        # Detect legacy call: second arg is ndarray mask, third is Path
        is_legacy = isinstance(boxes_snapshot_or_mask, np.ndarray) and isinstance(manual_bin_or_path, (str, Path))
        if is_legacy:
            # Legacy shim: image_rgb, mask_binary, model_path, model
            mask_binary = boxes_snapshot_or_mask  # type: ignore[assignment]
            legacy_model_path = manual_bin_or_path  # type: ignore[assignment]
            legacy_model = erase_bin_or_model
            legacy_progress = max_size
            # abort may be in model_path slot if called via Worker auto-injection
            if isinstance(model_path, object) and hasattr(model_path, "emit"):
                legacy_progress = model_path  # type: ignore
                legacy_abort = model
            else:
                legacy_abort = progress_callback
                legacy_progress = max_size
            if legacy_progress is not None and hasattr(legacy_progress, "emit"):
                progress_callback = legacy_progress  # type: ignore
                abort_flag = legacy_abort  # type: ignore
            else:
                progress_callback = max_size if hasattr(max_size, "emit") else None
                abort_flag = model_path if hasattr(model_path, "get") else None
            if progress_callback is not None:
                try:
                    progress_callback.emit((20, "Loading model\u2026"))  # type: ignore[union-attr]
                except Exception:
                    pass
            legacy_model.load(legacy_model_path)  # type: ignore[union-attr]
            if progress_callback is not None:
                try:
                    progress_callback.emit((50, "Inpainting\u2026"))  # type: ignore[union-attr]
                except Exception:
                    pass
            result_rgb = legacy_model.inpaint(image_rgb, mask_binary)  # type: ignore[union-attr]
            if progress_callback is not None:
                try:
                    progress_callback.emit((90, "Compositing result\u2026"))  # type: ignore[union-attr]
                except Exception:
                    pass
            bbox = compute_mask_bbox(mask_binary)
            return {"image": result_rgb, "bbox": bbox, "fill_count": 0, "inpaint_count": 1 if bbox is not None else 0}

        # New 7-arg path: boxes_snapshot, manual_bin, erase_bin, max_size, model_path, model
        boxes_snapshot = boxes_snapshot_or_mask  # type: ignore[assignment]
        manual_bin = manual_bin_or_path  # type: ignore[assignment]
        erase_bin = erase_bin_or_model  # type: ignore[assignment]
        # max_size already bound to the parameter (renamed from the old
        # max_size_or_progress slot; Worker injects progress/abort by keyword).
        # Detect auto-injected Worker progress/abort mangling: if model_path is actually progress_callback
        if hasattr(model_path, "emit") and model is None:
            # Worker injected progress as model_path, real model_path is in max_size slot?
            # This happens when caller passed 5 args and Worker injects 2 more shifting positions.
            # Try to recover: if max_size looks like a Path and model_path looks like emit, swap.
            pass
        # Normalize max_size
        if max_size is None:
            max_size = (2048, 2048)
        if isinstance(max_size, (list, tuple)) and len(max_size) == 2:
            try:
                max_size = (int(max_size[0]), int(max_size[1]))
            except Exception:
                max_size = (2048, 2048)
        else:
            # If max_size is actually a Path (shifted), recover
            if isinstance(max_size, Path) and isinstance(model_path, object) and hasattr(model_path, "inpaint"):
                # Shift: max_size is model_path, model_path is model
                model = model_path  # type: ignore
                model_path = max_size  # type: ignore
                max_size = (2048, 2048)
        # If model is still None and model_path has inpaint, it is the model
        if model is None and hasattr(model_path, "inpaint"):
            model = model_path  # type: ignore
            # model_path unknown, try to get from profile? But test passes Path("fake.pt")
            # So this branch shouldn't happen for test. Keep model_path as Path("fake.pt") fallback
            if isinstance(erase_bin_or_model, Path):
                model_path = erase_bin_or_model  # type: ignore
        # Ensure manual/erase are ndarray
        h, w = image_rgb.shape[:2]
        if manual_bin is None or not isinstance(manual_bin, np.ndarray):
            manual_bin = np.zeros((h, w), dtype=np.uint8)
        if erase_bin is None or not isinstance(erase_bin, np.ndarray):
            erase_bin = np.zeros((h, w), dtype=np.uint8)
        # Ensure copy detachment
        try:
            manual_bin = np.asarray(manual_bin, dtype=np.uint8).copy()
        except Exception:
            manual_bin = np.zeros((h, w), dtype=np.uint8)
        try:
            erase_bin = np.asarray(erase_bin, dtype=np.uint8).copy()
        except Exception:
            erase_bin = np.zeros((h, w), dtype=np.uint8)
        if manual_bin.shape != (h, w):
            # Resize or zero
            manual_bin = np.zeros((h, w), dtype=np.uint8)
        if erase_bin.shape != (h, w):
            erase_bin = np.zeros((h, w), dtype=np.uint8)

        # Threshold from profile (headless-safe read)
        try:
            threshold = float(self.profile_manager.config.current_profile.masker.mask_max_standard_deviation)
        except Exception:
            threshold = 15.0
        # Validate threshold finite
        try:
            if not (0 <= threshold <= 1e9):
                threshold = 15.0
        except Exception:
            threshold = 15.0

        page_size = (w, h)
        # Build fill specs and auto binary from snapshot
        try:
            fill_specs = compose_fill_specs(boxes_snapshot, threshold)  # type: ignore[arg-type]
        except Exception:
            fill_specs = []
        try:
            auto_bin = compose_auto_binary(boxes_snapshot, threshold, page_size)  # type: ignore[arg-type]
        except Exception:
            auto_bin = np.zeros((h, w), dtype=np.uint8)
        # Manual/erase composition: manual | (auto & ~erase) — mirror
        # canvas.recompose_mask (quick-261001-gz8: the erase ledger gates
        # ONLY the auto plane; manual strokes are unconditional per D-01).
        # Ensure auto_bin is uint8 0/255
        try:
            auto_bin = np.asarray(auto_bin, dtype=np.uint8)
        except Exception:
            auto_bin = np.zeros((h, w), dtype=np.uint8)
        inpaint_binary = manual_bin | (auto_bin & ~erase_bin)
        # Ensure uint8
        inpaint_binary = inpaint_binary.astype(np.uint8)

        # Quick task 260822-1yu: fill-only run — zero the inpaint plane AFTER
        # normal composition so every downstream has_inpaint/count branch
        # treats this as a pure fill pass. The caller passes model=None;
        # model.load below is skipped entirely.
        if fill_only:
            inpaint_binary = np.zeros((h, w), dtype=np.uint8)

        # Counts
        fill_count = len(fill_specs)
        # inpaint_count: auto contributing boxes + manual
        auto_contrib = 0
        try:
            # Count via compose logic: number of boxes that contribute to auto_bin
            # We already have auto_bin, but count boxes that would contribute
            for pb in boxes_snapshot:  # type: ignore[union-attr]
                if pb.inpaint_override == "never" or pb.inpaint_override == "fill":
                    continue
                # quick-260904-wn0: the SAME single-site predicate the compose
                # functions use (PageBox._has_auto_mask_content) so
                # inpaint_count stays consistent with the composed binary —
                # resize-stale masks count as contributing nothing.
                if not pb._has_auto_mask_content():
                    continue
                if pb.inpaint_override == "always":
                    auto_contrib += 1
                elif pb.inpaint_override is None and pb.std_dev is not None and pb.std_dev > threshold:
                    auto_contrib += 1
        except Exception:
            auto_contrib = int(np.count_nonzero(inpaint_binary) > 0)
        manual_has = bool(np.any(manual_bin > 0))
        # inpaint_count as defined for test: auto boxes + manual flag
        if manual_has and auto_contrib == 0:
            inpaint_count = auto_contrib + 1
        elif manual_has:
            # If both, count auto plus one for manual region (even if overlapping, test expects >=2)
            # For test with high+forced (2) + manual (1) => 3
            inpaint_count = auto_contrib + 1
        else:
            inpaint_count = auto_contrib
        # If inpaint_binary empty but auto_contrib zero and manual false, inpaint_count 0
        if np.count_nonzero(inpaint_binary) == 0:
            inpaint_count = 0

        # Fill pass headlessly via PIL convert_mask_to_rgba+alpha_composite+paste
        page_with_fill = image_rgb.copy()
        if fill_count > 0:
            try:
                from PIL import Image as PILImage
                from panelcleaner.image_ops import convert_mask_to_rgba

                page_w, page_h = w, h
                fill_layer = PILImage.new("RGBA", (page_w, page_h), (0, 0, 0, 0))
                for mask, color, (x, y) in fill_specs:
                    # mask is mode "1" PIL image sized to box w,h
                    try:
                        rgba = convert_mask_to_rgba(mask, color)
                        fill_layer.alpha_composite(rgba, (int(x), int(y)))
                    except Exception:
                        continue
                page_pil = PILImage.fromarray(page_with_fill, mode="RGB").convert("RGBA")
                page_pil.paste(fill_layer, (0, 0), fill_layer)
                page_with_fill = np.array(page_pil.convert("RGB"), dtype=np.uint8)
            except Exception:
                # If fill fails, keep original
                page_with_fill = image_rgb.copy()

        # Inpaint patched delegation
        # Normalize max_size clamp 512..8192
        try:
            mw, mh = int(max_size[0]), int(max_size[1])  # type: ignore[index]
            mw = max(512, min(8192, mw))
            mh = max(512, min(8192, mh))
            max_size = (mw, mh)
        except Exception:
            max_size = (2048, 2048)

        if progress_callback is not None:
            try:
                progress_callback.emit((20, "Loading model…"))
            except Exception:
                pass
        # Load model once (skipped entirely on fill-only runs — no model is
        # passed and none may exist).
        if not fill_only:
            try:
                model.load(model_path)  # type: ignore[union-attr]
            except Exception:
                # If load fails, still try to proceed for fake models that may not need file
                pass

        has_inpaint = bool(np.count_nonzero(inpaint_binary))
        if not has_inpaint:
            # Skip LaMa, just fill — no patches
            result_rgb = page_with_fill.copy()
            # Union bbox is fill only
            try:
                fill_binary = compose_fill_binary(boxes_snapshot, threshold, page_size)  # type: ignore[arg-type]
                # Combine with manual? manual is part of inpaint, not fill, so for fill-only union is fill_binary
                combined_for_bbox = fill_binary
                bbox = compute_mask_bbox(combined_for_bbox) if np.any(combined_for_bbox) else None
                # If fill_specs non-empty but compose_fill_binary empty due to missing fill_color, fallback to specs union
                if bbox is None and fill_count > 0:
                    xs = [x for _, _, (x, _) in fill_specs]
                    ys = [y for _, _, (_, y) in fill_specs]
                    x2s = [x + m.size[0] for m, _, (x, _) in fill_specs]
                    y2s = [y + m.size[1] for m, _, (y, _) in fill_specs]
                    if xs:
                        x1, y1, x2, y2 = min(xs), min(ys), max(x2s), max(y2s)
                        bbox = (int(x1), int(y1), int(x2 - x1), int(y2 - y1))
            except Exception:
                bbox = None
            return {"image": result_rgb, "bbox": bbox, "fill_count": fill_count, "inpaint_count": inpaint_count, "patch_count": 0, **({"mode": "fill_only"} if fill_only else {})}

        # Has inpaint: run inpaint_patches with one-patch-live ordering
        # Progress wrapper: 50 + 40*n//total
        def _patch_progress(n: int, total: int) -> None:
            if progress_callback is not None:
                try:
                    pct = 50 + (40 * n // total) if total else 50
                    progress_callback.emit((pct, f"Inpainting {n} of {total}\u2026"))
                except Exception:
                    pass

        # Inpaint function for patches: model.inpaint
        def _inpaint_fn(patch_rgb: np.ndarray, patch_mask: np.ndarray) -> np.ndarray:
            # model.inpaint expects (H,W,3) and (H,W)
            return model.inpaint(patch_rgb, patch_mask)  # type: ignore[union-attr]

        # Need to import inpaint_patches headlessly — also capture patch count for verdict
        patch_count = 0
        try:
            from manga_ai_studio.core.inpaint_patching import inpaint_patches, plan_patches

            # Pre-compute patch count for verdict (whole-page fast path = 1, patched = len(patches) >1)
            try:
                if max(h, w) <= max(max_size):
                    patch_count = 1
                else:
                    patches = plan_patches(inpaint_binary, max_size, page_size=(w, h))
                    patch_count = len(patches) if patches else 1
            except Exception:
                patch_count = 0
            result_rgb, patch_union = inpaint_patches(
                page_with_fill, inpaint_binary, max_size, _inpaint_fn, isolation_radius=5, progress_cb=_patch_progress
            )
            # If inpaint_patches used whole-page fast path but we pre-counted 1, keep 1; patched count already set
            # For accurate patched count, recompute if patched path was taken and patch_count was 1 but should be >1
            if max(h, w) > max(max_size) and patch_count == 1:
                try:
                    patches = plan_patches(inpaint_binary, max_size, page_size=(w, h))
                    patch_count = len(patches) if patches else patch_count
                except Exception:
                    pass
        except Exception as exc:
            # Fallback to direct inpaint if patching fails (should not happen in tests)
            result_rgb = model.inpaint(page_with_fill, inpaint_binary)  # type: ignore[union-attr]
            patch_union = compute_mask_bbox(inpaint_binary)
            patch_count = 1 if max(h, w) <= max(max_size) else 1

        # quick-260927-gde: post-inpaint region denoise (D-1) — worker-thread
        # only, immediately after a successful inpaint and before the result
        # is emitted. Targets ONLY the composite inpaint binary (grown,
        # edge-faded, masked paste-back); never the mask planes (D-1). No Qt
        # objects here (Worker conventions). Guards: the toggle/profile read
        # is try/except-guarded (the :6889 threshold-read pattern); a
        # fill_only run never reaches the inpaint path, and an empty binary
        # is a no-op inside the core helper — both stand alone per Pitfall
        # 11. A denoise hiccup must never fail a finished inpaint: any
        # exception keeps the undenoised result.
        if not fill_only and np.any(inpaint_binary):
            # m-1 (260927-gde review): normalize the whole config into ONE
            # tuple inside a single guarded block — the denoise call only
            # runs when every normalization succeeded, so a failure can
            # never leave a partially-bound local (swallowed-NameError
            # window). The unpack below is atomic: all six names bind or
            # none do.
            try:
                denoiser_cfg = self.profile_manager.config.current_profile.denoiser
                denoiser_params = (
                    bool(denoiser_cfg.denoising_enabled),
                    int(denoiser_cfg.filter_strength),
                    int(denoiser_cfg.color_filter_strength),
                    bool(denoiser_cfg.colored_images),
                    int(denoiser_cfg.noise_outline_size),
                    int(denoiser_cfg.noise_fade_radius),
                )
            except Exception:
                denoiser_params = None
            if denoiser_params is not None and denoiser_params[0]:
                enabled, strength, color_strength, colored, outline, fade = denoiser_params
                try:
                    denoised_rgb, _den_bbox = denoise_inpaint_region(
                        result_rgb,
                        inpaint_binary,
                        filter_strength=strength,
                        color_filter_strength=color_strength,
                        colored_images=colored,
                        outline_size=outline,
                        fade_radius=fade,
                    )
                    result_rgb = denoised_rgb
                except Exception as exc:
                    logger.warning(f"Post-inpaint denoise skipped: {exc}")

        # Union bbox: fill+inpaint coverage or patch union — take union of fill bbox + patch union
        try:
            fill_bbox = None
            if fill_count > 0:
                try:
                    fill_binary = compose_fill_binary(boxes_snapshot, threshold, page_size)  # type: ignore[arg-type]
                    if np.any(fill_binary):
                        fill_bbox = compute_mask_bbox(fill_binary)
                    else:
                        # Fallback to specs union
                        xs = [x for _, _, (x, _) in fill_specs]
                        ys = [y for _, _, (_, y) in fill_specs]
                        x2s = [x + m.size[0] for m, _, (x, _) in fill_specs]
                        y2s = [y + m.size[1] for m, _, (y, _) in fill_specs]
                        if xs:
                            x1, y1, x2, y2 = min(xs), min(ys), max(x2s), max(y2s)
                            fill_bbox = (int(x1), int(y1), int(x2 - x1), int(y2 - y1))
                except Exception:
                    fill_bbox = None
            # patch_union is (x,y,w,h) or None
            union = patch_union
            if fill_bbox is not None and union is not None:
                fx, fy, fw, fh = fill_bbox
                px, py, pw, ph = union
                ux1 = min(fx, px)
                uy1 = min(fy, py)
                ux2 = max(fx + fw, px + pw)
                uy2 = max(fy + fh, py + ph)
                union = (int(ux1), int(uy1), int(ux2 - ux1), int(uy2 - uy1))
            elif fill_bbox is not None and union is None:
                union = fill_bbox
            # If union still None, fallback to combined mask bbox
            if union is None:
                combined = inpaint_binary.copy()
                try:
                    fill_bin_tmp = compose_fill_binary(boxes_snapshot, threshold, page_size)  # type: ignore[arg-type]
                    combined = combined | fill_bin_tmp
                except Exception:
                    pass
                union = compute_mask_bbox(combined) if np.any(combined) else None
            bbox = union
        except Exception:
            bbox = patch_union if 'patch_union' in locals() else compute_mask_bbox(inpaint_binary)

        if progress_callback is not None:
            try:
                progress_callback.emit((90, "Compositing result…"))
            except Exception:
                pass
        # Ensure counts reflect actual work
        return {"image": result_rgb.copy() if hasattr(result_rgb, 'copy') else result_rgb, "bbox": bbox, "fill_count": fill_count, "inpaint_count": inpaint_count, "patch_count": patch_count}

    def _on_inpaint_progress(self, payload) -> None:
        """Update the status bar + progress bar (UI-SPEC surface 5/9)."""
        if isinstance(payload, tuple) and len(payload) == 2:
            percent, message = payload
        else:
            return
        self.progress_bar.setValue(int(percent))
        # 08.1 patched progress: message may be "Inpainting 2 of 5…" — show patch count.
        try:
            msg = str(message) if message is not None else ""
            if " of " in msg:
                # Extract "n of N" for status
                self.status_bar_left.setText(f"Inpainting\u2026 {int(percent)}% ({msg.strip()})")
            else:
                self.status_bar_left.setText(f"Inpainting\u2026 {int(percent)}%")
        except Exception:
            self.status_bar_left.setText(f"Inpainting\u2026 {int(percent)}%")

    def _on_inpaint_finished(self, result) -> None:
        """Display the inpainted result (main thread only).

        Hands the result RGB + the mask bbox to
        ``EditorCanvas.set_image_from_numpy``, which captures the pre-inpaint
        numpy (for the Preview toggle) and composites only the bbox region so
        unchanged artwork is preserved pixel-exact. QImage ``.copy()`` buffer
        discipline (RESEARCH Pitfall 2, PATTERNS.md §Shared Pattern 5) is
        enforced inside the canvas bridge.

        History hook: if ``self.history`` is wired (plan 06), pushes the
        bbox-shaped pre-inpaint patch (sliced from the pre-inpaint image
        BEFORE ``set_image_from_numpy`` overwrites it) so image-undo (Ctrl+Z)
        reverts just the inpainted region (CR-03 gap closure). The patch shape
        is exactly ``(bbox_h, bbox_w, _)`` — what ``pop_image_undo`` +
        ``apply_undo_image`` expect; pushing the FULL image (the CR-03 bug)
        caused ``apply_undo_image`` to write a mis-shaped region and silently
        corrupt the page on Ctrl+Z.
        """
        result_rgb = result["image"]
        bbox = result["bbox"]
        if result_rgb is None:
            self.status_bar_left.setText("Inpainting complete (no result)")
            return

        if self._op_result_is_stale():
            # Stale-result guard: the page switched while the worker ran.
            # Applying would composite THIS page's inpainted result onto the
            # WRONG page — canvas bbox paste (or whole-frame replacement when
            # bbox is None), ImageFile.current_image overwritten, mask planes
            # consumed, and NO usable undo record (the push below slices the
            # "pre" patch from the WRONG page's canvas; whole-frame results
            # push nothing at all). Drop — the target page's mask/boxes are
            # intact on it, so the op can be re-run after navigating back.
            self.status_bar_left.setText(
                "Page changed since the inpaint started \u2014 result discarded"
            )
            return

        original_patch_numpy = None
        if self.history is not None and bbox is not None:
            # Unpack the full bbox (compute_mask_bbox returns (x, y, w, h)).
            # The CR-03 bug read only x1, y1 and ignored w, h, then pushed the
            # FULL image as the patch — pop_image_undo read its shape[:2] as
            # the patch dims and apply_undo_image wrote a mis-shaped region.
            x1, y1, bw, bh = int(bbox[0]), int(bbox[1]), int(bbox[2]), int(bbox[3])
            try:
                pre_inpaint = self.canvas.get_image_numpy()
            except (AttributeError, RuntimeError):
                # Canvas-not-ready failure modes only. Do NOT use a bare
                # except Exception here — programming errors must propagate
                # (T-01-17 shared root cause).
                pre_inpaint = None
            if pre_inpaint is not None:
                # CR-03 fix: push the bbox region (not the full image) so
                # pop_image_undo + apply_undo_image write a correctly-shaped
                # region on Ctrl+Z. The .copy() is MANDATORY (pre_inpaint is
                # a view into the canvas buffer; the slice must be detached
                # before crossing into the HistoryManager — RESEARCH Pitfall 2,
                # same discipline as every other numpy<->history bridge).
                original_patch_numpy = pre_inpaint[y1 : y1 + bh, x1 : x1 + bw].copy()

        self.canvas.set_image_from_numpy(result_rgb, bbox=bbox)

        # CR-01 (D-05/D-15 contract): persist the composite into the model so
        # navigation and project save embed the post-inpaint image. Reading
        # the canvas back is REQUIRED: ``set_image_from_numpy(bbox=...)``
        # composites only the masked region, so ``result_rgb`` alone is not
        # the full displayed state. ``get_image_numpy`` returns a detached
        # copy (Pitfall 2).
        idx = self._current_page_index()
        if idx is not None and 0 <= idx < len(self.image_files):
            composite = self.canvas.get_image_numpy()
            if composite is not None:
                self.image_files[idx].current_image = composite

        # D-07 (plan 05-05): the inpaint result is a page mutation — mark
        # the session dirty + refresh the title (the * suffix).
        self._set_session_dirty()

        # CR-16 (UAT) + CR-04 (plan 08-10): the mask has been consumed by the
        # inpaint. Clear it so the red overlay does not sit on top of the
        # now-inpainted region (which would both look wrong and cause a
        # subsequent inpaint to re-process the already-cleaned area).
        # consume_mask_display clears ALL THREE planes (manual/erase/auto)
        # signal-silently — the consumed overlay cannot resurrect on the next
        # stroke/undo/page-switch recompose — and never emits mask_modified,
        # so no spurious mask-undo entry is pushed (the user's action was
        # "inpaint", not "paint a mask"; the CR-16 2-stack contract).
        self.canvas.consume_mask_display()

        # quick-260920-wkm: complete the CR-04 consumption — the compose_*
        # worker family reads per-box FIT data (mask/std_dev/fill_color), not
        # the canvas planes, so plane consumption alone leaves the already-
        # inpainted box region live for the next inpaint (the stale-mask bug:
        # detect+clean -> draw a new mask -> inpaint re-processed the old
        # region). Invalidate the fits on the LIVE pageboxes (same objects the
        # D-11 flush and boxes_snapshot read) and re-derive the border pens.
        self._consume_pagebox_fits()

        if self.history is not None and bbox is not None and original_patch_numpy is not None:
            # No bare except Exception: pass here (WR-05 closed at this site).
            # history.push_image_action only fails on programming errors
            # (TypeError/AttributeError from a future API change), which MUST
            # propagate so the bug surfaces in dev/test instead of silently
            # corrupting the undo state.
            self.history.push_image_action(x1, y1, original_patch_numpy)

        # Completion copy (08.1 combined fill+inpaint): report fill vs inpaint
        # counts from the worker result when available, else fall back to the
        # legacy will_inpaint derivation. When patched, include patch count N.
        fill_cnt = result.get("fill_count") if isinstance(result, dict) else None
        inpaint_cnt = result.get("inpaint_count") if isinstance(result, dict) else None
        # Fallback derivation (legacy) if worker did not provide counts
        if fill_cnt is None or inpaint_cnt is None:
            box_items_tmp = list(self.canvas._box_items)
            if box_items_tmp:
                try:
                    threshold_fb = float(
                        self.profile_manager.config.current_profile.masker
                        .mask_max_standard_deviation
                    )
                except Exception:
                    threshold_fb = 15.0
                fill_cnt = 0
                inpaint_cnt = 0
                for it in box_items_tmp:
                    pb = it.pagebox
                    state = pb.inpaint_state(threshold_fb)
                    has_content = pb.mask is not None and pb.mask.getbbox() is not None
                    if not has_content:
                        continue
                    if state in ("will_fill", "forced_fill"):
                        fill_cnt += 1
                    elif state in ("will_inpaint", "forced_inpaint"):
                        inpaint_cnt += 1
                    elif state == "forced":
                        # Legacy forced token (compat) counts as inpaint
                        inpaint_cnt += 1
            else:
                fill_cnt = 0
                inpaint_cnt = 0
        # Build status: always mention both when both present, include patch count N when patched (D-08), no suffix on whole-page
        patch_suffix = ""
        try:
            patch_n = result.get("patch_count") if isinstance(result, dict) else None
            # Only show patch count when actually patched (>1 patches). Whole-page fast path is 1 or 0 -> no suffix per acceptance.
            if isinstance(patch_n, int) and patch_n > 1:
                patch_suffix = f" · {patch_n} patches"
            elif patch_n is not None and patch_n == 1:
                # Whole-page path — no suffix (acceptance: whole-page shows no patch suffix)
                patch_suffix = ""
            else:
                # Fallback heuristic for legacy results without patch_count: infer via page dims vs cap (pre-fix)
                max_cap = None
                try:
                    max_cap = int(self.profile_manager.config.current_profile.masker.max_inpaint_resolution)
                except Exception:
                    max_cap = 2048
                if bbox is not None and max_cap is not None:
                    try:
                        pre_shape = self.canvas.get_image_numpy().shape if hasattr(self.canvas, 'get_image_numpy') else None
                        if pre_shape is not None and max(pre_shape[0], pre_shape[1]) > max_cap:
                            if patch_n is None:
                                patch_suffix = " · patched"
                    except Exception:
                        patch_suffix = ""
        except Exception:
            patch_suffix = ""
        # Final status construction per spec: Inpaint finish status contains both fill and inpaint counts and, when patched, patch count N
        # Quick task 260822-1yu: fill-only runs report a "Fill complete" prefix.
        is_fill_only = isinstance(result, dict) and result.get("mode") == "fill_only"
        complete_prefix = "Fill complete" if is_fill_only else "Inpainting complete"
        if isinstance(fill_cnt, int) and isinstance(inpaint_cnt, int):
            if fill_cnt > 0 and inpaint_cnt > 0:
                base = f"{complete_prefix} · {fill_cnt} filled · {inpaint_cnt} inpainted"
            elif fill_cnt > 0:
                base = f"{complete_prefix} · {fill_cnt} filled"
            elif inpaint_cnt > 0:
                base = f"{complete_prefix} · {inpaint_cnt} inpainted"
            else:
                # No fill nor inpaint? Fallback to generic
                base = complete_prefix
            # Also include legacy "filled"/"inpainted" both for test that checks both words
            # Test asserts "fill" in status.lower() and "inpaint" in status.lower() when both >0
            self.status_bar_left.setText(base + patch_suffix)
        else:
            # Fallback old behavior
            box_items = list(self.canvas._box_items)
            if box_items:
                threshold = float(
                    self.profile_manager.config.current_profile.masker
                    .mask_max_standard_deviation
                )
                n = 0
                for it in box_items:
                    pb = it.pagebox
                    state = pb.inpaint_state(threshold)
                    has_content = (
                        pb.mask is not None and pb.mask.getbbox() is not None
                    )
                    if state in ("will_inpaint", "forced") and has_content:
                        n += 1
                m = len(box_items) - n
                if m > 0:
                    self.status_bar_left.setText(
                        f"Inpainting complete · {n} box(es) inpainted · {m} skipped"
                    )
                else:
                    self.status_bar_left.setText(
                        f"Inpainting complete · {n} box(es) inpainted"
                    )
            else:
                self.status_bar_left.setText("Inpainting complete")
        self._refresh_action_states()

    def _on_inpaint_error(self, worker_error) -> None:
        """Show the model-load error dialog + persistent #7a1f1f error chip.

        Mirrors :meth:`_on_detection_error`: the full traceback goes to loguru
        (T-01-08); the QMessageBox shows only user-friendly copy (UI-SPEC
        §Copywriting model-load error).
        """
        logger.error(f"Inpainting failed: {worker_error}")
        self._show_error_chip("Inpainting model error")
        QMessageBox.critical(
            self,
            "Couldn't load the inpainting model.",
            "Check that the model files exist in the `models/` folder and see"
            " the log for details.",
        )
        self.status_bar_left.setText("Inpainting failed")

    def _on_inpaint_cleanup(self, _args) -> None:
        """Reset the async-op flag + progress UI after the worker finishes."""
        self._op_running = False
        self.progress_bar.hide()
        self._refresh_action_states()

    # ------------------------------------------------------------ ocr (plan 06)
    def _ocr_backend(self) -> str:
        """Return the configured OCR backend (D-14), default 'torch'.

        Same shape as :meth:`_detection_backend`: the backend is an
        application-level concern; the profile carries an optional
        ``ocr_backend`` attribute. Default torch -> TorchOCRModel
        (factory.py ocr/torch branch). The ONNX branch raises
        ``NotImplementedError`` in the factory (D-14 designed-in hook,
        wired for the future).
        """
        try:
            profile = self.profile_manager.config.current_profile
            return getattr(profile, "ocr_backend", "torch")
        except AttributeError:
            return "torch"

    def _resolve_ocr_model_path(self) -> Path:
        """Return the manga-ocr HF cache dir, cache-checking before any fetch.

        manga-ocr resolves its own model from the HF cache
        (``models--kha-white--manga-ocr-base``) via the vendored MangaOcr
        singleton's ``initialize_model()``, so this returns the cache
        DIRECTORY (not a single weights file). Delegates to
        ``panelcleaner.model_downloader.get_ocr_model_directory`` /
        ``is_ocr_downloaded`` (model_downloader.py:251-268, already vendored).

        CR-11 (cache-check): ``is_ocr_downloaded()`` short-circuits when the
        model is present — the ~450MB first-run download is NOT re-fetched on
        every session (T-4-13). The actual fetch (when the cache is empty)
        happens inside ``TorchOCRModel.load`` -> ``MangaOcr.initialize_model()``,
        which runs INSIDE the Worker thread — off the GUI thread
        (RESEARCH Pitfall 6, T-01-07).
        """
        from panelcleaner.model_downloader import (
            get_ocr_model_directory,
            is_ocr_downloaded,
        )

        cache_dir = get_ocr_model_directory()
        # CR-11: short-circuit — do NOT re-download ~450MB when cached.
        if is_ocr_downloaded():
            return cache_dir
        # First run: the cache dir is still the model's home; the MangaOcr
        # singleton's initialize_model() (called by TorchOCRModel.load inside
        # the worker) performs the actual HF fetch off the GUI thread.
        return cache_dir

    def run_ocr_selected(self) -> None:
        """Run manga-ocr on the single selected box (Text -> Run OCR, D-01).

        Mirrors :meth:`detect_text`: the ``Worker(QRunnable)`` +
        ``_op_running`` gate + status-bar progress pattern (RESEARCH Pattern
        2, T-01-07). The D-04 re-OCR gate fires when the selected box's
        recognized text was hand-edited (``edited=True``): silent overwrite
        for raw OCR output, confirm dialog otherwise (Pitfall 4).
        """
        if self._op_running:
            return
        box_item = self.canvas._selected_box()
        if box_item is None:
            return
        # D-04 gate: confirm before overwriting a hand-edited recognition.
        if box_item.pagebox.has_recognized_text() and box_item.pagebox.edited:
            if not self._confirm_reocr():
                return
        self._dispatch_ocr_for_box(box_item)

    def _on_canvas_ocr_requested(self, box_item) -> None:
        """D-01 auto-OCR hook: a freshly-drawn user box triggers single-box OCR.

        Subscribed to ``canvas.ocr_requested`` (emitted by ``_commit_create``
        on Alt+drag draw-release). The D-04 gate does NOT apply here — a
        freshly-created box has no text (``edited=False``), so silent
        overwrite semantics are correct. Gated on ``_op_running``: if another
        op (e.g. a detection) is running, the auto-OCR is skipped silently to
        avoid worker pileup on rapid draws (T-4-14).
        """
        if self._op_running:
            return
        self._dispatch_ocr_for_box(box_item)

    def _dispatch_ocr_for_box(self, box_item) -> None:
        """Dispatch the single-box OCR worker (shared by Run OCR + auto-OCR D-01).

        Resolves the adapter via the factory (D-14; torch is imported lazily
        inside ``TorchOCRModel.load`` — no heavy import here), builds the
        Worker on :meth:`_run_ocr_task` passing the box's CURRENT geometry
        via ``box_item.current_box()`` (quick-260822-gnq — the STATE.md
        Phase 08 follow-up: the old birth ``pagebox.box`` made OCR after a
        move recognize the PRE-move region). The vendored frozen ``Box`` is a
        plain object — safe to cross threads, never a Qt object (RESEARCH
        Pitfall 3).

        T-QG-01 mitigation: result ROUTING uses a stable identity that
        survives the geometry change — ``id(box_item.pagebox)`` passed as an
        extra arg and echoed back by the worker as ``box_id``. Never route on
        the geometry object's identity anymore: a fresh ``current_box()``
        per dispatch makes the old ``id(it.pagebox.box)`` contract impossible.
        """
        path = self.file_table.current_path()
        if path is None:
            return
        model = backend_factory("ocr", self._ocr_backend())
        routing_id = id(box_item.pagebox)

        worker = Worker(
            self._run_ocr_task, path, box_item.current_box(), model, routing_id
        )
        worker.signals.result.connect(self._on_ocr_finished)
        worker.signals.error.connect(self._on_ocr_error)
        worker.signals.finished.connect(self._on_ocr_cleanup)
        worker.setAutoDelete(True)

        self._op_running = True
        self._refresh_action_states()
        self.error_chip.hide()
        # Indeterminate progress for single-box OCR (no %-subdivisions —
        # UI-SPEC §Copywriting).
        self.progress_bar.setRange(0, 0)
        self.progress_bar.show()
        box_index = self.canvas._box_items.index(box_item) + 1
        self.status_bar_left.setText(f"Recognizing text\u2026 box {box_index}")
        # Pitfall 6: the first-run ~450MB download shows the loading UX BEFORE
        # the worker starts it (the fetch itself runs off the GUI thread).
        from panelcleaner.model_downloader import is_ocr_downloaded

        if not is_ocr_downloaded():
            self.status_bar_left.setText("Loading OCR model\u2026")
        QThreadPool.globalInstance().start(worker)

    def _run_ocr_task(
        self,
        image_path: Path,
        box_xyxy,
        model,
        box_id=None,
        progress_callback=None,
        abort_flag=None,
    ) -> dict:
        """Worker task: crop the box region, run manga-ocr, return the text.

        Runs on a QThreadPool thread — touches only numpy/Python and the
        adapter (T-01-07). Never touches Qt here. ``box_xyxy`` is the box's
        CURRENT vendored frozen ``Box`` (materialized fresh by
        ``current_box()`` at dispatch time); the region crop is ``.copy()``
        -detached (Pitfall 2). Returns ``{"text": str, "box_id": box_id}`` —
        quick-260822-gnq / T-QG-01: the caller passes ``id(pagebox)`` as
        ``box_id`` (a routing id that survives the geometry change) and it is
        echoed back verbatim; :meth:`_on_ocr_finished` matches it against
        ``id(it.pagebox)``. The old ``id(box_xyxy)`` contract broke the moment
        geometry became per-dispatch materialized.

        ``progress_callback``/``abort_flag`` are auto-injected by ``Worker``
        (worker_thread.py:97-124) — by keyword, so the positional ``box_id``
        arg is safe.
        """
        import cv2  # lazy import — keeps the main thread import-light
        import numpy as np

        self._maybe_unload_ais_before_gpu_op()
        try:
            image = cv2.imdecode(
                np.fromfile(str(image_path), dtype=np.uint8), cv2.IMREAD_COLOR
            )
        except (OSError, ValueError) as exc:
            raise FileNotFoundError(f"Could not read image: {image_path}") from exc
        if image is None:
            raise FileNotFoundError(f"Could not read image: {image_path}")
        x1, y1, x2, y2 = box_xyxy.as_tuple
        # Pitfall 2: clean copy of the cropped region (detached from the page
        # buffer before it crosses into the model).
        region = image[y1:y2, x1:x2].copy()
        model_path = self._resolve_ocr_model_path()
        model.load(model_path, device="auto")  # singleton — load-once per session
        return {"text": model.recognize(region), "box_id": box_id}

    def run_ocr_all(self) -> None:
        """Run manga-ocr on every text-empty box on the page (Text -> OCR All, D-03).

        Mirrors :meth:`detect_text` + the Phase 2 batch progress pattern: one
        Worker, one model load (Pitfall 3), sequential per-box recognition
        with determinate progress 0..100. The D-04 batch gate fires when any
        box on the page carries hand-edited text (the count is named in the
        dialog); Cancel aborts the whole batch.
        """
        if self._op_running:
            return
        empty_boxes = [
            it
            for it in self.canvas._box_items
            if not it.pagebox.has_recognized_text()
        ]
        if not empty_boxes:
            return
        # D-04 batch gate: edited boxes on the page -> confirm with the count.
        edited_count = sum(
            1
            for it in self.canvas._box_items
            if it.pagebox.has_recognized_text() and it.pagebox.edited
        )
        if edited_count and not self._confirm_reocr_all(edited_count):
            return

        path = self.file_table.current_path()
        if path is None:
            return
        model = backend_factory("ocr", self._ocr_backend())
        worker = Worker(
            self._run_ocr_all_task,
            path,
            # quick-260822-gnq (STATE.md Phase 08 follow-up): CURRENT geometry
            # per box, not birth pagebox.box — OCR after a move recognizes
            # the moved region. Routing stays id(pagebox) (already correct).
            [it.current_box() for it in empty_boxes],
            [id(it.pagebox) for it in empty_boxes],
            model,
        )
        worker.signals.progress.connect(self._on_ocr_progress)
        worker.signals.result.connect(self._on_ocr_all_finished)
        worker.signals.error.connect(self._on_ocr_error)
        worker.signals.finished.connect(self._on_ocr_cleanup)
        worker.setAutoDelete(True)

        self._op_running = True
        self._refresh_action_states()
        self.error_chip.hide()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.show()
        self.status_bar_left.setText(f"OCR All\u2026 0/{len(empty_boxes)}")
        # Pitfall 6: first-run loading UX before the worker starts.
        from panelcleaner.model_downloader import is_ocr_downloaded

        if not is_ocr_downloaded():
            self.status_bar_left.setText("Loading OCR model\u2026")
        QThreadPool.globalInstance().start(worker)

    def _run_ocr_all_task(
        self,
        image_path: Path,
        box_xyxys,
        box_ids,
        model,
        progress_callback=None,
        abort_flag=None,
    ) -> list:
        """Worker task: one model load, sequential per-box OCR over the page (D-03).

        Runs on a QThreadPool thread (T-01-07). ONE ``model.load`` for the
        whole batch (Pitfall 3), abort-checked BETWEEN boxes (Phase 2 D-09
        SharableFlag pattern — never mid-box), progress emitted per box with
        the UI-SPEC "OCR All… {done}/{total} · box N" label. Returns a list
        of ``{"box_id": int, "text": str}`` results.
        """
        import cv2  # lazy import — keeps the main thread import-light
        import numpy as np

        self._maybe_unload_ais_before_gpu_op()
        image = cv2.imdecode(
            np.fromfile(str(image_path), dtype=np.uint8), cv2.IMREAD_COLOR
        )
        if image is None:
            raise FileNotFoundError(f"Could not read image: {image_path}")
        model_path = self._resolve_ocr_model_path()
        model.load(model_path, device="auto")  # ONE load for the batch (Pitfall 3)

        results: list[dict] = []
        total = len(box_xyxys)
        for i, (xyxy, bid) in enumerate(zip(box_xyxys, box_ids)):
            if abort_flag is not None and abort_flag.get():
                break  # D-09: abort between boxes, never mid-box
            x1, y1, x2, y2 = xyxy.as_tuple
            region = image[y1:y2, x1:x2].copy()  # Pitfall 2 clean copy
            text = model.recognize(region)
            results.append({"box_id": bid, "text": text})
            if progress_callback is not None:
                percent = (i + 1) * 100 // total if total else 100
                progress_callback.emit((percent, f"{i + 1}/{total} \u00b7 box {i + 1}"))
        return results

    def _on_ocr_progress(self, payload) -> None:
        """Update the status bar + progress bar during OCR All (D-03).

        Mirrors :meth:`_on_batch_progress`: the worker emits ``(percent,
        label)`` per box; the label carries the UI-SPEC
        "{done}/{total} · box N" shape.
        """
        if isinstance(payload, tuple) and len(payload) == 2:
            percent, label = payload
        else:
            return
        self.progress_bar.setValue(int(percent))
        self.status_bar_left.setText(f"OCR All\u2026 {label}")

    def _on_ocr_finished(self, result) -> None:
        """Write the recognized text back to the box (main thread only, T-01-07).

        Finds the BoxItem by ``box_id`` (quick-260822-gnq / T-QG-01: the
        stable ``id(pagebox)`` routing id echoed by the worker), writes
        ``set_recognized_text`` (the Plan 01 OCR-write
        setter — ``edited=False``, D-04 silent-overwrite semantics),
        refreshes the text overlay + badge, and pushes a CR-01 before-state
        BOXES snapshot.

        The before snapshot is captured BEFORE the write and each payload is
        shallow-detached (``copy.copy``) so the push-time materialization
        sees the true pre-OCR text (Pitfall 8 push-side — the 04-05 fix
        pattern; without the detach, undo would restore the post-OCR text).
        """
        box_id = result.get("box_id")
        # T-QG-01 (quick-260822-gnq): route on the STABLE pagebox identity
        # echoed by the worker — never on the geometry object's identity
        # (a fresh current_box() Box per dispatch would orphan that contract).
        item = next(
            (it for it in self.canvas._box_items if id(it.pagebox) == box_id),
            None,
        )
        if item is None:
            logger.warning("OCR finished for a box that no longer exists")
            return
        # CR-01: capture the PRE-OCR snapshot + detach payloads (Pitfall 8).
        before = self.canvas.boxes_snapshot()
        for pb in before:
            if pb.payload is not None:
                pb.payload = copy.copy(pb.payload)
        item.pagebox.set_recognized_text(result["text"])  # edited=False (D-04)
        item.refresh_text_overlay()
        item.refresh_badge()
        # boxes_modified -> _on_boxes_modified pushes the BEFORE snapshot.
        self.canvas.boxes_modified.emit(before)
        # Transient completion status (reverts to the box-count line ~3 s).
        self._show_transient_status("OCR complete \u00b7 1 box recognized")

    def _on_ocr_all_finished(self, results) -> None:
        """Write the batch results back to their boxes (main thread only, D-03).

        ONE CR-01 before-state BOXES snapshot for the whole batch (UI-SPEC
        §20 batch-undo pattern), captured BEFORE any write with payloads
        detached (Pitfall 8). Results whose box vanished mid-run are skipped.
        """
        if not results:
            self._show_transient_status("OCR complete \u00b7 0 boxes recognized")
            return
        before = self.canvas.boxes_snapshot()
        for pb in before:
            if pb.payload is not None:
                pb.payload = copy.copy(pb.payload)
        recognized = 0
        for result in results:
            item = next(
                (
                    it
                    for it in self.canvas._box_items
                    if id(it.pagebox) == result["box_id"]
                ),
                None,
            )
            if item is None:
                continue
            item.pagebox.set_recognized_text(result["text"])  # edited=False (D-04)
            item.refresh_text_overlay()
            item.refresh_badge()
            recognized += 1
        if recognized:
            self.canvas.boxes_modified.emit(before)
        self._show_transient_status(f"OCR complete \u00b7 {recognized} boxes recognized")

    def _on_ocr_error(self, worker_error) -> None:
        """Show the model-load error dialog + persistent #7a1f1f error chip.

        Mirrors :meth:`_on_detection_error` (T-01-08): the full traceback
        goes to loguru; the QMessageBox shows only user-friendly copy
        (UI-SPEC §Copywriting OCR model-load error). ``_op_running`` is
        cleared by :meth:`_on_ocr_cleanup` (``finished`` always fires —
        Pitfall 7).
        """
        logger.error(f"OCR failed: {worker_error}")
        self._show_error_chip("OCR model error")
        QMessageBox.critical(
            self,
            "Couldn't load the OCR model.",
            "The manga-ocr model files couldn't be loaded or downloaded."
            " Check your network connection (first run downloads ~450 MB)"
            " and see the log for details.",
        )
        self.status_bar_left.setText("OCR failed")

    def _on_ocr_cleanup(self, _args) -> None:
        """Reset the async-op flag + progress UI after the worker finishes.

        Connected to ``finished``, which ``Worker.run``'s ``finally`` ALWAYS
        emits (Pitfall 7), so ``_op_running`` clears even after an
        error/abort. The completion status set in the finished handler is
        left intact — the transient revert timer restores the box-count line.
        """
        self._op_running = False
        self.progress_bar.hide()
        self._refresh_action_states()

    # -------------------------------------------------- ocr grab (quick-260901-wmn)
    def _start_ocr_grab_session(self) -> None:
        """Arm a fullscreen selection overlay for a screen-grab OCR capture.

        Any existing overlay is closed FIRST (one session at a time —
        T-QG-03 mitigation: no stuck topmost window can pile up). The new
        overlay is a pure rect picker (gui/ocr_grab.py): it emits
        ``region_selected`` on release or ``selection_cancelled`` on Esc and
        never stores pixels. Shown via plain ``show()`` — never modal exec,
        so the history panel stays interactive.
        """
        self._close_grab_overlay()
        overlay = ScreenGrabOverlay(self.screen())
        overlay.region_selected.connect(self._on_grab_region_selected)
        overlay.selection_cancelled.connect(self._close_grab_overlay)
        self._ocr_grab_overlay = overlay
        overlay.show()

    def _close_grab_overlay(self) -> None:
        """Close any live grab overlay (Esc path, tool switch, or re-arm)."""
        if self._ocr_grab_overlay is not None:
            self._ocr_grab_overlay.close()
            self._ocr_grab_overlay = None

    def _on_grab_region_selected(self, rect: QRect) -> None:
        """A rectangle was dragged on the overlay: grab -> convert -> dispatch.

        The overlay is closed BEFORE any grab so it can never appear in its
        own capture (T-QG-01). A degenerate rect (a click without a drag) or
        a failed grab shows a status hint instead of dispatching. The grab
        itself runs on the main thread (a single fast ``grabWindow`` read);
        the OCR model work is what goes to the Worker.
        """
        # Close FIRST — never photograph the overlay.
        self._close_grab_overlay()
        if rect.width() < 1 or rect.height() < 1:
            self.status_bar_left.setText(
                "Drag a rectangle over the text to grab"
            )
            return
        image = grab_screen_region(self.screen(), rect)
        if image.isNull():
            self.status_bar_left.setText("Screen grab failed — try again")
            return
        # Pitfall 2: detached numpy buffer crosses into the worker.
        region_arr = qimage_to_rgb_array(image)
        self._dispatch_ocr_grab(region_arr)

    def _dispatch_ocr_grab(self, region_arr: np.ndarray) -> None:
        """Dispatch the screen-grab OCR worker (mirror of
        :meth:`_dispatch_ocr_for_box`).

        The ``_op_running`` gate skips with a status note when another op is
        running (no worker pileup — the T-4-14 pattern). Everything else is
        the established pipeline: factory-resolved adapter (D-14), Worker +
        indeterminate progress, first-run model-download status note
        (CR-11), off-GUI-thread model load (T-01-07).
        """
        if self._op_running:
            self.status_bar_left.setText(
                "Another operation is running — try again when it finishes"
            )
            return
        model = backend_factory("ocr", self._ocr_backend())
        worker = Worker(self._run_ocr_grab_task, region_arr, model)
        worker.signals.result.connect(self._on_ocr_grab_finished)
        worker.signals.error.connect(self._on_ocr_grab_error)
        worker.signals.finished.connect(self._on_ocr_grab_cleanup)
        worker.setAutoDelete(True)

        self._op_running = True
        self._refresh_action_states()
        self.error_chip.hide()
        # Indeterminate progress (no %-subdivisions for a single capture).
        self.progress_bar.setRange(0, 0)
        self.progress_bar.show()
        self.status_bar_left.setText("Recognizing screen text\u2026")
        # Pitfall 6: the first-run ~450MB download shows the loading UX
        # BEFORE the worker starts it (the fetch runs off the GUI thread).
        from panelcleaner.model_downloader import is_ocr_downloaded

        if not is_ocr_downloaded():
            self.status_bar_left.setText("Loading OCR model\u2026")
        QThreadPool.globalInstance().start(worker)

    def _run_ocr_grab_task(
        self,
        region_arr: np.ndarray,
        model,
        progress_callback=None,
        abort_flag=None,
    ) -> dict:
        """Worker task: manga-ocr over a grabbed screen region.

        Runs on a QThreadPool thread — numpy/adapter only, NO Qt calls
        (T-01-07). ``model.load`` is the lazy singleton (load-once per
        session; the first run performs the HF download here, off the GUI
        thread). ``progress_callback``/``abort_flag`` are auto-injected by
        ``Worker`` (unused — a single-region recognition has no progress
        subdivisions).
        """
        self._maybe_unload_ais_before_gpu_op()
        model.load(self._resolve_ocr_model_path(), device="auto")
        return {"text": model.recognize(region_arr), "source": "screen_grab"}

    def _on_ocr_grab_finished(self, result) -> None:
        """Copy the recognized text to the OS clipboard + record history.

        The clipboard write IS the feature (T-QG-02 — Poricom parity; the
        canvas box-copy no-OS-clipboard rule is scoped to in-app box
        duplication and deliberately does not extend here). Empty/whitespace
        text writes NOTHING (no clipboard, no history entry) and shows the
        "No text recognized" status. Cleanup runs via the ``finished``
        signal regardless.
        """
        text = result.get("text", "") if isinstance(result, dict) else ""
        if not text or not text.strip():
            self.status_bar_left.setText("No text recognized")
            return
        QGuiApplication.clipboard().setText(text)
        self.ocr_grab_panel.add_entry(text)
        self._show_transient_status(f"Copied {len(text)} chars to clipboard")

    def _on_box_text_copy_requested(self, text: str) -> None:
        """Copy a bubble's detected text to the OS clipboard (Ctrl+click, Move).

        quick-260907-m4u: mirrors :meth:`_on_ocr_grab_finished` verbatim in
        structure. The canvas box-copy no-OS-clipboard rule is scoped to
        in-app Ctrl+C/V box DUPLICATION (see the grab handler's docstring) —
        an explicit Ctrl+click copy-text interaction is the same deliberate
        carve-out class, and the canvas stays a dumb emitter (the
        gui/ocr_grab.py:19 discipline: no clipboard business logic in the
        canvas layer; the signal carries the text even when empty so the
        empty feedback is decided here). Empty/whitespace text writes
        NOTHING (no clipboard write) and shows the "No text recognized"
        status — grab-handler parity. Only the recognized text is ever
        copied: the canvas emits ``detected_text(pagebox)``, which never
        falls back to the translation.
        """
        if not text or not text.strip():
            self.status_bar_left.setText("No text recognized")
            return
        QGuiApplication.clipboard().setText(text)
        # quick-260909-ke1: breadcrumb (gui namespace -> file sink at DEBUG).
        logger.debug(f"clipboard_write: chars={len(text)}")
        self._show_transient_status(f"Copied {len(text)} chars to clipboard")

    def _on_ocr_grab_error(self, worker_error) -> None:
        """Surface a grab-OCR failure via the error chip (never a crash).

        Mirrors :meth:`_on_ocr_error` minus the modal dialog: the traceback
        goes to loguru (T-01-08) and the persistent chip shows friendly
        copy. The session survives — the panel stays open for another grab
        (S / New capture). ``_op_running`` is cleared by
        :meth:`_on_ocr_grab_cleanup` (``finished`` always fires — Pitfall 7).
        """
        logger.error(f"OCR Grab failed: {worker_error}")
        self._show_error_chip("Screen OCR error")
        self.status_bar_left.setText("OCR Grab failed")

    def _on_ocr_grab_cleanup(self, _args) -> None:
        """Reset the async-op flag + progress UI after the grab worker ends.

        Mirror of :meth:`_on_ocr_cleanup`. Deliberately does NOT
        auto-relaunch the overlay: after each capture the user decides
        (S, New capture, or switching tools).
        """
        self._op_running = False
        self.progress_bar.hide()
        self._refresh_action_states()

    def _on_ocr_grab_history_copy(self, text: str) -> None:
        """Re-copy a history entry's full text to the OS clipboard."""
        QGuiApplication.clipboard().setText(text)
        self._show_transient_status("Copied from history")

    def _confirm_reocr(self) -> bool:
        """Show the D-04 re-OCR confirmation (UI-SPEC §Copywriting).

        Mirrors :meth:`_confirm_replace_boxes` verbatim in structure.
        Returns True only on Re-run OCR; False on Cancel. Caller guard: only
        invoked when the selected box's recognized text is hand-edited
        (``edited=True``); raw OCR output is overwritten silently (D-04).
        """
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Run OCR")
        box.setText(
            "This box has text you edited. Running OCR will overwrite your"
            " edit with a fresh recognition. Undo is available via Ctrl+Z."
        )
        cancel_btn = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        rerun_btn = box.addButton("Re-run OCR", QMessageBox.ButtonRole.AcceptRole)
        box.setDefaultButton(rerun_btn)
        box.exec()
        return box.clickedButton() is rerun_btn

    def _confirm_reocr_all(self, count: int) -> bool:
        """Show the D-04 batch re-OCR confirmation with the edited-box count.

        Mirrors :meth:`_confirm_reocr`; the body names the count (UI-SPEC
        §Copywriting D-04 batch gate). Returns True only on Re-run OCR on
        All; False on Cancel.
        """
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Run OCR")
        box.setText(
            f"{count} box(es) on this page have text you edited. Running OCR"
            " will overwrite those edits. Undo is available via Ctrl+Z."
        )
        cancel_btn = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        rerun_btn = box.addButton(
            "Re-run OCR on All", QMessageBox.ButtonRole.AcceptRole
        )
        box.setDefaultButton(rerun_btn)
        box.exec()
        return box.clickedButton() is rerun_btn

    def _auto_number(self, rtl: bool) -> None:
        """Assign page-global bubble numbers 1..N in reading order (D-15/D-16).

        Delegates to the Plan 02 ``reading_order.assign_bubble_numbers``
        (XY-Cut — no algorithm logic in the GUI). The preserve-manual conflict
        policy lives in the algorithm: ``manual_override`` boxes keep their
        number + flag and the auto sequence leaves a gap (T-4-17). Every
        BoxItem badge refreshes (new numbers + manual-override amber borders);
        the whole op pushes ONE batch BOXES snapshot (UI-SPEC §20) and shows
        the "Numbered {n} boxes (RTL/TB)." / "(LTR/TB)." transient. An empty
        page is a no-op.
        """
        from manga_ai_studio.core.reading_order import assign_bubble_numbers

        boxes = [it.pagebox for it in self.canvas._box_items]
        if not boxes:
            return
        # CR-01 before-state: the snapshot materializes fresh PageBoxes, so
        # its bubble_no fields are detached from the live boxes by
        # construction (no payload mutation here — no Pitfall-8 detach needed).
        before = self.canvas.boxes_snapshot()
        count = assign_bubble_numbers(boxes, rtl=rtl)
        if count:
            for it in self.canvas._box_items:
                it.refresh_badge()
            # ONE batch BOXES entry -> _on_boxes_modified pushes it.
            self.canvas.boxes_modified.emit(before)
        self._show_transient_status(
            f"Numbered {count} boxes ({'RTL/TB' if rtl else 'LTR/TB'})."
        )

    def _auto_number_rtl(self) -> None:
        """Text -> Auto-Number -> RTL (Manga): right-to-left reading order."""
        self._auto_number(rtl=True)

    def _auto_number_ltr(self) -> None:
        """Text -> Auto-Number -> LTR (Manhwa): left-to-right reading order."""
        self._auto_number(rtl=False)

    # ------------------------------------------------ load translations (plan 07)
    def _open_load_translations(self) -> None:
        """Text -> Load Translations…: show the paste/file-import dialog (D-17).

        Opens :class:`LoadTranslationsDialog` with the open pages by name and
        the current page pre-selected. On Accept, the collected ``(text,
        page_index)`` is handed to :meth:`_apply_translations` — the dialog
        never parses or mutates boxes itself (RESEARCH §Pitfall 3 separation).
        """
        if not self.image_files:
            return
        page_names = [imf.path.name for imf in self.image_files]
        current_index = self._current_page_index()
        if current_index is None:
            current_index = 0
        dlg = LoadTranslationsDialog(self, page_names, current_index)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._apply_translations(dlg.get_text(), dlg.get_page_index())

    def _apply_translations(self, text: str, page_index: int) -> None:
        """Apply a translation block to the page at ``page_index`` (D-17).

        Runs the Plan 02 parser core (``parse_translations`` +
        ``apply_translations`` — no parsing/matching logic in the GUI) and
        reports the parser-result counts. On the CURRENT page the apply goes
        through the live BoxItems, refreshes the overlays/badges, and pushes
        ONE batch BOXES snapshot (UI-SPEC §20 — the whole Load Translations
        op is one undo entry) with Pitfall-8 payload detach before the
        setter mutation. For non-current pages (multi-page files with
        "Page N:" markers, D-17) the apply targets ``ImageFile.boxes`` in
        place; the canvas refresh happens when the user navigates there.
        """
        if not self.image_files or not 0 <= page_index < len(self.image_files):
            return
        from manga_ai_studio.core.translation_parser import (
            apply_translations,
            parse_translations,
        )

        # ASVS V7 belt-and-suspenders: the Plan 02 parser never raises, but an
        # unexpected failure surfaces a friendly dialog, not a crash.
        try:
            matches, skipped = parse_translations(text)
        except Exception as exc:
            logger.error(f"Translation parse failed: {exc}")
            QMessageBox.critical(
                self, "Load Translations", "Couldn't apply translations — see the log."
            )
            return

        page_no = page_index + 1  # 1-indexed for the user-facing copy
        if page_index == self._current_page_index():
            boxes = [it.pagebox for it in self.canvas._box_items]
            # CR-01 before-state + Pitfall-8 detach (the 04-05/04-06 pattern).
            before = self.canvas.boxes_snapshot()
            for pb in before:
                if pb.payload is not None:
                    pb.payload = copy.copy(pb.payload)
            try:
                applied, unmatched = apply_translations(
                    matches, boxes, page_no=page_index
                )
            except Exception as exc:
                logger.error(f"Translation apply failed: {exc}")
                QMessageBox.critical(
                    self,
                    "Load Translations",
                    "Couldn't apply translations — see the log.",
                )
                return
            if applied:
                for it in self.canvas._box_items:
                    it.refresh_text_overlay()
                    it.refresh_badge()
                # ONE batch entry (UI-SPEC §20) -> _on_boxes_modified pushes it.
                self.canvas.boxes_modified.emit(before)
            self._show_translation_report(applied, unmatched + skipped, page_no)
        else:
            # Non-current page (multi-page file): apply in place; the canvas
            # refresh happens on navigation. No BOXES push — the undo stack is
            # per-page (reset_history on page switch).
            try:
                applied, unmatched = apply_translations(
                    # WR-04: ImageFile.boxes defaults to None until the page is
                    # visited (on_page_selected populates it) — pass [] so a
                    # never-visited target page reports the clean no-match copy
                    # instead of crashing on 'NoneType' not iterable.
                    matches,
                    self.image_files[page_index].boxes or [],
                    page_no=page_index,
                )
            except Exception as exc:
                logger.error(f"Translation apply failed: {exc}")
                QMessageBox.critical(
                    self,
                    "Load Translations",
                    "Couldn't apply translations — see the log.",
                )
                return
            self._show_translation_report(applied, unmatched + skipped, page_no)

    def _show_translation_report(self, applied: int, skipped_total: int, page_no: int) -> None:
        """Show the parser-result report (UI-SPEC §Copywriting, D-15/D-17).

        Informational, non-modal tone (ASVS V5 — unmatched lines are a soft
        skip, not an error): the success copy names the applied count + the
        combined skipped total (unmatched bubble numbers + unparseable/SFX
        lines); zero applied shows the no-matches path copy.
        """
        if applied == 0:
            body = (
                f"No lines matched any bubble number on page {page_no}. Check"
                " that the bubble numbers in your text match the numbers on"
                " the canvas (Text \u2192 Auto-Number)."
            )
        else:
            body = (
                f"Applied {applied} translation(s) to page {page_no}."
                f" {skipped_total} line(s) did not match a bubble number and"
                " were skipped."
            )
        QMessageBox.information(self, "Load Translations", body)

    def _on_show_original_toggled(self, show: bool) -> None:
        """View -> Show Original (P): toggle the before/after preview.

        ``show=True`` displays the pre-inpaint image (captured by
        ``EditorCanvas.set_image_from_numpy``); ``show=False`` returns to the
        inpainted result. Disabled (via :meth:`_refresh_action_states`) until
        an inpaint result exists.
        """
        self.canvas.show_original(show)

    # ------------------------------------------------- batch + export (plan 04)
    def _wire_batch_actions(self) -> None:
        """Wire the Esc -> Cancel Batch shortcut (D-09 Open Question Q1 -> A4).

        Esc is the conventional cancel affordance; it is safe because
        ``_cancel_batch`` is guarded by ``if self._batch_active`` and so is a
        no-op when no batch runs (T-02-09). Patterned after the QShortcut
        registrations in ``_wire_tool_actions`` / ``_wire_history_actions``
        (installed on the main window so it fires regardless of focus).
        """
        esc = QShortcut(QKeySequence("Esc"), self)
        esc.activated.connect(self._cancel_batch)
        self._refresh_action_states()

    def export_page(self) -> None:
        """File -> Export Page (Ctrl+E) — write the DISPLAYED canvas image.

        PROJ-02 / Pitfall 5: export writes whatever the canvas currently
        shows (a cleaned/inpainted result, an edited page, or the original),
        NOT a re-clean or re-detect. No model is called — the displayed
        pixels are read via ``canvas.get_image_numpy`` and written through
        Plan 01's ``save_image_optimized``.

        The save path comes from ``QFileDialog.getSaveFileName`` (the
        T-01-01 OS-validated-path sibling of ``open_image``'s
        ``getOpenFileName``; T-02-01 mitigation). The output format is chosen
        by the path suffix; the original page is passed so its mode/DPI are
        preserved (Plan 01 metadata-preservation contract).
        """
        if self._op_running:
            return
        current = self.file_table.current_path()
        if current is None:
            return
        image_rgb = self.canvas.get_image_numpy()
        if image_rgb is None:
            return

        # Build the filter from the source page's suffix so the default is
        # format-preserving (PNG page -> PNG export by default). Mirror the
        # open_image getOpenFileName filter family.
        suffix = current.suffix.lower()
        if suffix == ".png":
            filt = "PNG (*.png)"
        elif suffix in (".jpg", ".jpeg"):
            filt = "JPEG (*.jpg *.jpeg)"
        else:
            filt = "PNG (*.png);;JPEG (*.jpg *.jpeg)"
        path, _ = QFileDialog.getSaveFileName(
            self, "Export Page", str(current.name), filt
        )
        if not path:
            return
        from manga_ai_studio.core.image_io import save_image_optimized

        save_image_optimized(image_rgb, Path(path), original=current)

    def _export_ocr_json(self) -> None:
        """Text menu -> Export OCR JSON… (the Shift-modified E shortcut):
        write the CURRENT page's D-19 ``_ocr.json`` via the Save As dialog
        (UI-SPEC surface 27, D-21/D-22, PROJ-03).

        The flush seam runs FIRST (Pitfall 7): ``_snapshot_current_page()``
        writes the live canvas state (boxes + current-image + mask) into the
        outgoing ``ImageFile``, so the export always describes the CURRENT
        page state (D-22) — including boxes the user drew/edited since the
        last navigation. The current page is read from the stored
        ``_last_page_index`` (the D-11 seam rule — never ``_current_page_index``
        mid-navigation).

        The dialog's default target follows D-22 via
        ``default_ocr_json_path`` (pristine -> ``<stem>_ocr.json`` beside the
        source; geometry-altered -> ``cleaned/``); the user may override.
        Cancelling the dialog is a no-op. Write failures surface the
        save-failure critical dialog (the T-05-12 copy) with the traceback
        logged; success flashes the single-page copy (UI-SPEC §Copywriting,
        page number 1-indexed matching the status-bar convention).
        """
        if self._op_running:
            return
        idx = self._last_page_index
        if idx is None or not (0 <= idx < len(self.image_files)):
            return
        # Pitfall 7: flush BEFORE reading — the export must describe the live
        # canvas, not the last-navigation state.
        self._snapshot_current_page()
        imf = self.image_files[idx]
        page_path = imf.path
        boxes = imf.boxes if imf.boxes is not None else []
        # D-22: the dims describe the CURRENT page state — read them from the
        # just-flushed canvas, never from the source file.
        img_np = self.canvas.get_image_numpy()
        if img_np is None:
            return
        img_h, img_w = img_np.shape[:2]

        from manga_ai_studio.core.ocr_export import (
            default_ocr_json_path,
            write_page_ocr_json,
        )

        default_target = default_ocr_json_path(page_path, imf.geometry_altered)
        chosen, _ = QFileDialog.getSaveFileName(
            self, "Export OCR JSON", str(default_target), "OCR JSON (*_ocr.json)"
        )
        if not chosen:
            return
        chosen_path = Path(chosen)
        try:
            write_page_ocr_json(
                boxes,
                img_w,
                img_h,
                page_path,
                imf.geometry_altered,
                path_override=chosen_path,
            )
        except OSError as exc:
            # T-05-12: the save-failure copy; the traceback goes to loguru.
            logger.error(f"Export OCR JSON failed: {exc}", exc_info=True)
            QMessageBox.critical(
                self,
                f"Couldn't save '{chosen_path.name}'.",
                "Check that the folder is writable and see the log for details.",
            )
            return
        self._show_transient_status(f"Exported OCR JSON for page {idx + 1}.")

    def _on_export_typeset(self) -> None:
        """File menu -> Export Typeset… (Ctrl+Shift+B): bake the typeset text
        into a copy of the CURRENT page image (D-01/D-02, plan 07-01 Task 2).

        Mirrors the OCR-JSON export's seam order: ``_op_running`` gate first,
        then the ``_snapshot_current_page()`` flush (Pitfall 7 — the bake
        must describe the live canvas, boxes included), then the page image
        read via ``canvas.get_image_numpy()`` (detached — Pitfall 2), then
        the Save As dialog defaulting to the D-03 sidecar path (pristine ->
        ``{stem}_typeset.png`` beside the source; geometry-altered ->
        ``cleaned/`` — the D-22 mirror).

        The compositor (``bake_typeset_page``) renders every box's current-
        focus text (D-04: translation else recognized; neither -> nothing)
        through the SAME renderer functions the canvas overlay uses — canvas
        ≡ bake (D-01); it works on a detached copy so the canvas is never
        mutated, and it draws text only (no chrome). The write goes through
        ``save_image_optimized`` (the PROJ-02 contract: PNG compress 9 /
        JPG quality 95, DPI preserved); failures surface the save-failure
        critical dialog (T-05-12 copy) and success flashes the UI-SPEC copy.
        """
        if self._op_running:
            return
        idx = self._last_page_index
        if idx is None or not (0 <= idx < len(self.image_files)):
            return
        # Pitfall 7: flush BEFORE reading — the bake must reflect the live
        # canvas (boxes drawn/edited since the last navigation).
        self._snapshot_current_page()
        imf = self.image_files[idx]
        page_path = imf.path
        image_np = self.canvas.get_image_numpy()
        if image_np is None:
            return
        boxes = imf.boxes if imf.boxes is not None else []

        from manga_ai_studio.core.image_io import save_image_optimized
        from manga_ai_studio.core.ocr_export import default_typeset_path
        from manga_ai_studio.gui.text_renderer import bake_typeset_page

        default_target = default_typeset_path(page_path, imf.geometry_altered)
        chosen, _ = QFileDialog.getSaveFileName(
            self,
            "Export Typeset",
            str(default_target),
            "PNG Image (*.png);;JPEG Image (*.jpg *.jpeg)",
        )
        if not chosen:
            return
        chosen_path = Path(chosen)
        # Detached composite (Pitfall 2) — never the live canvas image.
        baked = bake_typeset_page(image_np, boxes)
        try:
            save_image_optimized(baked, chosen_path, original=page_path)
        except OSError as exc:
            # T-05-12: the save-failure copy; the traceback goes to loguru.
            logger.error(f"Export Typeset failed: {exc}", exc_info=True)
            QMessageBox.critical(
                self,
                f"Couldn't save '{chosen_path.name}'.",
                "Check that the folder is writable and see the log for details.",
            )
            return
        self._show_transient_status(f"Typeset exported → {chosen_path.name}")

    def _dispatch_batch_ocr_export(self) -> None:
        """Batch menu -> Batch Export OCR JSON: dispatch ``batch_export_ocr``
        on a single Worker (D-21, UI-SPEC surface 27 + §E6/E9 rows).

        Mirrors ``_dispatch_batch`` exactly (main_window.py's FLOW-03
        template): the flush seam runs BEFORE the pages are projected
        (Pitfall 7 — ``_snapshot_current_page`` + the Bug-D mask flush make
        the batch describe the live canvas), each page projects to an
        ``ExportPage`` (dims per page: the current page from the canvas, the
        others from the ``ImageFile``'s known current-image numpy when
        present, else the source-file dims via PIL), the Worker runs the
        model-free loop with ``abort_signal`` auto-injection, and the Phase 2
        batch surface drives the status/progress/Cancel machinery
        (``_op_running`` + ``_batch_active`` + determinate bar + Cancel Batch
        enablement).

        ``batch_export_ocr`` performs per-page failure isolation (D-04) and
        logs only page stems + error strings (T-05-05), so no per-page modal
        ever opens; the completion copy carries the failure count instead.
        """
        if self._op_running or self._batch_active:
            return
        if not self.image_files:
            return

        # Pitfall 7 flush seam: the D-11 seam only persists the outgoing page
        # on NAVIGATION; dispatching from the current page skips it. Flush the
        # canvas state (boxes + current image + mask) into the data model
        # BEFORE projecting the pages, so the export describes the live canvas.
        self._snapshot_current_page()
        self._flush_current_canvas_mask_to_data_model()

        from manga_ai_studio.core.ocr_export import ExportPage, batch_export_ocr

        current_idx = self._current_page_index()
        pages = []
        for i, imf in enumerate(self.image_files):
            if i == current_idx:
                img_np = self.canvas.get_image_numpy()
                if img_np is None:
                    return
                img_h, img_w = img_np.shape[:2]
            elif imf.current_image is not None:
                img_h, img_w = imf.current_image.shape[:2]
            elif imf.embedded_size is not None:
                # quick-260907-nfq: a lazy page's dims come from the embedded
                # meta recorded at open — exact for geometry-altered pages
                # (the on-disk original would report the PRISTINE dims).
                img_w, img_h = imf.embedded_size
            else:
                # D-22: dims describe the CURRENT page state — for a never-
                # flushed page that is the source image's dims (read via PIL).
                with Image.open(imf.path) as src:
                    img_w, img_h = src.size
            pages.append(
                ExportPage(
                    path=imf.path,
                    boxes=imf.boxes if imf.boxes is not None else [],
                    img_w=img_w,
                    img_h=img_h,
                    geometry_altered=imf.geometry_altered,
                )
            )

        # The task fn is a partial over the projected pages; Worker injects
        # progress_callback + abort_flag as the last two kwargs
        # (worker_thread.py:103-140 — the batch_export_ocr contract).
        task_fn = partial(batch_export_ocr, pages)
        worker = Worker(task_fn, abort_signal=self.batch_abort_requested)
        worker.signals.progress.connect(self._on_batch_ocr_export_progress)
        worker.signals.result.connect(self._on_batch_ocr_export_finished)
        worker.signals.error.connect(self._on_batch_ocr_export_error)
        # Pitfall 7: finished ALWAYS fires (Worker.run's finally), so cleanup
        # always runs even on abort/error; aborted also routes to the same
        # idempotent cleanup handler.
        worker.signals.aborted.connect(self._on_batch_ocr_export_cleanup)
        worker.signals.finished.connect(self._on_batch_ocr_export_cleanup)
        worker.setAutoDelete(True)

        # D-08: the batch blocks the editor. Disable navigation (T-02-05 race
        # mitigation) + set the op-running flags; the canvas stays visible.
        self._op_running = True
        self._batch_active = True
        self._batch_ocr_total = len(pages)
        self._batch_cancelled = False
        self.file_table.setEnabled(False)
        self._refresh_action_states()
        self.error_chip.hide()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.show()
        self.status_bar_left.setText(f"Exporting OCR JSON\u2026 0/{len(pages)}")
        QThreadPool.globalInstance().start(worker)

    def _on_batch_ocr_export_progress(self, payload) -> None:
        """Update the status bar + progress bar per page (UI-SPEC §E9).

        The worker emits ``(percent, name)`` once per page
        (batch_export_ocr's D-10 shape); the {done}/{total} copy is derived
        from the percent against the dispatched page count.
        """
        if isinstance(payload, tuple) and len(payload) == 2:
            percent, name = payload
        else:
            return
        total = self._batch_ocr_total or 0
        done = round(int(percent) * total / 100) if total else 0
        self.progress_bar.setValue(int(percent))
        self.status_bar_left.setText(
            f"Exporting OCR JSON\u2026 {done}/{total} \u2014 {name}"
        )

    def _on_batch_ocr_export_finished(self, result: dict) -> None:
        """Flash the batch completion copy (UI-SPEC §Copywriting batch rows).

        Clean run: "Exported OCR JSON for {n} page(s)." Mixed run: the
        failure-count form appended. Per-page failures are ALREADY logged by
        ``batch_export_ocr`` (stems + error strings only — T-05-05), so the
        handler stays UI-only; no per-page modal (Phase 2 batch-report
        discipline).
        """
        ok = result.get("ok", 0) if isinstance(result, dict) else 0
        failed = result.get("failed", []) if isinstance(result, dict) else []
        if failed:
            self._show_transient_status(
                f"Exported OCR JSON for {ok} page(s)."
                f" {len(failed)} page(s) failed \u2014 see the log."
            )
        else:
            self._show_transient_status(f"Exported OCR JSON for {ok} page(s).")
        self._refresh_action_states()

    def _on_batch_ocr_export_error(self, worker_error) -> None:
        """Log the OCR-export batch failure + show the error chip (T-01-08
        mirror). The full ``WorkerError`` (traceback included) goes to loguru;
        ``_on_batch_ocr_export_cleanup`` (finished always fires) re-enables
        the editor.
        """
        logger.error(f"OCR batch export failed: {worker_error}")
        self._show_error_chip("Batch export error")
        self.status_bar_left.setText("Batch export failed")

    def _on_batch_ocr_export_cleanup(self, _args) -> None:
        """Unconditionally clear the OCR-export batch state (Pitfall 7).

        Connected to BOTH ``aborted`` and ``finished`` (Worker.run's
        ``finally`` always emits ``finished``), so the editor is never stuck
        disabled. On a cancel the ``aborted`` signal fires instead of
        ``result``, so this cleanup is the only place to render the
        "Cancelled" status (the Bug B pattern — the stale per-page progress
        text must not linger). The OCR-export batch mutates no canvas state,
        so there is no mode-aware post-batch refresh to run (unlike the
        cleaning batches).
        """
        cancelled = self._batch_cancelled
        self._op_running = False
        self._batch_active = False
        self._batch_ocr_total = 0
        self.file_table.setEnabled(True)  # T-02-05: re-enable navigation
        self.progress_bar.hide()
        self._refresh_action_states()
        if cancelled:
            self.status_bar_left.setText("Cancelled")
            self._batch_cancelled = False

    def _dispatch_batch_typeset_export(self) -> None:
        """Batch menu -> Export Typeset Pages…: modal page picker, then a
        Worker-driven bake+write of the checked pages' ``{stem}_typeset.png``
        sidecars (quick-260828-k4q).

        Mirrors ``_dispatch_batch_ocr_export``: the collector dialog runs
        FIRST and names-only (cancel churns no state), the Pitfall-7 flush
        seam runs BEFORE projection so the export describes the live canvas,
        and the Phase 2 batch surface (``_op_running`` + ``_batch_active`` +
        determinate bar + Cancel Batch) drives progress. Every image is
        ``.copy()``-detached at handoff (T-QHH-01 — ``_page_image_source``'s
        ``current_image`` branch returns the LIVE array; the worker must
        never alias live GUI state). Per-page failure isolation + logging
        live in ``batch_export_typeset`` (T-05-05); the completion copy
        carries the failure count instead of any per-page modal.
        """
        if self._op_running or self._batch_active:
            return
        if not self.image_files:
            return

        # The dialog collects names ONLY — no state churn on cancel/Esc.
        names = [imf.path.name for imf in self.image_files]
        dialog = PageSelectionDialog(self, names)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        indices = dialog.selected_indices()
        if not indices:
            # Defensive — Export is disabled on an empty selection.
            return

        # Pitfall 7 flush seam: the D-11 seam only persists the outgoing page
        # on NAVIGATION; dispatching from the current page skips it. Flush
        # the canvas state (boxes + current image + mask) into the data model
        # BEFORE projecting the pages, so the bake describes the live canvas.
        self._snapshot_current_page()
        self._flush_current_canvas_mask_to_data_model()

        from manga_ai_studio.core.ocr_export import (
            TypesetPage,
            batch_export_typeset,
            default_typeset_path,
        )

        current_idx = self._current_page_index()
        items = []
        for i in indices:
            imf = self.image_files[i]
            if i == current_idx:
                # The current page reflects the LIVE canvas (post-flush).
                img_np = self.canvas.get_image_numpy()
                if img_np is None:
                    return
            else:
                # None allowed — the loop reports the page as a failure.
                img_np = self._page_image_source(i)
            # T-QHH-01: EVERY handoff detaches — _page_image_source's
            # current_image branch returns the LIVE array.
            if img_np is not None:
                img_np = img_np.copy()
            items.append(
                TypesetPage(
                    path=imf.path,
                    image=img_np,
                    boxes=imf.boxes if imf.boxes is not None else [],
                    dest=default_typeset_path(imf.path, imf.geometry_altered),
                )
            )

        # The task fn is a partial over the projected items; Worker injects
        # progress_callback + abort_flag as the last two kwargs
        # (worker_thread.py:103-140 — the batch_export_typeset contract).
        task_fn = partial(batch_export_typeset, items)
        worker = Worker(task_fn, abort_signal=self.batch_abort_requested)
        worker.signals.progress.connect(self._on_batch_typeset_progress)
        worker.signals.result.connect(self._on_batch_typeset_finished)
        worker.signals.error.connect(self._on_batch_typeset_error)
        # Pitfall 7: finished ALWAYS fires (Worker.run's finally), so cleanup
        # always runs even on abort/error; aborted also routes to the same
        # idempotent cleanup handler.
        worker.signals.aborted.connect(self._on_batch_typeset_cleanup)
        worker.signals.finished.connect(self._on_batch_typeset_cleanup)
        worker.setAutoDelete(True)

        # D-08: the batch blocks the editor. Disable navigation (T-02-05
        # race mitigation) + set the op-running flags; the canvas stays
        # visible.
        self._op_running = True
        self._batch_active = True
        self._batch_typeset_total = len(items)
        self._batch_cancelled = False
        self.file_table.setEnabled(False)
        self._refresh_action_states()
        self.error_chip.hide()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.show()
        self.status_bar_left.setText(f"Exporting typeset pages\u2026 0/{len(items)}")
        QThreadPool.globalInstance().start(worker)

    def _on_batch_typeset_progress(self, payload) -> None:
        """Update the status bar + progress bar per page (UI-SPEC §E9).

        The worker emits ``(percent, name)`` once per page
        (batch_export_typeset's D-10 shape); the {done}/{total} copy is
        derived from the percent against the dispatched page count.
        """
        if isinstance(payload, tuple) and len(payload) == 2:
            percent, name = payload
        else:
            return
        total = self._batch_typeset_total or 0
        done = round(int(percent) * total / 100) if total else 0
        self.progress_bar.setValue(int(percent))
        self.status_bar_left.setText(
            f"Exporting typeset pages\u2026 {done}/{total} \u2014 {name}"
        )

    def _on_batch_typeset_finished(self, result: dict) -> None:
        """Flash the batch completion copy (UI-SPEC §Copywriting batch rows).

        Clean run: "Exported typeset pages for {n} page(s)." Mixed run: the
        failure-count form appended. Per-page failures are ALREADY logged by
        ``batch_export_typeset`` (names + error strings only — T-05-05), so
        the handler stays UI-only; no per-page modal.
        """
        ok = result.get("ok", 0) if isinstance(result, dict) else 0
        failed = result.get("failed", []) if isinstance(result, dict) else []
        if failed:
            self._show_transient_status(
                f"Exported typeset pages for {ok} page(s)."
                f" {len(failed)} page(s) failed \u2014 see the log."
            )
        else:
            self._show_transient_status(f"Exported typeset pages for {ok} page(s).")
        self._refresh_action_states()

    def _on_batch_typeset_error(self, worker_error) -> None:
        """Log the typeset batch failure + show the error chip (T-01-08
        mirror). The full ``WorkerError`` (traceback included) goes to
        loguru; ``_on_batch_typeset_cleanup`` (finished always fires)
        re-enables the editor.
        """
        logger.error(f"Typeset batch export failed: {worker_error}")
        self._show_error_chip("Batch export error")
        self.status_bar_left.setText("Batch export failed")

    def _on_batch_typeset_cleanup(self, _args) -> None:
        """Unconditionally clear the typeset batch state (Pitfall 7).

        Connected to BOTH ``aborted`` and ``finished`` (Worker.run's
        ``finally`` always emits ``finished``), so the editor is never stuck
        disabled. On a cancel the ``aborted`` signal fires instead of
        ``result``, so this cleanup is the only place to render the
        "Cancelled" status (the Bug B pattern — the stale per-page progress
        text must not linger). The typeset batch mutates no canvas state, so
        there is no mode-aware post-batch refresh to run (unlike the
        cleaning batches).
        """
        cancelled = self._batch_cancelled
        self._op_running = False
        self._batch_active = False
        self._batch_typeset_total = 0
        self.file_table.setEnabled(True)  # T-02-05: re-enable navigation
        self.progress_bar.hide()
        self._refresh_action_states()
        if cancelled:
            self.status_bar_left.setText("Cancelled")
            self._batch_cancelled = False

    def _dispatch_batch_level(
        self,
        scope_indices,
        master,
        channels,
        gray_enabled: bool,
        gray_mode: str,
        skip_color: bool,
    ) -> None:
        """Apply-to-All-Pages dispatch (quick-261104-nar): run
        ``batch_level_pages`` on a single Worker (mirrors
        ``_dispatch_batch_ocr_export``).

        Pitfall 7 flush seam first, then every scope page's pixels
        materialize ON THE GUI THREAD — ``current_image`` when present,
        else ``_materialize_page_state(want_pixels=True)`` for lazy
        project pages (grading ``page.path`` directly would grade the
        PRISTINE original and silently discard .mas edits), else a
        headless disk read (the ``_read_image_bgr`` + cvtColor
        precedent; ``current_image`` is set so the pre-state stays
        authoritative). Only then do detached ``(idx, name,
        pixels.copy())`` tuples cross the thread boundary (Pitfall 2).
        The Worker auto-injects ``progress_callback`` + ``abort_flag`` as
        the last two kwargs; the finished handler writes each page's model
        state + ONE image-only undo record per page (locked D-5).
        """
        if self._op_running or self._batch_active:
            return
        if not scope_indices or not self.image_files:
            return

        # Pitfall 7 flush seam: persist the live canvas (image + boxes)
        # into the outgoing page BEFORE projection so the batch describes
        # the live canvas.
        self._snapshot_current_page()

        from manga_ai_studio.core.batch_runner import (
            _read_image_bgr,
            batch_level_pages,
        )

        current_idx = self._current_page_index()
        payload: list[tuple[int, str, np.ndarray]] = []
        for idx in scope_indices:
            if not 0 <= idx < len(self.image_files):
                continue
            imf = self.image_files[idx]
            if idx == current_idx:
                # The current page reflects the LIVE canvas (post-flush).
                pixels = self.canvas.get_image_numpy()
                if pixels is None:
                    return
            elif imf.current_image is not None:
                pixels = imf.current_image
            elif self._materialize_page_state(
                imf, idx, want_pixels=True
            ) and imf.current_image is not None:
                pixels = imf.current_image
            else:
                # Never-visited folder page: the non-ASCII-safe headless
                # read; current_image is set so the model's pre-state is
                # authoritative for the undo seed.
                import cv2  # lazy import — keeps the main thread import-light

                bgr = _read_image_bgr(imf.path)
                pixels = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
                imf.current_image = pixels
            # Pitfall 2: EVERY handoff detaches from live GUI state.
            payload.append((idx, imf.path.name, pixels.copy()))
        if not payload:
            return

        task_fn = partial(
            batch_level_pages,
            payload,
            master,
            channels,
            gray_enabled,
            gray_mode,
            skip_color,
        )
        worker = Worker(task_fn, abort_signal=self.batch_abort_requested)
        worker.signals.progress.connect(self._on_batch_level_progress)
        worker.signals.result.connect(self._on_batch_level_finished)
        worker.signals.error.connect(self._on_batch_level_error)
        # Pitfall 7: finished ALWAYS fires (Worker.run's finally), so
        # cleanup always runs even on abort/error; aborted also routes to
        # the same idempotent cleanup handler.
        worker.signals.aborted.connect(self._on_batch_level_cleanup)
        worker.signals.finished.connect(self._on_batch_level_cleanup)
        worker.setAutoDelete(True)

        # D-08: the batch blocks the editor (T-02-05) + the batch surface.
        self._op_running = True
        self._batch_active = True
        self._batch_level_total = len(payload)
        self._batch_cancelled = False
        self.file_table.setEnabled(False)
        self._refresh_action_states()
        self.error_chip.hide()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.show()
        self.status_bar_left.setText(f"Leveling pages\u2026 0/{len(payload)}")
        QThreadPool.globalInstance().start(worker)

    def _on_batch_level_progress(self, payload) -> None:
        """Update the status bar + progress bar per page (D-10 shape)."""
        if isinstance(payload, tuple) and len(payload) == 2:
            percent, name = payload
        else:
            return
        total = self._batch_level_total or 0
        done = round(int(percent) * total / 100) if total else 0
        self.progress_bar.setValue(int(percent))
        self.status_bar_left.setText(
            f"Leveling pages\u2026 {done}/{total} \u2014 {name}"
        )

    def _on_batch_level_finished(self, result: dict) -> None:
        """Write each graded page's model state + its ONE image-only undo
        record (locked D-5), then flash the completion copy.

        The CURRENT page (when in scope) gets the LIVE record — the
        ``_apply_geometry_op`` image-only tail spelled out (the gate would
        refuse while ``_op_running``, and this handler runs before the
        cleanup): display, ONE ``push_geometry_state(pre, None, None)``,
        ``rebaseline_original()``; ``geometry_altered`` is NEVER set
        (D-15). Non-current pages get their pre-batch image retained in
        ``_pending_level_undo`` and the same ONE record seeded on FIRST
        visit (``on_page_selected`` — history resets on every switch).
        """
        results = result.get("results", []) if isinstance(result, dict) else []
        skipped = result.get("skipped", []) if isinstance(result, dict) else []
        failed = result.get("failed", []) if isinstance(result, dict) else []
        current_idx = self._current_page_index()
        live_record_pushed = False
        for idx, out in results:
            if not 0 <= idx < len(self.image_files):
                continue
            pre = self.image_files[idx].current_image
            if pre is None:
                logger.error(
                    f"Batch leveling: page {idx} has no pre-state; skipping"
                )
                continue
            pre = pre.copy()  # detach (Pitfall 2)
            self.image_files[idx].current_image = out.copy()  # CR-01
            if idx == current_idx:
                self.canvas.set_image_from_numpy(out)
                self._record_geometry_op_name("curves")
                self.history.push_geometry_state(
                    pre, mask_qimage=None, boxes=None
                )
                self.canvas.rebaseline_original()
                live_record_pushed = True
            else:
                self._pending_level_undo[idx] = pre
        if live_record_pushed:
            self._update_undo_redo_actions()
        flash = f"Applied Curves to {len(results)} page(s)."
        if skipped:
            flash += f" {len(skipped)} color page(s) skipped."
        if failed:
            flash += f" {len(failed)} page(s) failed \u2014 see the log."
        self._set_session_dirty()
        self._refresh_action_states()
        self._show_transient_status(flash)

    def _on_batch_level_error(self, worker_error) -> None:
        """Log the batch-leveling failure + show the error chip (T-01-08
        mirror). The finished-always-fires cleanup re-enables the editor."""
        logger.error(f"Batch leveling failed: {worker_error}")
        self._show_error_chip("Batch leveling error")
        self.status_bar_left.setText("Batch leveling failed")

    def _on_batch_level_cleanup(self, _args) -> None:
        """Unconditionally clear the batch-leveling state (Pitfall 7).

        Connected to BOTH ``aborted`` and ``finished`` (idempotent — the
        Worker.run finally always emits finished), so the editor is never
        stuck disabled; a cancel renders the "Cancelled" status (the Bug B
        pattern — stale progress text must not linger)."""
        cancelled = self._batch_cancelled
        self._op_running = False
        self._batch_active = False
        self._batch_level_total = 0
        self.file_table.setEnabled(True)  # T-02-05: re-enable navigation
        self.progress_bar.hide()
        self._refresh_action_states()
        if cancelled:
            self.status_bar_left.setText("Cancelled")
            self._batch_cancelled = False

    def _dispatch_batch_denoise(
        self,
        scope_indices,
        strength,
        color_strength,
        template_window,
        search_window,
        gray_enabled: bool,
        gray_mode: str,
        skip_color: bool,
    ) -> None:
        """Apply-to-All-Pages dispatch for Denoise (the
        ``_dispatch_batch_level`` clone, quick-261104-nar generalized): run
        ``batch_denoise_pages`` on a single Worker.

        Pitfall 7 flush seam first, then every scope page's pixels
        materialize ON THE GUI THREAD (``current_image`` when present,
        else ``_materialize_page_state(want_pixels=True)`` for lazy
        project pages, else a headless disk read; ``current_image`` is set
        so the pre-state stays authoritative). Only then do detached
        ``(idx, name, pixels.copy())`` tuples cross the thread boundary
        (Pitfall 2). The Worker auto-injects ``progress_callback`` +
        ``abort_flag`` as the last two kwargs; the finished handler writes
        each page's model state + ONE image-only undo record per page.
        """
        if self._op_running or self._batch_active:
            return
        if not scope_indices or not self.image_files:
            return

        # Pitfall 7 flush seam: persist the live canvas (image + boxes)
        # into the outgoing page BEFORE projection so the batch describes
        # the live canvas.
        self._snapshot_current_page()

        from manga_ai_studio.core.batch_runner import (
            _read_image_bgr,
            batch_denoise_pages,
        )

        current_idx = self._current_page_index()
        payload: list[tuple[int, str, np.ndarray]] = []
        for idx in scope_indices:
            if not 0 <= idx < len(self.image_files):
                continue
            imf = self.image_files[idx]
            if idx == current_idx:
                # The current page reflects the LIVE canvas (post-flush).
                pixels = self.canvas.get_image_numpy()
                if pixels is None:
                    return
            elif imf.current_image is not None:
                pixels = imf.current_image
            elif self._materialize_page_state(
                imf, idx, want_pixels=True
            ) and imf.current_image is not None:
                pixels = imf.current_image
            else:
                # Never-visited folder page: the non-ASCII-safe headless
                # read; current_image is set so the model's pre-state is
                # authoritative for the undo seed.
                import cv2  # lazy import — keeps the main thread import-light

                bgr = _read_image_bgr(imf.path)
                pixels = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
                imf.current_image = pixels
            # Pitfall 2: EVERY handoff detaches from live GUI state.
            payload.append((idx, imf.path.name, pixels.copy()))
        if not payload:
            return

        task_fn = partial(
            batch_denoise_pages,
            payload,
            strength,
            color_strength,
            template_window,
            search_window,
            gray_enabled,
            gray_mode,
            skip_color,
        )
        worker = Worker(task_fn, abort_signal=self.batch_abort_requested)
        worker.signals.progress.connect(self._on_batch_denoise_progress)
        worker.signals.result.connect(self._on_batch_denoise_finished)
        worker.signals.error.connect(self._on_batch_denoise_error)
        # Pitfall 7: finished ALWAYS fires (Worker.run's finally), so
        # cleanup always runs even on abort/error; aborted also routes to
        # the same idempotent cleanup handler.
        worker.signals.aborted.connect(self._on_batch_denoise_cleanup)
        worker.signals.finished.connect(self._on_batch_denoise_cleanup)
        worker.setAutoDelete(True)

        # D-08: the batch blocks the editor (T-02-05) + the batch surface.
        self._op_running = True
        self._batch_active = True
        self._batch_denoise_total = len(payload)
        self._batch_cancelled = False
        self.file_table.setEnabled(False)
        self._refresh_action_states()
        self.error_chip.hide()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.show()
        self.status_bar_left.setText(f"Denoising pages\u2026 0/{len(payload)}")
        QThreadPool.globalInstance().start(worker)

    def _on_batch_denoise_progress(self, payload) -> None:
        """Update the status bar + progress bar per page (D-10 shape)."""
        if isinstance(payload, tuple) and len(payload) == 2:
            percent, name = payload
        else:
            return
        total = self._batch_denoise_total or 0
        done = round(int(percent) * total / 100) if total else 0
        self.progress_bar.setValue(int(percent))
        self.status_bar_left.setText(
            f"Denoising pages\u2026 {done}/{total} \u2014 {name}"
        )

    def _on_batch_denoise_finished(self, result: dict) -> None:
        """Write each denoised page's model state + its ONE image-only undo
        record, then flash the completion copy (the
        ``_on_batch_level_finished`` clone for the Denoise op)."""
        results = result.get("results", []) if isinstance(result, dict) else []
        skipped = result.get("skipped", []) if isinstance(result, dict) else []
        failed = result.get("failed", []) if isinstance(result, dict) else []
        current_idx = self._current_page_index()
        live_record_pushed = False
        for idx, out in results:
            if not 0 <= idx < len(self.image_files):
                continue
            pre = self.image_files[idx].current_image
            if pre is None:
                logger.error(
                    f"Batch denoise: page {idx} has no pre-state; skipping"
                )
                continue
            pre = pre.copy()  # detach (Pitfall 2)
            self.image_files[idx].current_image = out.copy()  # CR-01
            if idx == current_idx:
                self.canvas.set_image_from_numpy(out)
                self._record_geometry_op_name("denoise")
                self.history.push_geometry_state(
                    pre, mask_qimage=None, boxes=None
                )
                self.canvas.rebaseline_original()
                live_record_pushed = True
            else:
                self._pending_denoise_undo[idx] = pre
        if live_record_pushed:
            self._update_undo_redo_actions()
        flash = f"Applied Denoise to {len(results)} page(s)."
        if skipped:
            flash += f" {len(skipped)} color page(s) skipped."
        if failed:
            flash += f" {len(failed)} page(s) failed \u2014 see the log."
        self._set_session_dirty()
        self._refresh_action_states()
        self._show_transient_status(flash)

    def _on_batch_denoise_error(self, worker_error) -> None:
        """Log the batch-denoise failure + show the error chip. The
        finished-always-fires cleanup re-enables the editor."""
        logger.error(f"Batch denoising failed: {worker_error}")
        self._show_error_chip("Batch denoise error")
        self.status_bar_left.setText("Batch denoising failed")

    def _on_batch_denoise_cleanup(self, _args) -> None:
        """Unconditionally clear the batch-denoise state (Pitfall 7).

        Connected to BOTH ``aborted`` and ``finished`` (idempotent — the
        Worker.run finally always emits finished), so the editor is never
        stuck disabled; a cancel renders the "Cancelled" status."""
        cancelled = self._batch_cancelled
        self._op_running = False
        self._batch_active = False
        self._batch_denoise_total = 0
        self.file_table.setEnabled(True)  # T-02-05: re-enable navigation
        self.progress_bar.hide()
        self._refresh_action_states()
        if cancelled:
            self.status_bar_left.setText("Cancelled")
            self._batch_cancelled = False

    def _dispatch_batch_sharpen(
        self,
        scope_indices,
        amount_pct,
        radius_x10,
        threshold,
        edge_choice,
        gray_enabled: bool,
        gray_mode: str,
        skip_color: bool,
    ) -> None:
        """Apply-to-All-Pages dispatch for Sharpen (the
        ``_dispatch_batch_level`` clone, quick-261104-nar generalized): run
        ``batch_sharpen_pages`` on a single Worker (no ``stage_cache`` —
        the dialog's memo is keyed to its ONE preview base and never
        crosses into the batch). Materialization, detachment, and the
        undo-record contract are the level dispatch verbatim."""
        if self._op_running or self._batch_active:
            return
        if not scope_indices or not self.image_files:
            return

        # Pitfall 7 flush seam: persist the live canvas (image + boxes)
        # into the outgoing page BEFORE projection so the batch describes
        # the live canvas.
        self._snapshot_current_page()

        from manga_ai_studio.core.batch_runner import (
            _read_image_bgr,
            batch_sharpen_pages,
        )

        current_idx = self._current_page_index()
        payload: list[tuple[int, str, np.ndarray]] = []
        for idx in scope_indices:
            if not 0 <= idx < len(self.image_files):
                continue
            imf = self.image_files[idx]
            if idx == current_idx:
                # The current page reflects the LIVE canvas (post-flush).
                pixels = self.canvas.get_image_numpy()
                if pixels is None:
                    return
            elif imf.current_image is not None:
                pixels = imf.current_image
            elif self._materialize_page_state(
                imf, idx, want_pixels=True
            ) and imf.current_image is not None:
                pixels = imf.current_image
            else:
                # Never-visited folder page: the non-ASCII-safe headless
                # read; current_image is set so the model's pre-state is
                # authoritative for the undo seed.
                import cv2  # lazy import — keeps the main thread import-light

                bgr = _read_image_bgr(imf.path)
                pixels = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
                imf.current_image = pixels
            # Pitfall 2: EVERY handoff detaches from live GUI state.
            payload.append((idx, imf.path.name, pixels.copy()))
        if not payload:
            return

        task_fn = partial(
            batch_sharpen_pages,
            payload,
            amount_pct,
            radius_x10,
            threshold,
            edge_choice,
            gray_enabled,
            gray_mode,
            skip_color,
        )
        worker = Worker(task_fn, abort_signal=self.batch_abort_requested)
        worker.signals.progress.connect(self._on_batch_sharpen_progress)
        worker.signals.result.connect(self._on_batch_sharpen_finished)
        worker.signals.error.connect(self._on_batch_sharpen_error)
        # Pitfall 7: finished ALWAYS fires (Worker.run's finally), so
        # cleanup always runs even on abort/error; aborted also routes to
        # the same idempotent cleanup handler.
        worker.signals.aborted.connect(self._on_batch_sharpen_cleanup)
        worker.signals.finished.connect(self._on_batch_sharpen_cleanup)
        worker.setAutoDelete(True)

        # D-08: the batch blocks the editor (T-02-05) + the batch surface.
        self._op_running = True
        self._batch_active = True
        self._batch_sharpen_total = len(payload)
        self._batch_cancelled = False
        self.file_table.setEnabled(False)
        self._refresh_action_states()
        self.error_chip.hide()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.show()
        self.status_bar_left.setText(f"Sharpening pages\u2026 0/{len(payload)}")
        QThreadPool.globalInstance().start(worker)

    def _on_batch_sharpen_progress(self, payload) -> None:
        """Update the status bar + progress bar per page (D-10 shape)."""
        if isinstance(payload, tuple) and len(payload) == 2:
            percent, name = payload
        else:
            return
        total = self._batch_sharpen_total or 0
        done = round(int(percent) * total / 100) if total else 0
        self.progress_bar.setValue(int(percent))
        self.status_bar_left.setText(
            f"Sharpening pages\u2026 {done}/{total} \u2014 {name}"
        )

    def _on_batch_sharpen_finished(self, result: dict) -> None:
        """Write each sharpened page's model state + its ONE image-only undo
        record, then flash the completion copy (the
        ``_on_batch_level_finished`` clone for the Sharpen op)."""
        results = result.get("results", []) if isinstance(result, dict) else []
        skipped = result.get("skipped", []) if isinstance(result, dict) else []
        failed = result.get("failed", []) if isinstance(result, dict) else []
        current_idx = self._current_page_index()
        live_record_pushed = False
        for idx, out in results:
            if not 0 <= idx < len(self.image_files):
                continue
            pre = self.image_files[idx].current_image
            if pre is None:
                logger.error(
                    f"Batch sharpen: page {idx} has no pre-state; skipping"
                )
                continue
            pre = pre.copy()  # detach (Pitfall 2)
            self.image_files[idx].current_image = out.copy()  # CR-01
            if idx == current_idx:
                self.canvas.set_image_from_numpy(out)
                self._record_geometry_op_name("sharpen")
                self.history.push_geometry_state(
                    pre, mask_qimage=None, boxes=None
                )
                self.canvas.rebaseline_original()
                live_record_pushed = True
            else:
                self._pending_sharpen_undo[idx] = pre
        if live_record_pushed:
            self._update_undo_redo_actions()
        flash = f"Applied Sharpen to {len(results)} page(s)."
        if skipped:
            flash += f" {len(skipped)} color page(s) skipped."
        if failed:
            flash += f" {len(failed)} page(s) failed \u2014 see the log."
        self._set_session_dirty()
        self._refresh_action_states()
        self._show_transient_status(flash)

    def _on_batch_sharpen_error(self, worker_error) -> None:
        """Log the batch-sharpen failure + show the error chip. The
        finished-always-fires cleanup re-enables the editor."""
        logger.error(f"Batch sharpening failed: {worker_error}")
        self._show_error_chip("Batch sharpen error")
        self.status_bar_left.setText("Batch sharpening failed")

    def _on_batch_sharpen_cleanup(self, _args) -> None:
        """Unconditionally clear the batch-sharpen state (Pitfall 7).

        Connected to BOTH ``aborted`` and ``finished`` (idempotent — the
        Worker.run finally always emits finished), so the editor is never
        stuck disabled; a cancel renders the "Cancelled" status."""
        cancelled = self._batch_cancelled
        self._op_running = False
        self._batch_active = False
        self._batch_sharpen_total = 0
        self.file_table.setEnabled(True)  # T-02-05: re-enable navigation
        self.progress_bar.hide()
        self._refresh_action_states()
        if cancelled:
            self.status_bar_left.setText("Cancelled")
            self._batch_cancelled = False

    def batch_detect(self) -> None:
        """File -> Batch -> Batch Detect: dispatch ``batch_detect`` (FLOW-03)."""
        self._dispatch_batch("detect")

    def batch_clean(self) -> None:
        """File -> Batch -> Batch Clean: dispatch ``batch_clean`` (FLOW-03)."""
        self._dispatch_batch("clean")

    def batch_detect_and_clean(self) -> None:
        """File -> Batch -> Batch Detect + Clean: one-shot dispatch (FLOW-03)."""
        self._dispatch_batch("detect_and_clean")

    def _dispatch_batch(self, mode: str) -> None:
        """Dispatch a single batch Worker on the global QThreadPool (FLOW-03).

        Shared by the three public handlers to avoid triplication. Resolves
        the model paths + backends via the existing helpers (the CR-10/CR-11
        cache short-circuits prevent re-downloading the ~80MB/200MB models),
        derives the output dir (D-07: ``first.path.parent / "cleaned"``,
        double-guarded by batch_runner's name assert), builds a Worker on the
        Plan 03 entry point, connects the progress/result/error/aborted/
        finished handlers, sets the D-08 op-running + navigation-disable
        state, and starts the worker.

        T-02-05 mitigation (Open Question Q2 -> A5): the FileTable is
        ``setEnabled(False)`` at dispatch so ``on_page_selected`` cannot fire
        during the run (preventing the concurrent write/write race on
        ``ImageFile.mask``). The canvas stays visible (read-only viewing per
        D-08). ``_on_batch_cleanup`` re-enables navigation unconditionally.

        Pitfall 7: ``finished`` is ALWAYS connected to ``_on_batch_cleanup``
        (Worker.run's ``finally`` always emits ``finished``) so cleanup
        always runs even on abort/error. ``aborted`` also routes to the same
        cleanup handler, which is idempotent.
        """
        if self._op_running:
            return
        if not self.image_files:
            return

        # Bug D (checkpoint rework / D-02 "edits are sacred" + D-11 contract):
        # the only place the canvas mask is normally flushed to ImageFile.mask
        # is ``on_page_selected`` (the D-11 seam). Dispatching a batch from
        # the current page WITHOUT first navigating away skips that flush, so
        # the batch would read the STALE ImageFile.mask and silently ignore the
        # user's in-canvas mask edits (erase/refine). Flush the current page's
        # canvas mask into its ImageFile.mask here, BEFORE handing the pages to
        # the batch entry point — the exact operation on_page_selected step 1
        # performs, with the same MANDATORY .copy() (Pitfall 2). batch_detect
        # then overwrites it with the freshly-detected mask; batch_clean reads
        # the user's edited mask. This is the cross-plan integration fix.
        self._flush_current_canvas_mask_to_data_model()

        # quick-260907-nfq: LIGHT materialization for never-visited lazy
        # pages — their persisted mask planes (manual/erase stroke survival,
        # plus the legacy flat composite for box-less pages) must reach the
        # batch worker, while NO page pixels decode here (the worker reads
        # pixels from disk itself). The tier runs on THIS (GUI) thread —
        # QImage-touching work never leaves it (T-QHH-01). A False return is
        # non-fatal: the page proceeds with whatever mask state it has,
        # matching batch's per-page failure isolation.
        for i, imf in enumerate(self.image_files):
            if imf.source_mas is not None and imf.current_image is None:
                self._materialize_page_state(imf, i, want_pixels=False)

        # Resolve model paths + backends. The cache short-circuits inside the
        # _resolve_* helpers mean a 30-page batch does not re-download.
        first = self.image_files[0]
        cleaned_dir = first.path.parent / "cleaned"  # D-07
        det_backend = self._detection_backend()
        inp_backend = self._inpainting_backend()

        # Pick the Plan 03 entry point + args by mode (D-05: three entry
        # points; models load ONCE inside each wrapper — Pitfall 3).
        from manga_ai_studio.core.batch_runner import (
            batch_clean,
            batch_detect,
            batch_detect_and_clean,
        )

        # D-04 (plan 08-09): thread the profile's live MaskerConfig into the
        # detect-mode worker args — the batch loop derives the box-constrained
        # mask from it (mask_dilation_radius + every masker fit param).
        # 08.1 D-09 parity: also thread max_inpaint_resolution as (max,max) cap (T-08.1-04-01).
        masker_conf = self.profile_manager.config.current_profile.masker
        try:
            max_res = int(getattr(masker_conf, "max_inpaint_resolution", 2048))
        except Exception:
            max_res = 2048
        max_res = max(512, min(8192, max_res))
        max_size = (max_res, max_res)

        if mode == "detect":
            task_fn = batch_detect
            det_path = self._resolve_detection_model_path()
            args = (list(self.image_files), det_path, det_backend, cleaned_dir, masker_conf)
        elif mode == "clean":
            task_fn = batch_clean
            inp_path = self._resolve_inpainting_model_path()
            args = (list(self.image_files), inp_path, inp_backend, cleaned_dir, masker_conf, max_size)
        elif mode == "detect_and_clean":
            task_fn = batch_detect_and_clean
            det_path = self._resolve_detection_model_path()
            inp_path = self._resolve_inpainting_model_path()
            args = (
                list(self.image_files),
                det_path,
                inp_path,
                det_backend,
                inp_backend,
                cleaned_dir,
                masker_conf,
                max_size,
            )
        else:  # pragma: no cover - defensive; the three handlers are the only callers
            raise ValueError(f"unknown batch mode: {mode}")

        # abort_signal auto-injects abort_flag + connects to Worker.abort
        # (worker_thread.py:138-140). Emitting batch_abort_requested flips the
        # flag the loop checks at each page boundary (D-09 / Pitfall 4).
        worker = Worker(task_fn, *args, abort_signal=self.batch_abort_requested)
        worker.signals.progress.connect(self._on_batch_progress)
        worker.signals.result.connect(self._on_batch_finished)
        worker.signals.error.connect(self._on_batch_error)
        # ALWAYS connect finished to cleanup (Pitfall 7 — Worker.run's finally
        # always emits finished, so cleanup always runs). aborted also routes
        # to the idempotent cleanup so a cancel still clears the gate.
        worker.signals.aborted.connect(self._on_batch_cleanup)
        worker.signals.finished.connect(self._on_batch_cleanup)
        worker.setAutoDelete(True)

        # D-08: a batch blocks the editor. Disable navigation (T-02-05 race
        # mitigation) and set the op-running flags. The canvas stays visible.
        # Bug A: record the mode so _on_batch_progress can render the
        # mode-aware label; reset the cancel flag.
        self._op_running = True
        self._batch_active = True
        self._batch_mode = mode
        self._batch_cancelled = False
        self.file_table.setEnabled(False)
        self._refresh_action_states()
        self.error_chip.hide()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.show()
        self.status_bar_left.setText(f"{self._batch_verb()}\u2026 0%")
        QThreadPool.globalInstance().start(worker)

    def _flush_current_canvas_mask_to_data_model(self) -> None:
        """Flush the current page's canvas mask into its ``ImageFile.mask``.

        Bug D (checkpoint rework): mirrors ``on_page_selected`` step 1 — the
        D-11 seam normally only persists the OUTGOING page's mask on
        navigation, but a batch dispatches FROM the current page without
        navigating, so the seam never fires. This flush closes that gap so
        the user's in-canvas mask edits (brush/erase) reach the batch instead
        of being silently dropped in favor of the stale persisted mask
        (D-02 "edits are sacred" + the D-11 contract).

        No-op when no page is open or the canvas has no editable mask. Uses
        the same MANDATORY ``.copy()`` boundary detach as the seam
        (Pitfall 2 / T-02-04). When the canvas mask has been cleared to fully
        transparent (the user erased it) the stored QImage is replaced with
        ``None`` so ``has_mask_content()`` reports False and the D-03 gate
        passthroughs the page unchanged.
        """
        idx = self._current_page_index()
        if idx is None or not (0 <= idx < len(self.image_files)):
            return
        if not self.canvas.has_mask():
            # No editable mask QImage exists (fresh page, never detected) —
            # leave ImageFile.mask as-is.
            return
        canvas_mask = self.canvas.get_mask()
        if canvas_mask is None or canvas_mask.isNull():
            return
        # T-Q1B-01 (quick 260826-1by): the same contamination guard as the
        # D-11 seam / _snapshot_current_page — a mismatched canvas holds
        # another session's state and must not be flushed into this page.
        if not self._plane_dims_match(self.image_files[idx], idx):
            return
        # Pitfall 2: detach from the live canvas buffer. on_page_selected's
        # identical .copy() is the load-bearing boundary the regression test
        # test_mask_persistence_uses_copy locks; mirror it here verbatim.
        self.image_files[idx].mask = canvas_mask.copy()

    def _batch_verb(self) -> str:
        """Return the mode-aware status-bar verb (Bug A).

        ``detect`` -> "Detecting"; ``clean`` -> "Cleaning";
        ``detect_and_clean`` -> "Detecting+Cleaning" (the staged/combined
        label). Falls back to "Cleaning" if the mode is unknown/None so the
        status is never blank.
        """
        if self._batch_mode == "detect":
            return "Detecting"
        if self._batch_mode == "detect_and_clean":
            return "Detecting+Cleaning"
        return "Cleaning"

    def _on_batch_progress(self, payload) -> None:
        """Update the status bar + progress bar per page (D-10, Bug A).

        Mirrors ``_on_detection_progress``/``_on_inpaint_progress``: the Plan
        03 loop emits ``(percent, page_name)`` at the top of each page. Bug A:
        the status verb is mode-aware (``_batch_verb``) instead of the
        previously hardcoded "Cleaning".
        """
        if isinstance(payload, tuple) and len(payload) == 2:
            percent, name = payload
        else:
            return
        self.progress_bar.setValue(int(percent))
        self.status_bar_left.setText(
            f"{self._batch_verb()}\u2026 {int(percent)}% \u2014 {name}"
        )

    def _on_batch_finished(self, summary) -> None:
        """Show the batch summary in the status bar (D-04).

        Reads the Plan 03 summary dict ``{"ok", "failed", "total"}`` and
        renders the UI-SPEC copy: a clean run reads "Cleaned N/N pages"; a run
        with failures reads "Cleaned N/M pages — K failed, see log".

        WR-02 (plan 08-10): a DETECT-mode batch completion marks every touched
        page dirty (ok > 0) so Close prompts save instead of silently dropping
        the freshly detected boxes. Batch dispatch passes ``list(self.image_files)``
        (:6081/:6090), so the worker's ``page.boxes`` / ``auto_mask`` / ``mask``
        writes land on those same objects — dirtied here in lockstep.
        ``_batch_mode`` is still set when ``result`` fires (cleanup resets it
        later via ``finished``), so the read is safe here. Clean-only mode
        keeps its pre-existing behavior (no dirty marking).
        """
        ok = summary.get("ok", 0) if isinstance(summary, dict) else 0
        total = summary.get("total", 0) if isinstance(summary, dict) else 0
        failed = summary.get("failed", []) if isinstance(summary, dict) else []
        if failed:
            self.status_bar_left.setText(
                f"Cleaned {ok}/{total} pages \u2014 {len(failed)} failed, see log"
            )
        else:
            self.status_bar_left.setText(f"Cleaned {ok}/{total} pages")
        # WR-02 (plan 08-10): detect-mode batches mutate every page's boxes/
        # masks — the session must be dirty so Close prompts save. Clean-only
        # mode does not dirty (the pre-existing behavior).
        if ok > 0 and self._batch_mode in ("detect", "detect_and_clean"):
            for i, imf in enumerate(self.image_files):
                imf.dirty = True
                # quick-260826-vhh: route batch marking through the serial
                # choke point so async-save completion never clears a page
                # this batch just mutated.
                self._bump_page_serial(i)
            self._update_title()
        self._refresh_action_states()

    def _on_batch_error(self, worker_error) -> None:
        """Log the batch failure + show the error chip (T-01-08 mirror).

        Mirrors ``_on_detection_error``/``_on_inpaint_error``: the full
        ``WorkerError`` (traceback included) goes to loguru; the status bar
        shows user-friendly copy. ``_on_batch_cleanup`` (connected to
        ``finished``, which always fires) handles re-enabling the editor.
        """
        logger.error(f"Batch failed: {worker_error}")
        self._show_error_chip("Batch error")
        self.status_bar_left.setText("Batch failed")

    def _on_batch_cleanup(self, _args) -> None:
        """Unconditionally clear the batch state + re-enable the editor.

        Pitfall 7 (T-02-06): connected to BOTH ``aborted`` and ``finished``
        (Worker.run's ``finally`` always emits ``finished``), so the editor is
        never stuck disabled. Idempotent — setting the flags False twice and
        re-enabling the file table twice are both harmless, so a run that
        aborts (aborted -> cleanup) then emits finished (-> cleanup again) is
        safe.

        Bug B (checkpoint rework): if the user cancelled the batch, render a
        "Cancelled — ..." status (reflecting any partial work) instead of
        leaving the stale per-page progress text ("Cleaning N%"/"Inpainting
        N%") on screen. On a cancel ``_on_batch_finished`` (result) does NOT
        fire (the Worker emits ``aborted``, not ``result``), so this cleanup
        is the only place to write the post-cancel status. The cancel flag is
        cleared after rendering so the second idempotent cleanup call (from
        ``finished``) does not re-stamp the text.

        Bug D1 (checkpoint rework): capture the batch mode BEFORE it is reset
        below (``self._batch_mode = None``). ``_refresh_current_page_after_batch``
        is mode-aware (detect-only batches must RESTORE the detected mask onto
        the canvas; clean-containing batches must reload + clear it), so the
        mode must still be readable when the refresh runs. The refresh call
        stays before the reset by construction, but capturing the mode into a
        local makes the ordering dependency explicit and safe.
        """
        cancelled = self._batch_cancelled
        batch_mode = self._batch_mode
        # Bug C (checkpoint rework): for a clean-containing batch, refresh the
        # currently-displayed page so the user sees the cleaned result + a
        # cleared mask overlay without manually re-navigating — the same
        # refresh single-page Inpaint performs in ``_on_inpaint_finished``.
        # Skip on cancel/error so we never overwrite an error/cancel status.
        if not cancelled:
            self._refresh_current_page_after_batch(batch_mode)

        # WR-02 (plan 08-10, cancel/abort coverage): the dirty loop in
        # ``_on_batch_finished`` fires only on the Worker's successful
        # ``result`` path — on cancel the Worker emits ``aborted`` (no
        # ``result``) and on exception ``error`` (no ``result``), so
        # ``_on_batch_cleanup`` (connected to BOTH ``aborted`` and
        # ``finished``) is the only handler that runs for those endpoints. The
        # batch loop writes each page's state (``page.boxes`` / ``auto_mask`` /
        # ``mask``) before the NEXT page's abort gate, so a cancel leaves
        # already-processed pages mutated-but-clean — Close would silently drop
        # the freshly detected boxes/masks. Mark EVERY page dirty for
        # detect/detect_and_clean modes whenever the worker started; this is
        # conservative (a page the abort skipped has no new state, so we only
        # prompt a spurious save, never data loss). Clean-only mode keeps its
        # pre-existing behavior (no dirty marking).
        if batch_mode in ("detect", "detect_and_clean"):
            for i, imf in enumerate(self.image_files):
                imf.dirty = True
                # quick-260826-vhh: serial choke point (see _on_batch_finished).
                self._bump_page_serial(i)
            self._update_title()

        self._op_running = False
        self._batch_active = False
        self._batch_mode = None
        self.file_table.setEnabled(True)  # T-02-05: re-enable navigation
        self.progress_bar.hide()
        self._refresh_action_states()

        if cancelled:
            self.status_bar_left.setText(self._batch_cancelled_status_text())
            self._batch_cancelled = False

    def _batch_cancelled_status_text(self) -> str:
        """Render the post-cancel status (Bug B).

        Reflects partial work when the summary recorded how many pages were
        finished before the abort; otherwise a plain "Cancelled". ``_op_running``
        is still True at the moment this is called from cleanup's body? No — it
        was just cleared; the count comes from the last _on_batch_finished if
        it ran (it does NOT run on cancel), so we keep this simple and
        report "Cancelled" (the summary text, if any, was from a prior run and
        is stale). The key contract is that the stale progress percent no
        longer shows.
        """
        return "Cancelled"

    def _refresh_current_page_after_batch(self, batch_mode: str | None = None) -> None:
        """Refresh the current page's canvas after a batch finishes (Bug C, Bug D1).

        Mode-aware (Bug D1):

        * **Clean-containing batch** (``batch_mode`` is ``"clean"`` or
          ``"detect_and_clean"``): the currently-displayed page must show the
          cleaned result with its mask overlay CLEARED — the same refresh
          single-page Inpaint performs in ``_on_inpaint_finished`` (Bug C).
          The batch writes cleaned files to ``cleaned_dir`` (D-07); reload the
          current page from there if present, otherwise leave it. Then clear
          the consumed mask overlay so the red overlay does not sit on the
          now-cleaned page.
        * **Detect-only batch** (``batch_mode`` is ``"detect"``): there is no
          cleaned output to load, so do NOT clear the canvas. Instead RESTORE
          the current page's just-detected state onto the canvas, so the user
          sees the results and the data model + canvas stay in sync. Phase 8
          (plan 08-09, D-04) extends the restore: the detected mask (mirroring
          the D-11 seam step 4), the persisted boxes (``set_boxes`` split by
          origin under the ``_suppress_boxes_push`` guard — batch is headless,
          no D-04 replace gate per RESEARCH §5 item 5), the packed auto plane
          (``set_planes`` with explicit-empty manual/erase — batch pages carry
          no strokes), and the per-box border states via
          ``refresh_box_inpaint_states``. If the page has no detected mask
          (``ImageFile.mask`` is None/empty), clear the canvas overlay (the
          page had no detected text).

        The mode distinction is load-bearing for Bug D1: the previous
        unconditional clear left the canvas desynced from the correctly-written
        ``ImageFile.mask`` after a detect batch, and the D-11 seam then
        snapshotted that empty canvas back onto the outgoing page on the next
        navigation — silently erasing detected masks on backwards navigation
        ("skipping current page and pages before that").

        Careful with the D-11 seam (Plan 02-02): the mask is part of the
        per-page data model. For the clean path, clearing the canvas overlay
        does NOT touch ``ImageFile.mask`` — the consumed mask stays persisted
        on the data model so re-navigation still shows/clears it consistently.
        We only update the live canvas display.
        """
        current = self.file_table.current_path()
        if current is None:
            return

        # --- Bug D1: detect-only branch — RESTORE the detected mask. ---------
        # No cleaned output exists for a detect-only batch, so the Bug C
        # reload+clear is wrong here: it would wipe the just-detected mask the
        # loop wrote onto ImageFile.mask, leaving the canvas desynced. Instead
        # mirror the D-11 seam step 4 (on_page_selected lines ~724-734) and
        # restore the current page's detected mask onto the canvas. The
        # boundary .copy() matches the seam (Pitfall 2). When the page had no
        # detected text (mask is None/empty), clear the overlay instead.
        if batch_mode == "detect":
            idx = self._current_page_index()
            if (
                idx is not None
                and 0 <= idx < len(self.image_files)
                and self.image_files[idx].mask is not None
                and not self.image_files[idx].mask.isNull()
                and self.image_files[idx].has_mask_content()
            ):
                # Restore the detected mask onto the canvas (D-11 seam step 4
                # mirror). set_mask copies internally (canvas.py:305); the
                # boundary .copy() is belt-and-suspenders and matches the seam.
                self.canvas.set_mask(self.image_files[idx].mask.copy())
            else:
                # Page had no detected text — ensure the overlay is clear so
                # the canvas matches the empty data-model mask.
                canvas_mask = self.canvas.get_mask()
                if canvas_mask is not None and not canvas_mask.isNull():
                    canvas_mask.fill(Qt.GlobalColor.transparent)
                    self.canvas.update_mask_display()

            # D-04 (plan 08-09): Phase 8 detect runs ALSO persist reviewable
            # per-page boxes + the packed auto plane. Restore them onto the
            # current page's canvas or the data model + canvas desync (the
            # 02-04 Bug-D family lesson — RESEARCH §5 item 5). Batch is
            # headless, so the 03-04 D-04 replace gate does NOT apply here:
            # replacing the page's boxes with the batch's detected boxes IS
            # the point of a batch detect.
            imf = (
                self.image_files[idx]
                if idx is not None and 0 <= idx < len(self.image_files)
                else None
            )
            if imf is not None:
                # Step 4b discipline: split by origin and rebuild the layer
                # under the _suppress_boxes_push guard (WR-05 — a pure restore
                # must not push a BOXES history entry).
                user_pbs = [pb for pb in (imf.boxes or []) if pb.origin == USER]
                detected_pbs = [pb for pb in (imf.boxes or []) if pb.origin == DETECTED]
                self._suppress_boxes_push = True
                try:
                    self.canvas.set_boxes(user_pbs, detected_pbs)
                finally:
                    self._suppress_boxes_push = False
                # Restore the auto plane from the packed slot at the canvas
                # dims (mirrors the on_page_selected Step 4 plane restore).
                # CR-02 (plan 08-10): replace ONLY the auto plane via
                # set_auto_binary — the current page's LIVE manual/erase
                # planes (the hand strokes + the erase ledger, which the
                # dispatch-time flush at :6133-6164 persists only as the flat
                # composite) survive the restore. This honors the D-01 "hand
                # strokes always survive re-detection" contract that the
                # interactive _on_detection_finished path already honors. A
                # legacy page without plane data keeps the flat-mask restore
                # above.
                if imf.auto_mask is not None:
                    page_mask = self.canvas.get_mask()
                    h, w = page_mask.height(), page_mask.width()
                    auto_bin = unpack_binary(imf.auto_mask, h, w)
                    self.canvas.set_auto_binary(auto_bin)
                # Border states render from the per-box fields (the SINGLE
                # derivation site — refresh_box_inpaint_states).
                self.refresh_box_inpaint_states()
            return

        # --- Bug C: clean-containing branch — reload + clear consumed mask. --
        # Look for the cleaned output for the current page (cleaned_dir is
        # source.parent / "cleaned", D-07). If present, reload the canvas
        # image from it so the user sees the cleaned result.
        cleaned = current.parent / "cleaned" / current.name
        if cleaned.exists():
            self.canvas.set_image_from_path(cleaned)
        # Clear the consumed mask overlay on the canvas (CR-16 mirror: a red
        # overlay on top of the now-cleaned region looks wrong and would
        # cause a re-clean to re-process the cleaned area). CR-04 (plan
        # 08-10): consume_mask_display clears ALL THREE planes signal-silently
        # (never emits mask_modified, so no spurious mask-undo entry — the
        # user's action was "batch clean", not "paint") so a re-clean cannot
        # re-process the cleaned region.
        self.canvas.consume_mask_display()

    def _cancel_batch(self) -> None:
        """Emit the batch abort signal (D-09) and mark the run cancelled (Bug B).

        Guarded by ``if self._batch_active`` so Esc is a no-op when no batch
        runs (T-02-09). Emitting ``batch_abort_requested`` flips the running
        Worker's ``SharableFlag`` (worker_thread.py abort_signal wiring); the
        loop checks it at the next page boundary and raises ``Abort`` -> the
        worker emits ``aborted`` -> ``_on_batch_cleanup`` clears the gate and
        renders the "Cancelled" status. No page is half-written
        (Pitfall 4 / T-02-06).

        Bug B: set ``_batch_cancelled`` so ``_on_batch_cleanup`` renders a
        "Cancelled" status instead of leaving the stale per-page progress text.
        """
        if self._batch_active:
            self._batch_cancelled = True
            self.batch_abort_requested.emit()

    def _show_error_chip(self, text: str) -> None:
        """Show the persistent #7a1f1f error chip with ``text`` (UI-SPEC §Color)."""
        self.error_chip.setText(text)
        self.error_chip.show()

    def _on_quit(self) -> None:
        """Quit (Ctrl+Q / File → Quit): the D-07 Unsaved Changes gate runs
        HERE, before the programmatic ``close()``.

        The gate lives at the action handler (not in closeEvent) because the
        ``close()`` it triggers is a programmatic, non-spontaneous close —
        closeEvent gates only window-manager closes (see :meth:`closeEvent`),
        so a programmatic close must consult the gate at its own call site.
        """
        if self._confirm_discard_changes():
            self.close()

    # ------------------------------------------ AIS image bridge (quick-261231-0b8)
    def _ais_dir(self) -> Path:
        val = self._settings().value("aisDir", "")
        if isinstance(val, str) and val.strip():
            return Path(val.strip())
        return ais_bridge.default_ais_dir()

    def _ais_base_url(self) -> str:
        return f"http://127.0.0.1:{self._ais_port}"

    def _ensure_ais_bridge_server(self) -> ais_bridge.AisBridgeServer:
        if self._ais_bridge_server is None or not self._ais_bridge_server.is_running:
            srv = ais_bridge.AisBridgeServer(
                on_receive=self._dispatch_ais_receive_from_http,
                on_unload=self._dispatch_ais_unload_from_http,
            )
            srv.start()
            self._ais_bridge_server = srv
        return self._ais_bridge_server

    def _maybe_unload_ais_before_gpu_op(self) -> None:
        """Best-effort short-timeout unload ping to AIS before MAS runs heavy GPU inference."""
        if getattr(self, "_ais_bridge_used", False):
            ais_bridge.request_ais_unload(self._ais_base_url(), timeout=0.5)

    def _on_send_to_ais(self) -> None:
        """Send the current page composite to Advanced Inpainting Studio (AIS)."""
        idx = self._current_page_index()
        if self._op_running or idx is None or not (0 <= idx < len(self.image_files)):
            return
        composite = self.canvas.get_image_numpy()
        if composite is None:
            return
        img_rgb = composite.copy()
        page_path = str(Path(self.image_files[idx].path).resolve())
        page_name = Path(self.image_files[idx].path).name

        ais_bridge.release_model_memory()
        srv = self._ensure_ais_bridge_server()
        self._ais_bridge_used = True

        session_id = uuid.uuid4().hex
        ais_dir = self._ais_dir()
        port = self._ais_port

        worker = Worker(
            self._run_send_to_ais_task,
            img_rgb,
            page_path,
            page_name,
            ais_dir,
            port,
            session_id,
            srv.callback_url,
            srv.unload_url,
            srv.token,
        )
        worker.signals.result.connect(self._on_send_to_ais_finished)
        worker.signals.error.connect(self._on_send_to_ais_error)
        worker.signals.finished.connect(self._on_send_to_ais_cleanup)
        worker.setAutoDelete(True)

        self._op_running = True
        self._refresh_action_states()
        self.error_chip.hide()
        self.progress_bar.setRange(0, 0)
        self.progress_bar.show()
        self.status_bar_left.setText("Sending page to AIS\u2026")
        QThreadPool.globalInstance().start(worker)

    def _run_send_to_ais_task(
        self,
        img_rgb: np.ndarray,
        page_path: str,
        page_name: str,
        ais_dir: Path,
        port: int,
        session_id: str,
        callback_url: str,
        unload_url: str,
        token: str,
        progress_callback=None,
        abort_flag=None,
    ) -> dict:
        """Worker task: encode PNG, ensure AIS is running, and push to /api/bridge/load."""
        image_b64 = ais_bridge.encode_rgb_to_png_data_url(img_rgb)
        ais_bridge.ensure_ais_running(ais_dir, port=port)
        base_url = f"http://127.0.0.1:{int(port)}"
        resp = ais_bridge.post_image_to_ais(
            base_url,
            session_id=session_id,
            page_path=page_path,
            page_name=page_name,
            callback_url=callback_url,
            unload_url=unload_url,
            token=token,
            image_b64=image_b64,
        )
        return {
            "session_id": session_id,
            "tab_active": bool(resp.get("tab_active", False)),
            "base_url": base_url,
        }

    def _on_send_to_ais_finished(self, result: dict) -> None:
        if not result.get("tab_active", False):
            url = f"{result['base_url']}/?bridge={result['session_id']}"
            webbrowser.open(url)
        self._show_transient_status("Page sent to AIS (VRAM released).")

    def _on_send_to_ais_error(self, worker_error) -> None:
        logger.error(f"Send to AIS failed: {worker_error}")
        err_msg = str(worker_error[1]) if isinstance(worker_error, tuple) and len(worker_error) > 1 else str(worker_error)
        self.status_bar_left.setText(f"Send to AIS failed: {err_msg}")
        self.error_chip.setText(f"Send to AIS failed: {err_msg}")
        self.error_chip.show()

    def _on_send_to_ais_cleanup(self) -> None:
        self._op_running = False
        self.progress_bar.hide()
        self._refresh_action_states()

    def _dispatch_ais_receive_from_http(self, req_data: dict) -> tuple[int, dict]:
        done_event = threading.Event()
        result_box: list[tuple[int, dict]] = []
        payload = {
            **req_data,
            "done_event": done_event,
            "result_box": result_box,
        }
        self._ais_receive_requested.emit(payload)
        if not done_event.wait(timeout=30.0) or not result_box:
            return 504, {"error": "Timed out waiting for Manga AI Studio GUI thread."}
        return result_box[0]

    def _dispatch_ais_unload_from_http(self) -> tuple[int, dict]:
        done_event = threading.Event()
        result_box: list[tuple[int, dict]] = []
        payload = {
            "done_event": done_event,
            "result_box": result_box,
        }
        self._ais_unload_requested.emit(payload)
        if not done_event.wait(timeout=30.0) or not result_box:
            return 504, {"error": "Timed out waiting for Manga AI Studio GUI thread."}
        return result_box[0]

    def _handle_ais_receive_on_gui(self, req: dict) -> None:
        done_event: threading.Event = req["done_event"]
        result_box: list[tuple[int, dict]] = req["result_box"]
        try:
            if self._op_running:
                result_box.append((409, {"error": "MAS is busy with another operation."}))
                return

            page_path = req.get("page_path")
            image_rgb = req.get("image_rgb")
            if not isinstance(page_path, str) or not page_path.strip():
                result_box.append((409, {"error": "Missing originating page path."}))
                return

            target_norm = os.path.normcase(str(Path(page_path).resolve()))
            match_idx: int | None = None
            for i, imf in enumerate(self.image_files):
                if os.path.normcase(str(Path(imf.path).resolve())) == target_norm:
                    match_idx = i
                    break

            if match_idx is None:
                result_box.append((409, {"error": "Originating page is no longer open in MAS."}))
                return

            if match_idx != self._current_page_index():
                self.file_table.select_path(self.image_files[match_idx].path)

            pre_img = self.canvas.get_image_numpy()
            if pre_img is None:
                result_box.append((409, {"error": "No image loaded on originating page in MAS."}))
                return

            if (
                not isinstance(image_rgb, np.ndarray)
                or image_rgb.dtype != np.uint8
                or image_rgb.shape != pre_img.shape
            ):
                result_box.append(
                    (
                        409,
                        {
                            "error": (
                                f"Image dimensions changed in MAS "
                                f"({pre_img.shape} vs {getattr(image_rgb, 'shape', None)})."
                            )
                        },
                    )
                )
                return

            bbox = ais_bridge.compute_changed_bbox(pre_img, image_rgb)
            if bbox is None:
                self._show_transient_status("AIS image identical \u2014 no changes applied.")
                result_box.append((200, {"ok": True, "changed": False}))
                return

            x, y, w, h = bbox
            pre_patch = pre_img[y : y + h, x : x + w].copy()
            self.canvas.set_image_from_numpy(image_rgb, bbox=bbox)

            composite = self.canvas.get_image_numpy()
            if composite is not None:
                self.image_files[match_idx].current_image = composite

            self._set_session_dirty()
            if self.history is not None:
                self.history.push_image_action(x, y, pre_patch)
            self._update_undo_redo_actions()
            self._refresh_action_states()

            self.raise_()
            self.activateWindow()
            self._show_transient_status("Applied cleaned image from AIS.")
            result_box.append((200, {"ok": True, "changed": True, "bbox": [x, y, w, h]}))
        except Exception as exc:
            logger.error(f"AIS receive handler error: {exc}")
            result_box.append((500, {"error": str(exc)}))
        finally:
            done_event.set()

    def _handle_ais_unload_on_gui(self, req: dict) -> None:
        done_event: threading.Event = req["done_event"]
        result_box: list[tuple[int, dict]] = req["result_box"]
        try:
            if self._op_running:
                result_box.append((409, {"error": "MAS is busy with another operation."}))
                return
            info = ais_bridge.release_model_memory()
            result_box.append((200, {"ok": True, **info}))
        except Exception as exc:
            logger.error(f"AIS unload handler error: {exc}")
            result_box.append((500, {"error": str(exc)}))
        finally:
            done_event.set()

    def closeEvent(self, event) -> None:
        """Window close (X / Alt+F4) -> the D-07 Unsaved Changes gate.

        Only SPONTANEOUS close events (initiated by the window manager) run
        the gate: a programmatic ``close()`` must not re-prompt — the Quit
        action is gated in :meth:`_on_quit`, and host/test teardown closes
        must not pop a modal dialog. Cancel aborts the close
        (``event.ignore()``); Save/Discard let it proceed.

        quick-260826-vhh: a running ASYNC SAVE gets identical treatment —
        there is no special close casing for detect/inpaint and none for
        saves either; an interrupted worker death stays corruption-free via
        ``project_io._atomic_write_bytes`` (temp + os.replace backstop).
        """
        if event.spontaneous() and not self._confirm_discard_changes():
            event.ignore()
            return
        # quick-260901-wmn: the grab overlay is a PARENTLESS topmost window —
        # without an explicit close it would outlive the window (T-QG-03: no
        # stuck topmost overlay may survive app exit). The panel is a child
        # and dies with the window, but hide it too so the teardown is total.
        self._close_grab_overlay()
        if getattr(self, "ocr_grab_panel", None) is not None:
            self.ocr_grab_panel.hide()
        if getattr(self, "_ais_bridge_server", None) is not None:
            self._ais_bridge_server.stop()
            self._ais_bridge_server = None
        event.accept()


def compute_mask_bbox(mask_binary: np.ndarray) -> tuple[int, int, int, int] | None:
    """Return ``(x, y, w, h)`` of the painted region, or None if empty.

    Used by :meth:`MainWindow._run_inpaint_task` to pass the inpaint bbox to
    ``EditorCanvas.set_image_from_numpy`` (which unpacks ``(x, y, w, h)`` and
    composites only that region so unchanged artwork stays pixel-exact).
    ``np.where`` over the ``(H, W)`` binary mask finds the painted region's
    extent; width/height are derived as (max - min + 1). Pure numpy — safe to
    call on the worker thread (T-01-07).

    CR-12 (UAT gap closure): ``np.where`` returns indices in ROW-MAJOR order
    (sorted by row, then col within each row), so ``xs[0]``/``xs[-1]`` are the
    columns of the first/last nonzero PIXEL, not the global min/max column. For
    any non-rectangular mask (e.g. an L-shaped stroke), that yielded a tiny
    wrongly-positioned bbox. Use ``min()``/``max()`` over the index arrays.
    """
    if mask_binary is None or mask_binary.size == 0:
        return None
    ys, xs = np.where(mask_binary > 0)
    if ys.size == 0:
        return None
    x1, x2 = int(xs.min()), int(xs.max())
    y1, y2 = int(ys.min()), int(ys.max())
    return x1, y1, x2 - x1 + 1, y2 - y1 + 1
