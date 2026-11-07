"""Shared pytest fixtures for Manga AI Studio.

Establishes the Wave 0 test infrastructure (VALIDATION.md §Wave 0 Requirements):
- ``pytest.importorskip("PySide6")`` so GUI-adjacent imports skip cleanly where
  PySide6 is unavailable (e.g. CI without Qt).
- ``default_profile`` / ``tmp_config_dir`` / ``profile_manager`` fixtures for
  config round-trip tests.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

# Headless test rendering (quick-261104-nar follow-up): the suite runs real
# PySide6 windows — dialogs, the canvas, the Curves overlay — and onscreen
# mapping steals focus and covers the desktop while the suite runs, making
# the machine effectively unusable. The offscreen platform renders to
# surfaces instead: tests assert state (never visibility, per house law) so
# behavior is unchanged, and Qt's offscreen clipboard is in-process, which
# REMOVES the OS OpenClipboard contention behind the flaky clipboard family.
# Set QT_QPA_PLATFORM=windows in the environment to run a suite ON the real
# desktop when a platform-interaction bug is itself under investigation
# (setdefault respects a pre-set value).
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# The offscreen platform uses Qt's generic font database, which starts
# EMPTY on Windows ("Cannot find font directory … Qt no longer ships
# fonts") — every QFontInfo resolves to -1, QFontDatabase.families() is
# empty, and text renders with fallback glyphs, breaking all rendering-
# fidelity pins. Point the generic database at the real Windows fonts so
# offscreen resolves the SAME families the desktop does.
os.environ.setdefault(
    "QT_QPA_FONTDIR",
    os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"),
)

# GUI smoke tests (tests/test_gui_canvas.py) import PySide6; guard at module
# level so collection degrades gracefully on Qt-less environments.
pytest.importorskip("PySide6")


def pytest_configure(config: pytest.Config) -> None:
    """Register the needs-real-platform marker (headless rendering policy).

    ``needs_real_platform`` marks tests that pin behavior the offscreen
    platform fundamentally cannot provide: Windows system fonts shipping
    as .ttc collections (the generic freetype database cannot load them —
    FT_New_Face error 2) and rasterizer-fidelity pixel comparisons
    (freetype antialiasing differs measurably from the onscreen engine).
    Marked tests are SKIPPED under QT_QPA_PLATFORM=offscreen and run on
    the real desktop (QT_QPA_PLATFORM=windows).
    """
    config.addinivalue_line(
        "markers",
        "needs_real_platform: test depends on the real Windows font/raster "
        "engine; skipped under the offscreen test platform",
    )


def pytest_collection_modifyitems(
    config: pytest.Config, items: list[pytest.Item]
) -> None:
    if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
        return
    skip_real_platform = pytest.mark.skip(
        reason="needs the real Windows font engine / rasterizer "
        "(offscreen cannot load .ttc system fonts and its antialiasing "
        "differs from the onscreen rasterizer)"
    )
    for item in items:
        if "needs_real_platform" in item.keywords:
            item.add_marker(skip_real_platform)

from panelcleaner.config import Profile  # noqa: E402

from manga_ai_studio.config.profile_manager import ProfileManager  # noqa: E402


@pytest.fixture()
def default_profile() -> Profile:
    """A fresh default PanelCleaner ``Profile``."""
    return Profile()


@pytest.fixture()
def tmp_config_dir(tmp_path: Path) -> Path:
    """An isolated writable directory for profile/config files."""
    return tmp_path


@pytest.fixture()
def profile_manager(tmp_config_dir: Path) -> ProfileManager:
    """A ``ProfileManager`` rooted in the per-test config directory."""
    return ProfileManager(tmp_config_dir)
