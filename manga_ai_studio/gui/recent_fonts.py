"""Recent Fonts stack for the Inspector font selector (quick-261129-upk).

The Inspector's ``QFontComboBox`` shows a **Recent** section above the full
family list: a non-selectable muted "Recent" header row, the recent families
(Most-Recently-Used first, installed families only, capped at
``MAX_RECENT_FONTS``), a non-selectable 1px divider row, then the whole font
list. The current family is therefore present TWICE — its Recent row first,
its full-list row further down — and the combo's current index always sits on
the Recent row (UPK-01 / UPK-02 / UPK-03).

Row layout (:class:`RecentFontsModel`):

    ========  ==========  ==================================================
    Rows      Kind        Content
    ========  ==========  ==================================================
    0         HEADER      "Recent" — only shown when there are recents
    1..R      RECENT      the recents in MRU order; every role forwarded
                          from that family's own font-list row
    R+1       SEPARATOR   a 1px divider — only shown when there are recents
    R+2..     FAMILY      the whole font list in source order
    ========  ==========  ==================================================

Section rows carry ``NoItemFlags`` and NO ``DisplayRole`` / ``EditRole``
text, which buys three guarantees for free (no key or mouse handling in the
panel): ``findText`` can never match them — the Inspector's WR-01 /
T-07-18 free-text gate is unchanged by construction, because typing
"Recent" is not a family; Qt's own keyboard navigation skips rows that lack
``ItemIsEnabled`` with the popup open or closed; and they can never become
``currentText()``.

Two things are kept apart ON PURPOSE (the P-2 / P-6 split):

- **Recents DATA** changes immediately — :meth:`RecentFontsModel.remember` /
  :meth:`RecentFontsModel.set_recent_families` — and announces itself
  through ``recents_changed``.
- **ROWS** change only in :meth:`RecentFontsModel.flush`, which resets the
  model. A model reset under a live combo makes Qt emit
  ``currentTextChanged`` — a LIVE font commit in the Inspector — so the
  owner (the Inspector's settle protocol) is the only caller: it blocks the
  combo's signals, flushes, restores the display, anchors the Recent row and
  unblocks. A closed-popup arrow key therefore steps through stable rows
  even though each press is itself a commit that re-orders the recents DATA,
  and it can never loop between two rows.

The font source may change under the model in two ways, and both are
handled. A source that announces itself (``rowsInserted`` / ``rowsRemoved`` /
``modelReset`` / ``layoutChanged`` / ``dataChanged``) goes through the
signal handler. But on Qt 6.10 a ``QFontComboBox`` rewrites its INTERNAL
model when a font is added or removed at runtime with that model's signals
BLOCKED — measured on PySide6 6.10.1: 227 -> 228 -> 227 rows, zero structural
signals — so the cached family -> row index is also verified against the live
list where it is used and before every flush. A stale index would forward a
Recent row to the wrong family.

Colors come only from :mod:`manga_ai_studio.gui.theme` (``TEXT_MUTED`` for
the header, ``DIVIDER`` for the line) — no hex literal lives here.
"""

from __future__ import annotations

import enum

from PySide6.QtCore import (
    QAbstractItemModel,
    QAbstractListModel,
    QEvent,
    QModelIndex,
    QRegularExpression,
    QSortFilterProxyModel,
    QRect,
    QSize,
    Qt,
    Signal,
)
from PySide6.QtGui import QFont, QFontMetrics
from PySide6.QtWidgets import (
    QAbstractItemDelegate,
    QApplication,
    QFontComboBox,
    QStyle,
    QStyleOptionViewItem,
)

from manga_ai_studio.gui import theme

# Most recent families kept (MAX_RECENT_FILES / MAX_RECENT_PROJECTS precedent).
MAX_RECENT_FONTS = 8
# The QSettings key MainWindow persists the recents under (the recentFiles /
# recentProjects convention).
RECENT_FONTS_KEY = "recentFonts"
# The section header's label. It is painted by the delegate and exposed only
# as AccessibleTextRole — never as DisplayRole (see the module docstring).
HEADER_TEXT = "Recent"
# The header label's font: the Inspector's own section-header chrome (12px
# semibold muted — QLabel#styleHeaderLabel). The weight is the enum member,
# not the bare 600: QFont.setWeight(int) raises TypeError on PySide6 6.10.
HEADER_PIXEL_SIZE = 12
HEADER_WEIGHT = QFont.Weight.DemiBold
# Space above and below the header label.
HEADER_PADDING = 4
# The divider row's height; the line itself is 1px, centered.
SEPARATOR_HEIGHT = 9
# Carries a row's RowKind through data(). UserRole + 1 leaves UserRole to
# the font source.
KIND_ROLE = Qt.ItemDataRole.UserRole + 1


