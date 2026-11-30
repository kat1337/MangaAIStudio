"""quick-261129-upk — the Recent Fonts stack under the Inspector font selector.

Three layers are pinned here, bottom to top:

- **Model battery** — ``RecentFontsModel`` over a fake font source
  (``QStandardItemModel``): recents DATA changes at once while the ROWS wait
  for ``flush()``, section rows are unselectable and unmatchable, the MRU /
  cap / installed-only rules, and the family->row index staying honest when
  the font source changes (announced OR silent — Qt 6.10 rewrites a
  ``QFontComboBox``'s internal model with its signals blocked).
- **Combo stack** — a bare ``InspectorPanel``'s real ``RecentFontComboBox`` on
  the real font database, driven ONLY through the panel's settle protocol
  (``_settle_recent_fonts``): the current index sits on the Recent entry, the
  family appears in both sections, zero ``currentTextChanged`` leaks,
  closed-popup stepping never loops, section rows are inert to clicks.
- **Delegate** — the composing delegate forwards every family row to the base
  delegate and paints the section rows in the theme colors.

Families are ALWAYS chosen at runtime from ``QFontDatabase.families()`` — no
machine-specific family name is hard-coded. Zero-emission assertions count
slot calls directly: a blocked signal never reaches the slot, so any call is
a leak.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import (  # noqa: E402
    QFontDatabase,
    QStandardItem,
    QStandardItemModel,
)
from PySide6.QtWidgets import QApplication  # noqa: E402

from manga_ai_studio.core.box_model import PageBox  # noqa: E402
from manga_ai_studio.core.text_style import TextStyle  # noqa: E402
from manga_ai_studio.gui.inspector_panel import InspectorPanel  # noqa: E402
from manga_ai_studio.gui.recent_fonts import HEADER_TEXT, KIND_ROLE, RowKind, RecentFontsModel  # noqa: E402
from panelcleaner.structures import Box  # noqa: E402

# Fake font-list names (plain — never installed on a real machine).
_ALPHA, _BETA, _GAMMA, _DELTA = "Alpha", "Beta", "Gamma", "Delta"


# ---------------------------------------------------------------- helpers
def _families() -> list[str]:
    """The real font database's family list (never hard-coded)."""
    return list(QFontDatabase.families())


def _installed(count: int, skip: int = 0) -> list[str]:
    """``count`` installed family names, in font-list order, after ``skip``.

    Picked at runtime from the REAL font database. ``skip`` lets a test keep
    its picks OUT of the leading families (the closed-popup stepping test
    steps into the leading full-list rows, so its recents must not be there).
    """
    families = _families()
    assert len(families) >= skip + count, "the real font database must be populated"
    return list(families[skip : skip + count])


def _fake_source(names: tuple[str, ...] = (_ALPHA, _BETA, _GAMMA, _DELTA)) -> QStandardItemModel:
    """A font source standing in for the combo's internal family model."""
    source = QStandardItemModel()
    for name in names:
        source.appendRow(QStandardItem(name))
    return source


def _box(family: str) -> PageBox:
    """A user PageBox whose style uses ``family``."""
    pb = PageBox(box=Box(10, 20, 210, 120), origin="user")
    pb.style = TextStyle(font_family=family)
    return pb


