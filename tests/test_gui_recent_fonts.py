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

from PySide6.QtCore import (  # noqa: E402
    QEvent,
    QRegularExpression,
    QRect,
    QSize,
    Qt,
)
from PySide6.QtGui import (  # noqa: E402
    QColor,
    QFont,
    QFontDatabase,
    QFontMetrics,
    QImage,
    QPainter,
    QStandardItem,
    QStandardItemModel,
)
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QAbstractItemDelegate,
    QApplication,
    QStyleOptionViewItem,
)

from manga_ai_studio.core.box_model import PageBox  # noqa: E402
from manga_ai_studio.core.text_style import TextStyle  # noqa: E402
from manga_ai_studio.gui import theme  # noqa: E402
from manga_ai_studio.gui.inspector_panel import InspectorPanel  # noqa: E402
from manga_ai_studio.gui.recent_fonts import (  # noqa: E402
    HEADER_TEXT,
    KIND_ROLE,
    MAX_RECENT_FONTS,
    RowKind,
    RecentFontsDelegate,
    RecentFontsFilterProxy,
    RecentFontsModel,
)
from panelcleaner.structures import Box  # noqa: E402

# A family name that can never be installed (the installed-only rule).
_NOT_INSTALLED = "MAS Not Installed 261129-upk"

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


# ===========================================================================
# Task 2 — edge pins: MRU / eviction, silent font-source changes, proxy
# symmetry, closed-popup stepping, inert section rows, delegate forwarding
# ===========================================================================


def _text_rows(model: RecentFontsModel) -> list:
    return [model.data(model.index(r, 0)) for r in range(model.rowCount())]


def _source_texts(source: QStandardItemModel) -> list:
    return [source.data(source.index(r, 0)) for r in range(source.rowCount())]


def _assert_rows_track_source(model: RecentFontsModel, source: QStandardItemModel) -> None:
    """Every non-section row maps to its OWN text: the recents in MRU order
    under the header, then the WHOLE source list in source order — so a
    Recent row can never be forwarded to another family's row."""
    recents = model.recent_families()
    families = source.rowCount()
    kinds = [model.kind(r) for r in range(model.rowCount())]
    texts = _text_rows(model)
    if recents:
        assert kinds == (
            [RowKind.HEADER]
            + [RowKind.RECENT] * len(recents)
            + [RowKind.SEPARATOR]
            + [RowKind.FAMILY] * families
        )
        assert texts[1 : 1 + len(recents)] == recents
        assert texts[len(recents) + 2 :] == _source_texts(source)
    else:
        assert kinds == [RowKind.FAMILY] * families
        assert texts == _source_texts(source)


def test_model_mru_and_eviction_cap() -> None:
    """A-2 / A-6: at most ``MAX_RECENT_FONTS`` (8), the newest first and the
    oldest evicted; re-remembering an existing family moves it to the front
    without growing, and re-remembering the one that is already the most
    recent changes nothing — no second ``recents_changed``."""
    names = tuple(f"Family {i}" for i in range(9))
    model = RecentFontsModel(_fake_source(names))
    seen: list = []
    model.recents_changed.connect(seen.append)

    for name in names:  # nine families, the oldest remembered first
        assert model.remember(name) is True
    recents = model.recent_families()
    assert MAX_RECENT_FONTS == 8
    assert recents == list(reversed(names[1:])), "8 kept, the newest first, the oldest evicted"
    assert seen[-1] == recents

    count = len(seen)
    assert model.remember(names[2]) is True
    assert model.recent_families() == [names[2]] + list(reversed(names[3:])) + [names[1]], (
        "moved to the front; the tail entry survives; never grows past the cap"
    )
    assert len(model.recent_families()) == MAX_RECENT_FONTS
    assert len(seen) == count + 1

    count = len(seen)
    assert model.remember(names[2]) is False, "already the most recent"
    assert model.recent_families()[0] == names[2]
    assert len(seen) == count, "no second recents_changed when nothing changed"


def test_model_rejects_empty_and_uninstalled() -> None:
    """A-7: an empty family and a family the font list does not hold are
    never recorded — False, no dirty flag (``flush`` stays a no-op), no
    emission."""
    model = RecentFontsModel(_fake_source())
    seen: list = []
    model.recents_changed.connect(seen.append)

    assert model.is_installed(_NOT_INSTALLED) is False
    assert model.remember("") is False
    assert model.remember(_NOT_INSTALLED) is False
    assert model.remember(None) is False
    assert model.recent_families() == []
    assert model.flush() is False, "no dirty flag was set"
    assert model.rowCount() == 4
    assert seen == []