class RowKind(enum.Enum):
    """What one row of :class:`RecentFontsModel` is."""

    HEADER = enum.auto()
    RECENT = enum.auto()
    SEPARATOR = enum.auto()
    FAMILY = enum.auto()


_SECTION_KINDS = frozenset({RowKind.HEADER, RowKind.SEPARATOR})


class RecentFontsModel(QAbstractListModel):
    """The combo's family list with a Recent section on top.

    ``font_source`` is ANY item model whose column 0 holds family names (the
    combo's internal model in production, a ``QStandardItemModel`` in tests);
    it is only ever READ — the source family list is never mutated.

    ``recents_changed(list)`` carries the MRU list after every real change
    (MainWindow persists it). ``font_list_changed()`` fires when the font
    source changed; the owner re-settles the combo.
    """

    recents_changed = Signal(list)
    font_list_changed = Signal()

    def __init__(self, font_source: QAbstractItemModel, parent=None) -> None:
        super().__init__(parent)
        self._font_source = font_source
        # Recents DATA — what remember() edits; changes at once.
        self._recents: list[str] = []
        # Recents ROWS — what data() renders; changes only in flush().
        self._rows_recents: list[str] = []
        self._source_rows: dict[str, int] = {}
        self._signature: tuple = ()
        self._dirty = False
        self._rebuild_index()
        font_source.rowsInserted.connect(self._on_source_changed)
        font_source.rowsRemoved.connect(self._on_source_changed)
        font_source.modelReset.connect(self._on_source_changed)
        font_source.layoutChanged.connect(self._on_source_changed)
        font_source.dataChanged.connect(self._on_source_changed)

    # ------------------------------------------------------- recents DATA
    def remember(self, family) -> bool:
        """Make ``family`` the most recent (MRU move-to-front).

        Installed families only. Returns False — and emits nothing — when
        the list did not change (already the most recent, not installed,
        empty). The ROWS wait for :meth:`flush`.
        """
        if not self.is_installed(family):
            return False
        if self._recents[:1] == [family]:
            return False
        self._recents = [family] + [f for f in self._recents if f != family]
        del self._recents[MAX_RECENT_FONTS:]
        self._dirty = True
        self.recents_changed.emit(list(self._recents))
        return True

    def set_recent_families(self, families) -> list[str]:
        """Seed the recents (silent): keep installed ``str`` values, first
        occurrence wins, cap at ``MAX_RECENT_FONTS``. Never emits — the
        startup seed must not write back what it just read. Returns the
        normalized list."""
        seeded: list[str] = []
        for family in families:
            if (
                isinstance(family, str)
                and family not in seeded
                and self._lookup_row(family) is not None
            ):
                seeded.append(family)
        del seeded[MAX_RECENT_FONTS:]
        if seeded != self._recents:
            self._recents = seeded
            self._dirty = True
        return list(self._recents)

    def recent_families(self) -> list[str]:
        """The recents DATA, most recently used first."""
        return list(self._recents)

    def is_installed(self, family) -> bool:
        """True iff ``family`` names a row of the font source."""
        return self._lookup_row(family) is not None

    def any_recent_matches(self, regexp: QRegularExpression) -> bool:
        """True iff a shown recent family matches ``regexp`` (contains,
        case-insensitive — the proxy's own filter semantics). The proxy's
        chrome rule: the header and divider stay while this is True."""
        if not self._rows_recents:
            return False
        match = QRegularExpression(
            regexp.pattern(),
            regexp.patternOptions()
            | QRegularExpression.PatternOption.CaseInsensitiveOption,
        )
        return any(match.match(family).hasMatch() for family in self._rows_recents)

    # ------------------------------------------------------------- ROWS
    def flush(self) -> bool:
        """Apply the pending recents DATA to the ROWS (a model reset).

        The ONLY place the rows change. Returns False when nothing is
        pending — no reset, no signal. The owner calls it with the combo's
        signals blocked (see the module docstring).
        """
        if self._source_signature() != self._signature:
            # The font list changed without announcing itself.
            self._rebuild_index()
            self._dirty = True
        elif not self._dirty:
            # ...or lost a family without changing its shape: verify the
            # recents against the live rows (at most MAX_RECENT_FONTS).
            self._dirty = any(
                self._lookup_row(family) is None for family in self._recents
            )
            if not self._dirty:
                return False
        self._drop_uninstalled()
        self.beginResetModel()
        self._rows_recents = list(self._recents)
        self._dirty = False
        self.endResetModel()
        return True

    def kind(self, row: int) -> RowKind:
        """What the row at ``row`` currently is."""
        shown = self._rows_recents
        if shown:
            if row == 0:
                return RowKind.HEADER
            if row <= len(shown):
                return RowKind.RECENT
            if row == len(shown) + 1:
                return RowKind.SEPARATOR
        return RowKind.FAMILY

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        if parent.isValid():
            return 0
        return self._family_offset() + self._font_source.rowCount()

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or index.column() != 0:
            return None
        row = index.row()
        kind = self.kind(row)
        if role == KIND_ROLE:
            return kind
        if kind is RowKind.HEADER:
            if role == Qt.ItemDataRole.AccessibleTextRole:
                return HEADER_TEXT
            return None  # never DisplayRole / EditRole text
        if kind is RowKind.SEPARATOR:
            return None
        return self._font_source.data(self._source_index(row, kind), role)

    def flags(self, index: QModelIndex) -> Qt.ItemFlag:
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        kind = self.kind(index.row())
        if kind in _SECTION_KINDS:
            return Qt.ItemFlag.NoItemFlags  # unselectable, skipped by keys
        return self._font_source.flags(self._source_index(index.row(), kind))

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        return self._font_source.headerData(section, orientation, role)

    # ---------------------------------------------------------- internals
    def _family_offset(self) -> int:
        """Where the full family list starts (after the section rows)."""
        return len(self._rows_recents) + 2 if self._rows_recents else 0

    def _source_index(self, row: int, kind: RowKind) -> QModelIndex:
        if kind is RowKind.RECENT:
            return self._source_index_of(self._rows_recents[row - 1])
        return self._font_source.index(row - self._family_offset(), 0)

    def _source_index_of(self, family: str) -> QModelIndex:
        row = self._lookup_row(family)
        return QModelIndex() if row is None else self._font_source.index(row, 0)

    def _lookup_row(self, family) -> int | None:
        """The font-list row of ``family`` — ``None`` when it is not installed.

        The cached index is VERIFIED against the live row on every use: a
        font added or removed at runtime shifts the rows below it, and on
        Qt 6.10 the combo's internal model does that silently (module
        docstring). A hit whose row now holds another family, or a miss
        while the list's shape changed, triggers one rebuild. A genuine miss
        on an unchanged list sets no dirty flag.
        """
        if not isinstance(family, str) or not family:
            return None
        row = self._source_rows.get(family)
        if row is not None:
            if self._family_at(row) == family:
                return row
        elif self._source_signature() == self._signature:
            return None
        self._rebuild_index()
        self._dirty = True  # the rows moved: the next flush() re-lays them out
        return self._source_rows.get(family)

    def _on_source_changed(self, *_args) -> None:
        """The font source announced a change: re-read it, drop the recents
        whose family is gone, and let the owner re-settle."""
        self._rebuild_index()
        self._drop_uninstalled()
        self._dirty = True
        self.font_list_changed.emit()

    def _drop_uninstalled(self) -> None:
        """Forget the recents whose family is no longer in the font list."""
        kept = [f for f in self._recents if self._lookup_row(f) is not None]
        if len(kept) != len(self._recents):
            self._recents = kept
            self._dirty = True
            self.recents_changed.emit(list(self._recents))

    def _rebuild_index(self) -> None:
        source = self._font_source
        index: dict[str, int] = {}
        for row in range(source.rowCount()):
            family = self._family_at(row)
            if isinstance(family, str) and family and family not in index:
                index[family] = row
        self._source_rows = index
        self._signature = self._source_signature()

    def _family_at(self, row: int):
        return self._font_source.data(
            self._font_source.index(row, 0), Qt.ItemDataRole.DisplayRole
        )

    def _source_signature(self) -> tuple:
        """A cheap fingerprint of the font list — its length and its first
        and last family — for the silent-change drift check."""
        count = self._font_source.rowCount()
        return (count, self._family_at(0), self._family_at(count - 1))