class _Stack:
    """The PRODUCTION font stack of a bare ``InspectorPanel``.

    A real ``RecentFontComboBox`` on the real font database, the list model,
    the filter proxy, the composing delegate and the ``about_to_show_popup``
    wiring — exactly as the Inspector builds them (D5) — driven ONLY through
    the panel's real entry points (``load_box``, the filter keystroke, the
    popup). No commit handlers are wired, so ``currentTextChanged`` reaches
    only the listeners a test connects.
    """

    def __init__(self, qtbot) -> None:
        self.panel = InspectorPanel()
        qtbot.addWidget(self.panel)
        self.combo = self.panel.font_combo
        self.proxy = self.panel._font_proxy
        self.model = self.panel._font_list_model

    def load(self, family: str) -> None:
        """A box load: records the family (DATA), then settles on it."""
        self.panel.load_box(_box(family))

    def filter(self, text: str) -> None:
        """The production filter keystroke path."""
        self.panel.font_filter_edit.setText(text)

    def texts(self) -> list:
        return [self.proxy.data(self.proxy.index(r, 0)) for r in range(self.proxy.rowCount())]

    def kinds(self) -> list:
        return [self.proxy.data(self.proxy.index(r, 0), KIND_ROLE) for r in range(self.proxy.rowCount())]

    def kind_at(self, row: int):
        return self.proxy.data(self.proxy.index(row, 0), KIND_ROLE)

    def recent_rows_of(self, family: str) -> list[int]:
        """Every proxy row whose kind is RECENT and whose text is ``family``."""
        return [
            r
            for r in range(self.proxy.rowCount())
            if self.kind_at(r) is RowKind.RECENT and self.proxy.data(self.proxy.index(r, 0)) == family
        ]


def _leak_recorder(combo) -> list:
    """Count slot calls directly — a blocked signal never reaches the slot."""
    leaks: list = []
    combo.currentTextChanged.connect(lambda text: leaks.append(("text", text)))
    combo.currentIndexChanged.connect(lambda index: leaks.append(("index", index)))
    return leaks


# ===========================================================================
# Task 1 — the model stack + the settle protocol (session-scoped slice)
# ===========================================================================


def test_model_remember_is_data_only_until_flush() -> None:
    """``remember`` changes the recents DATA at once (one ``recents_changed``)
    and leaves the ROWS untouched; ``flush`` is the only thing that rebuilds
    the rows — header, the recents in MRU order, the divider, the full list."""
    model = RecentFontsModel(_fake_source())
    seen: list = []
    model.recents_changed.connect(seen.append)

    assert model.recent_families() == []
    assert model.rowCount() == 4
    assert [model.kind(r) for r in range(4)] == [RowKind.FAMILY] * 4

    assert model.remember(_BETA) is True
    assert model.recent_families() == [_BETA]
    assert model.rowCount() == 4, "recents DATA moves at once; the ROWS wait for flush()"
    assert seen == [[_BETA]], "one real change = exactly one recents_changed"

    assert model.flush() is True
    assert model.rowCount() == 7
    assert [model.kind(r) for r in range(7)] == [
        RowKind.HEADER,
        RowKind.RECENT,
        RowKind.SEPARATOR,
        RowKind.FAMILY,
        RowKind.FAMILY,
        RowKind.FAMILY,
        RowKind.FAMILY,
    ]
    assert model.data(model.index(1, 0)) == _BETA
    assert [model.data(model.index(r, 0)) for r in (3, 4, 5, 6)] == [
        _ALPHA, _BETA, _GAMMA, _DELTA,
    ], "the full list follows the divider in source order (the family is in BOTH sections)"

    assert model.flush() is False, "a second flush() with nothing pending is a no-op"
    assert seen == [[_BETA]]


def test_section_rows_are_unselectable_and_unmatchable() -> None:
    """The header and the divider carry ``NoItemFlags`` and NO
    Display/EditRole text — ``findText`` can never match them and they can
    never become ``currentText()`` (the WR-01 / T-07-18 free-text gate is
    unchanged by construction). The kind rides ``KIND_ROLE``; the header's
    accessible text is the only user-facing string."""
    model = RecentFontsModel(_fake_source())
    model.remember(_DELTA)
    model.flush()

    header, recent, separator = (model.index(r, 0) for r in range(3))
    for section in (header, separator):
        assert model.flags(section) == Qt.ItemFlag.NoItemFlags
        assert model.data(section, Qt.ItemDataRole.DisplayRole) is None
        assert model.data(section, Qt.ItemDataRole.EditRole) is None
    assert model.data(header, KIND_ROLE) is RowKind.HEADER
    assert model.data(separator, KIND_ROLE) is RowKind.SEPARATOR
    assert model.data(recent, KIND_ROLE) is RowKind.RECENT
    assert model.data(header, Qt.ItemDataRole.AccessibleTextRole) == "Recent"
    assert model.data(separator, Qt.ItemDataRole.AccessibleTextRole) is None
    # The recent row keeps the source row's selectable flags (it IS a row).
    assert model.flags(recent) & Qt.ItemFlag.ItemIsEnabled

    texts = [model.data(model.index(r, 0)) for r in range(model.rowCount())]
    assert HEADER_TEXT not in texts, "the header label must not be matchable text"