def test_model_seed_is_silent_and_deduplicating() -> None:
    """The startup seed replaces the recents silently: installed ``str``
    values only (first occurrence wins, capped at 8), never an emission. The
    rows still wait for ``flush``."""
    seen: list = []
    source = _fake_source()
    model = RecentFontsModel(source)
    model.recents_changed.connect(seen.append)
    assert model.set_recent_families([_BETA, _NOT_INSTALLED, _BETA, _DELTA, 7, None, ""]) == [
        _BETA, _DELTA,
    ]
    assert model.recent_families() == [_BETA, _DELTA]
    assert model.rowCount() == 4, "rows still wait for flush()"
    assert model.flush() is True
    _assert_rows_track_source(model, source)

    names = tuple(f"Family {i}" for i in range(9))
    capped = RecentFontsModel(_fake_source(names))
    capped.recents_changed.connect(seen.append)
    assert capped.set_recent_families(names) == list(names[:MAX_RECENT_FONTS]), "the seed is capped"
    assert seen == [], "a seed never announces itself"


def test_model_source_row_added_keeps_mappings() -> None:
    """A font that appears in the source — ANNOUNCED or SILENT — is
    installed at once and every row keeps mapping to its own text. Qt 6.10
    rewrites a ``QFontComboBox``'s internal model with its signals blocked,
    so a row inserted above the recents shifts their source rows: a cached
    index that is not verified against the live list would forward a Recent
    row to the wrong family."""
    source = _fake_source()
    model = RecentFontsModel(source)
    announced: list = []
    model.font_list_changed.connect(lambda: announced.append("changed"))
    model.remember(_GAMMA)
    model.remember(_BETA)  # recents [Beta, Gamma]
    model.flush()
    _assert_rows_track_source(model, source)
    assert model.is_installed("Epsilon") is False

    # Announced: the source emits rowsInserted -> the owner re-settles.
    source.appendRow(QStandardItem("Epsilon"))
    assert announced == ["changed"]
    assert model.is_installed("Epsilon") is True
    assert model.flush() is True
    _assert_rows_track_source(model, source)

    # Silent: a row inserted ABOVE the recents (their source rows shift).
    source.blockSignals(True)
    source.insertRow(0, QStandardItem("Aardvark"))
    source.blockSignals(False)
    assert announced == ["changed"], "nothing was announced"
    assert source.data(source.index(1, 0)) == _ALPHA, "Beta's old source row now holds Alpha"
    # FIRST, before anything else runs: a Recent row forwards its own family.
    # The cached index is verified where it is used — an open popup paints
    # before anything else re-checks the list's shape.
    assert model.data(model.index(1, 0)) == _BETA
    assert model.data(model.index(2, 0)) == _GAMMA
    assert model.is_installed("Aardvark") is True, "noticed from the live list"
    assert model.flush() is True, "the silent change is applied at the next flush"
    _assert_rows_track_source(model, source)

    # Silent APPEND below every recent: no recent's row moved, but the list
    # grew — the next flush must still re-lay the rows so the view learns the
    # new family.
    source.blockSignals(True)
    source.appendRow(QStandardItem("Zeta"))
    source.blockSignals(False)
    assert announced == ["changed"], "nothing was announced"
    assert model.flush() is True
    _assert_rows_track_source(model, source)


def test_model_source_row_removed_drops_recent() -> None:
    """A recent whose family leaves the font list is dropped (one
    ``recents_changed`` with the pruned list) and the rows follow — for an
    announced removal, a silent one, and a silent same-shape swap (count,
    first and last family unchanged) that only the per-lookup verification
    can notice."""
    source = _fake_source()
    model = RecentFontsModel(source)
    recents_seen: list = []
    announced: list = []
    model.recents_changed.connect(recents_seen.append)
    model.font_list_changed.connect(lambda: announced.append("changed"))
    model.remember(_BETA)
    model.remember(_GAMMA)  # recents [Gamma, Beta]
    model.flush()
    recents_seen.clear()

    # Announced (rowsRemoved): dropped at once, the owner is told.
    source.removeRow(1)  # Beta
    assert model.recent_families() == [_GAMMA]
    assert recents_seen == [[_GAMMA]]
    assert announced == ["changed"]
    assert model.flush() is True
    _assert_rows_track_source(model, source)
    assert _source_texts(source) == [_ALPHA, _GAMMA, _DELTA]

    # Silent (signals blocked): nothing announced; the next flush sees the
    # changed list shape, drops the recent and re-lays the rows.
    recents_seen.clear()
    source.blockSignals(True)
    source.removeRow(1)  # Gamma — a recent
    source.blockSignals(False)
    assert announced == ["changed"], "nothing was announced"
    assert model.recent_families() == [_GAMMA], "nothing dropped before the flush"
    assert model.flush() is True
    assert model.recent_families() == []
    assert recents_seen == [[]]
    _assert_rows_track_source(model, source)
    assert _source_texts(source) == [_ALPHA, _DELTA]

    # Same-shape silent swap: a recent returns in the middle while the
    # count, first and last family stay the same.
    model.remember(_DELTA)
    model.flush()
    recents_seen.clear()
    source.blockSignals(True)
    source.removeRow(1)  # Delta leaves...
    source.insertRow(1, QStandardItem("Kappa"))  # ...another family takes its row
    source.blockSignals(False)
    assert model.flush() is True, "the verified lookup still notices the recent is gone"
    assert model.recent_families() == []
    assert recents_seen == [[]]
    _assert_rows_track_source(model, source)