class RecentFontsFilterProxy(QSortFilterProxyModel):
    """The Inspector's contains-match filter, symmetric over both sections.

    RECENT and FAMILY rows take the base class's filter, so a family is
    visible in both sections or in neither (UPK-02 holds under filtering).
    The header and the divider are not families: they pass with an empty
    pattern and otherwise stay while at least one shown recent matches.
    """

    def filterAcceptsRow(self, source_row: int, source_parent: QModelIndex) -> bool:  # noqa: N802
        source = self.sourceModel()
        kind = source.data(source.index(source_row, 0, source_parent), KIND_ROLE)
        if kind in _SECTION_KINDS and isinstance(source, RecentFontsModel):
            regexp = self.filterRegularExpression()
            if not regexp.pattern():
                return True
            return source.any_recent_matches(regexp)
        return super().filterAcceptsRow(source_row, source_parent)


class RecentFontComboBox(QFontComboBox):
    """A ``QFontComboBox`` that announces its popup BEFORE Qt positions it.

    ``about_to_show_popup`` (no arguments) is emitted at the very top of
    :meth:`showPopup` — before ``super().showPopup()`` scrolls the list to
    the current row — so the owner can settle the rows first (the settle
    protocol): the popup then always opens on the Recent entry of the
    current family.
    """

    about_to_show_popup = Signal()

    def showPopup(self) -> None:  # noqa: N802
        self.about_to_show_popup.emit()
        super().showPopup()