def test_combo_settle_anchors_on_the_recent_entry(qtbot) -> None:
    """UPK-02 / UPK-03 on the real stack: after ``settle(A)`` the combo's
    current index IS ``findText(A)`` — the FIRST match, i.e. the Recent row —
    the text is A, and A is present exactly TWICE in the proxy (the Recent
    row first, the full-list row after the divider)."""
    (a,) = _installed(1)
    stack = _Stack(qtbot)
    combo, proxy = stack.combo, stack.proxy
    family_count = len(_families())
    assert proxy.rowCount() == family_count, "a fresh stack shows no section rows"

    stack.load(a)

    assert stack.texts().count(a) == 2, "the current family is in BOTH sections"
    recent_row = combo.findText(a)
    assert recent_row == 1, "findText returns the FIRST match — the Recent row"
    assert stack.kind_at(recent_row) is RowKind.RECENT
    full_rows = [r for r in range(proxy.rowCount()) if proxy.data(proxy.index(r, 0)) == a]
    assert full_rows[0] == recent_row
    assert stack.kind_at(full_rows[1]) is RowKind.FAMILY
    assert full_rows[1] > 2, "the full-list row sits below the divider"

    assert combo.currentIndex() == combo.findText(a)
    assert combo.currentText() == a
    assert proxy.rowCount() == family_count + 3


def test_mru_reorder_keeps_text_and_index(qtbot) -> None:
    """UPK-03 under MRU churn: settle(B) then settle(A) leaves the index on
    row 1 — A's RECENT row — with the text still A (P-2: an unblocked reorder
    would flip the displayed family)."""
    a, b = _installed(2)
    stack = _Stack(qtbot)
    combo = stack.combo

    stack.load(b)
    assert combo.currentIndex() == combo.findText(b) == 1
    assert combo.currentText() == b

    stack.load(a)
    assert combo.currentIndex() == 1, "the anchor moves to A's RECENT row"
    assert combo.currentText() == a
    assert stack.model.recent_families() == [a, b]
    assert stack.texts()[1:3] == [a, b], "Recent rows follow MRU order (most recent first)"


def test_zero_emissions_across_settles(qtbot) -> None:
    """T-upk-03: a spy on ``currentTextChanged`` AND ``currentIndexChanged``
    sees ZERO calls across every settle, an MRU reorder, filter set and
    filter clear, and popup show/hide. Each of those resets the combo's
    model, which would otherwise leak a text change (P-3) — and a text
    change is a LIVE font commit in the Inspector."""
    a, b = _installed(2)
    stack = _Stack(qtbot)
    combo = stack.combo
    leaks = _leak_recorder(combo)

    stack.load(a)
    stack.load(b)          # MRU reorder: b moves to the front, a drops to row 2
    stack.load(a)          # ...and back
    stack.filter(a)        # filter set
    stack.filter("")       # filter clear
    stack.panel.show()
    QApplication.processEvents()
    combo.showPopup()      # about_to_show_popup -> settle, then Qt shows it
    popup_shown = combo.view().window().isVisible()
    combo.hidePopup()
    QApplication.processEvents()

    assert leaks == [], f"row/filter/popup activity leaked {leaks} through the font combo"
    assert combo.currentIndex() == combo.findText(a)
    assert combo.currentText() == a
    assert popup_shown is True, "the popup really opened (the show/hide leg ran)"