def test_model_proxy_symmetric_with_chrome_rule() -> None:
    """A-5 / D3: for every filter a family is in the proxy TWICE (Recent +
    full list) when it is recent and matches, ONCE when it only matches,
    NEVER otherwise — case-insensitively; the header + divider are present
    iff some recent matches. The oracle is a plain lowercase substring test,
    independent of the proxy's regular expression."""
    names = ("Alpha", "Alpha Pro", "Beta", "Gamma", "Gamma Bold", "Delta")
    model = RecentFontsModel(_fake_source(names))
    model.remember(_GAMMA)
    model.remember(_BETA)  # recents [Beta, Gamma]
    model.flush()
    proxy = RecentFontsFilterProxy()
    proxy.setSourceModel(model)
    proxy.setFilterKeyColumn(0)
    proxy.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)

    for query in ("", "a", "ALP", "bEtA", "gamm", "pro bold", _NOT_INSTALLED):
        proxy.setFilterRegularExpression(
            QRegularExpression(
                QRegularExpression.escape(query),
                QRegularExpression.PatternOption.CaseInsensitiveOption,
            )
        )
        texts = [proxy.data(proxy.index(r, 0)) for r in range(proxy.rowCount())]
        kinds = [proxy.data(proxy.index(r, 0), KIND_ROLE) for r in range(proxy.rowCount())]
        for family in names:
            hit = query.lower() in family.lower()
            expected = (2 if family in (_BETA, _GAMMA) else 1) if hit else 0
            assert texts.count(family) == expected, (query, family, texts)

        matching = [f for f in names if query.lower() in f.lower()]
        shown_recents = [f for f in (_BETA, _GAMMA) if f in matching]
        if shown_recents:
            assert kinds == (
                [RowKind.HEADER]
                + [RowKind.RECENT] * len(shown_recents)
                + [RowKind.SEPARATOR]
                + [RowKind.FAMILY] * len(matching)
            ), (query, kinds)
            assert texts[1 : 1 + len(shown_recents)] == shown_recents, "MRU order survives filtering"
            assert texts[len(shown_recents) + 2 :] == matching, "the full list, in source order"
        else:
            assert RowKind.HEADER not in kinds and RowKind.SEPARATOR not in kinds, (
                "no recent matches -> the whole section is hidden"
            )
            assert set(kinds) <= {RowKind.FAMILY}