def header_font(base: QFont) -> QFont:
    """The header label's font: the view's font at 12px semibold."""
    font = QFont(base)
    font.setPixelSize(HEADER_PIXEL_SIZE)
    font.setWeight(HEADER_WEIGHT)
    return font


def header_height(base: QFont) -> int:
    """The header row's height: the label's text height plus its padding."""
    return QFontMetrics(header_font(base)).height() + HEADER_PADDING * 2


def _text_margin(option: QStyleOptionViewItem) -> int:
    """The item view's left text margin (PM_FocusFrameHMargin + 1) — the
    same inset the family rows get, so the label lines up with them."""
    style = option.widget.style() if option.widget is not None else QApplication.style()
    return style.pixelMetric(
        QStyle.PixelMetric.PM_FocusFrameHMargin, None, option.widget
    ) + 1


class RecentFontsDelegate(QAbstractItemDelegate):
    """Composes the combo's ORIGINAL delegate instead of replacing it.

    The stock ``QFontComboBox`` delegate paints every family in its own
    font. Replacing it with a ``QStyledItemDelegate`` would silently drop
    that preview (P-4), so this delegate forwards ``paint`` / ``sizeHint`` /
    ``editorEvent`` / ``helpEvent`` for RECENT and FAMILY rows and paints
    only the two section rows itself: the muted "Recent" header and the 1px
    divider.

    With a ``QFontComboBox`` as ``parent`` it also guards the popup's
    viewport: mouse press / release / double-click / move over a section row
    is swallowed, so a click there neither selects nor closes the popup and
    emits nothing.
    """

    _SWALLOWED = (
        QEvent.Type.MouseButtonPress,
        QEvent.Type.MouseButtonRelease,
        QEvent.Type.MouseButtonDblClick,
        QEvent.Type.MouseMove,
    )

    def __init__(self, base: QAbstractItemDelegate, parent=None) -> None:
        super().__init__(parent)
        self._base = base
        combo = parent if isinstance(parent, QFontComboBox) else None
        self._view = combo.view() if combo is not None else None
        self._viewport = self._view.viewport() if self._view is not None else None
        if self._viewport is not None:
            self._viewport.installEventFilter(self)

    @staticmethod
    def _is_section(index: QModelIndex) -> bool:
        return index.data(KIND_ROLE) in _SECTION_KINDS

    def paint(self, painter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        kind = index.data(KIND_ROLE)
        if kind is RowKind.HEADER:
            painter.save()
            painter.setFont(header_font(option.font))
            painter.setPen(theme.TEXT_MUTED)
            rect = option.rect.adjusted(
                _text_margin(option), HEADER_PADDING, -_text_margin(option), -HEADER_PADDING
            )
            painter.drawText(
                rect,
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                HEADER_TEXT,
            )
            painter.restore()
        elif kind is RowKind.SEPARATOR:
            line = option.rect
            painter.fillRect(
                QRect(line.left(), line.top() + line.height() // 2, line.width(), 1),
                theme.DIVIDER,
            )
        else:
            self._base.paint(painter, option, index)

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:  # noqa: N802
        kind = index.data(KIND_ROLE)
        if kind is RowKind.HEADER:
            return QSize(0, header_height(option.font))
        if kind is RowKind.SEPARATOR:
            return QSize(0, SEPARATOR_HEIGHT)
        return self._base.sizeHint(option, index)

    def editorEvent(self, event, model, option, index: QModelIndex) -> bool:  # noqa: N802
        """Never forwarded for a section row — a click there does nothing."""
        return False if self._is_section(index) else self._base.editorEvent(
            event, model, option, index
        )

    def helpEvent(self, event, view, option, index: QModelIndex) -> bool:  # noqa: N802
        return False if self._is_section(index) else self._base.helpEvent(
            event, view, option, index
        )

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if (
            self._view is not None
            and watched == self._viewport
            and event.type() in self._SWALLOWED
            and self._is_section(self._view.indexAt(event.position().toPoint()))
        ):
            return True  # a section row is inert: the popup stays open
        return super().eventFilter(watched, event)