def test_closed_popup_stepping_never_loops(qtbot) -> None:
    """P-6 / A-8: with the popup closed every Down is a LIVE commit (the
    panel records the family at once), but the ROWS only re-order at the
    next settle — so stepping can never bounce between two recents. Down
    steps through the other recent, skips the divider, and walks on into
    the full list; Up skips the divider on the way back. The next popup
    opens on the RECENT row of the family the cursor rests on."""
    full = _families()
    a, b = _installed(2, skip=3)  # not among the first three full-list rows
    stack = _Stack(qtbot)
    combo = stack.combo
    stack.load(b)
    stack.load(a)  # recents [a, b]; anchored on a (row 1)
    # The commit path's recording half (MainWindow reloads; the panel records).
    combo.currentTextChanged.connect(stack.model.remember)

    stepped = []
    for _ in range(4):
        QTest.keyClick(combo.lineEdit(), Qt.Key.Key_Down)
        stepped.append(combo.currentText())
    assert stepped == [b, full[0], full[1], full[2]], (
        "the other recent, then on through the full list — a is never returned to"
    )
    assert stack.model.recent_families() == [full[2], full[1], full[0], b, a], (
        "recents DATA follows the commits in MRU order"
    )

    # Back up through the full list to its first row, then one more Up skips
    # the divider and lands on the recent row ABOVE it.
    for expected in (full[1], full[0]):
        QTest.keyClick(combo.lineEdit(), Qt.Key.Key_Up)
        assert combo.currentText() == expected
    assert combo.currentIndex() == 4, "the first full-list row"
    QTest.keyClick(combo.lineEdit(), Qt.Key.Key_Up)
    assert combo.currentText() == b
    assert combo.currentIndex() == 2, "the divider (row 3) was skipped"
    QTest.keyClick(combo.lineEdit(), Qt.Key.Key_Up)
    assert combo.currentText() == a
    assert combo.currentIndex() == 1

    # The next popup opens on the RECENT row of the family the cursor rests
    # on (the rows re-order only NOW — at this settle).
    stack.panel.show()
    QApplication.processEvents()
    combo.showPopup()
    assert stack.model.recent_families()[0] == a
    assert combo.currentIndex() == combo.findText(a) == 1
    assert stack.kind_at(1) is RowKind.RECENT
    assert combo.view().currentIndex().row() == 1
    combo.hidePopup()
    QApplication.processEvents()
    assert stack.texts()[1:3] == [a, b], "the rows took the MRU order at the settle"

    # No looping at the far end either: pressing Down past the whole list,
    # the index only ever advances — it never comes back to a row it left.
    visited = [combo.currentIndex()]
    wrapped = False
    for _ in range(combo.count() + 3):
        QTest.keyClick(combo.lineEdit(), Qt.Key.Key_Down)
        index = combo.currentIndex()
        if index == visited[-1]:
            continue  # pinned at the far end
        wrapped = wrapped or index in visited
        visited.append(index)
    assert not wrapped, f"Down wrapped back to a row it had left: {visited[-3:]}"


class _RecordingDelegate(QAbstractItemDelegate):
    """A base delegate that only records which row each callback saw."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: list = []

    def paint(self, painter, option, index) -> None:
        self.calls.append(("paint", index.row()))

    def sizeHint(self, option, index) -> QSize:
        self.calls.append(("sizeHint", index.row()))
        return QSize(11, 17)

    def editorEvent(self, event, model, option, index) -> bool:
        self.calls.append(("editorEvent", index.row()))
        return True

    def helpEvent(self, event, view, option, index) -> bool:
        self.calls.append(("helpEvent", index.row()))
        return True


def _is_blend_of(color, bg: QColor, fg: QColor) -> bool:
    """True iff ``color`` lies on the bg -> fg line (an antialiased edge)."""
    alphas = []
    for channel in ("red", "green", "blue"):
        lo, hi, value = getattr(bg, channel)(), getattr(fg, channel)(), getattr(color, channel)()
        if hi == lo:
            if abs(value - lo) > 2:
                return False
            continue
        alphas.append((value - lo) / (hi - lo))
    return bool(alphas) and max(alphas) - min(alphas) <= 0.04


def test_delegate_forwards_and_paints_sections(qapp) -> None:
    """D4 / P-4: the composing delegate forwards paint / sizeHint /
    editorEvent / helpEvent to the base for RECENT and FAMILY rows and never
    for section rows. Section size hints are the header's (text height + 8)
    and 9px. Painting a HEADER and a SEPARATOR row uses ONLY theme.TEXT_MUTED
    and theme.DIVIDER — exact ink pixels exist and every other pixel is a
    blend toward the background (no antialiasing of a different color)."""
    model = RecentFontsModel(_fake_source())
    model.remember(_BETA)
    model.flush()
    recording = _RecordingDelegate()
    delegate = RecentFontsDelegate(recording)  # no combo parent -> no viewport
    option = QStyleOptionViewItem()
    option.font = QApplication.font()
    option.rect = QRect(0, 0, 120, 20)
    image = QImage(120, 20, QImage.Format.Format_RGB32)
    painter = QPainter(image)

    for row in range(model.rowCount()):
        index = model.index(row, 0)
        delegate.paint(painter, option, index)
        delegate.sizeHint(option, index)
        delegate.editorEvent(QEvent(QEvent.Type.MouseButtonPress), model, option, index)
        delegate.helpEvent(QEvent(QEvent.Type.ToolTip), None, option, index)
    painter.end()
    for name in ("paint", "sizeHint", "editorEvent", "helpEvent"):
        rows = sorted(r for kind, r in recording.calls if kind == name)
        assert rows == [1, 3, 4, 5, 6], f"{name} must be forwarded for RECENT + FAMILY rows only"
    assert delegate.sizeHint(option, model.index(3, 0)) == QSize(11, 17), "a family row keeps the base's hint"

    label_font = QFont(option.font)
    label_font.setPixelSize(12)
    label_font.setWeight(QFont.Weight.DemiBold)
    assert delegate.sizeHint(option, model.index(0, 0)) == QSize(0, QFontMetrics(label_font).height() + 8)
    assert delegate.sizeHint(option, model.index(2, 0)) == QSize(0, 9)

    background = QColor(1, 2, 3)

    def painted(row: int, height: int) -> QImage:
        img = QImage(80, height, QImage.Format.Format_RGB32)
        img.fill(background)
        paint_option = QStyleOptionViewItem()
        paint_option.font = option.font
        paint_option.rect = QRect(0, 0, 80, height)
        p = QPainter(img)
        delegate.paint(p, paint_option, model.index(row, 0))
        p.end()
        return img

    def colors(img: QImage) -> dict:
        """Every painted color, keyed by its #rrggbb name (QColor is
        unhashable; the images are opaque RGB)."""
        found = {}
        for x in range(img.width()):
            for y in range(img.height()):
                c = img.pixelColor(x, y)
                found[c.name()] = c
        return found

    header = painted(0, 40)
    header_colors = colors(header)
    assert theme.TEXT_MUTED.name() in header_colors, "the label is painted in exactly theme.TEXT_MUTED"
    others = [
        c for name, c in header_colors.items()
        if name not in (background.name(), theme.TEXT_MUTED.name())
    ]
    assert others and all(_is_blend_of(c, background, theme.TEXT_MUTED) for c in others), (
        f"only antialiased blends of the background and TEXT_MUTED, got {sorted(c.name() for c in others)}"
    )

    divider = painted(2, 9)
    divider_colors = colors(divider)
    assert theme.DIVIDER.name() in divider_colors, "the line is painted in exactly theme.DIVIDER"
    assert set(divider_colors) <= {background.name(), theme.DIVIDER.name()}
    ink_rows = {
        y for x in range(80) for y in range(9)
        if divider.pixelColor(x, y).name() == theme.DIVIDER.name()
    }
    assert ink_rows == {4}, "one 1px line, centered in the 9px row"


def test_section_rows_inert_to_clicks(qtbot) -> None:
    """P-5 / D4: with the popup open, a click on the header and on the
    divider leaves the text, the index and the popup exactly as they were —
    the popup stays open and nothing is emitted. Without the viewport guard
    Qt closes the popup and emits ``activated``."""
    (a,) = _installed(1)
    stack = _Stack(qtbot)
    combo = stack.combo
    stack.load(a)
    stack.panel.show()
    QApplication.processEvents()
    leaks = _leak_recorder(combo)
    combo.showPopup()
    popup = combo.view().window()
    assert popup.isVisible()
    view = combo.view()
    before = (combo.currentText(), combo.currentIndex())
    assert before == (a, 1)

    for section_row, kind in ((0, RowKind.HEADER), (2, RowKind.SEPARATOR)):
        index = view.model().index(section_row, 0)
        assert stack.kind_at(section_row) is kind
        QTest.mouseClick(
            view.viewport(),
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
            view.visualRect(index).center(),
        )
        QApplication.processEvents()
        assert (combo.currentText(), combo.currentIndex()) == before
        assert popup.isVisible(), f"a click on the {kind.name} row must not close the popup"

    assert leaks == []
    combo.hidePopup()


def test_popup_hook_fires_before_show_and_header_unmatchable(qtbot) -> None:
    """D4 / D1: ``about_to_show_popup`` fires exactly once per ``showPopup``
    and BEFORE the popup is visible (the owner settles in that window); with
    recents shown, ``findText('Recent')`` is -1 while ``findText(F)`` is F's
    RECENT row."""
    (a,) = _installed(1)
    stack = _Stack(qtbot)
    combo = stack.combo
    stack.load(a)
    stack.panel.show()
    QApplication.processEvents()
    seen: list = []
    combo.about_to_show_popup.connect(
        lambda: seen.append(combo.view().window().isVisible())
    )

    combo.showPopup()
    assert seen == [False], "fired once, before the popup was visible"
    assert combo.view().window().isVisible()
    combo.hidePopup()
    QApplication.processEvents()

    combo.showPopup()
    assert seen == [False, False], "exactly once per showPopup"
    combo.hidePopup()

    assert combo.findText(HEADER_TEXT) == -1
    assert HEADER_TEXT not in stack.texts()
    assert combo.findText(a) == 1
    assert combo.currentIndex() == 1
    assert stack.kind_at(combo.findText(a)) is RowKind.RECENT
