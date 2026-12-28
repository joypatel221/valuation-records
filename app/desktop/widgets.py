"""The controls the forms are built from. Every one gives its value as text, the way the saved record
keeps it, so the same rules in fields.py check what the valuer types."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QAbstractButton, QButtonGroup, QComboBox, QCompleter, QFrame, QGridLayout,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPlainTextEdit, QPushButton,
                               QSizePolicy, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import fields
from . import theme
from .popups import DateBox, TickList


def label(text: str, name: str = "", wrap: bool = False) -> QLabel:
    w = QLabel(text)
    if name:
        w.setObjectName(name)
    w.setWordWrap(wrap)
    w.setIndent(0)          # headings with padding stay flush with the text under them
    return w


def button(text: str, kind: str = "", on_click=None) -> QPushButton:
    b = QPushButton(text)
    if kind:
        b.setObjectName(kind)
    b.setCursor(Qt.PointingHandCursor)
    if on_click:
        b.clicked.connect(on_click)
    return b


def hrule(ink: bool = False) -> QFrame:
    f = QFrame()
    f.setObjectName("inkrule" if ink else "rule")
    return f


class Panel(QFrame):
    """A ruled sheet with a heavy top edge and a serif heading."""

    def __init__(self, title: str = "", sub: str = ""):
        super().__init__()
        self.setObjectName("panel")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(18, 14, 18, 16)
        self.body.setSpacing(10)
        if title:
            head = QHBoxLayout()
            self.title = label(title, "h2")
            head.addWidget(self.title)
            self.sub = label(sub, "sub")
            head.addWidget(self.sub)
            head.addStretch(1)
            self.head = head
            self.body.addLayout(head)

    def add(self, w):
        (self.body.addLayout if not isinstance(w, QWidget) else self.body.addWidget)(w)
        return w


class Fold(QFrame):
    """A part of the case page that folds away: a heading line with a mark, a one-line summary and its
    own buttons, and the part itself underneath when opened."""
    toggled = Signal(bool)

    def __init__(self, title: str):
        super().__init__()
        self.setObjectName("fold")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.header = QFrame()
        self.header.setObjectName("foldhead")
        self.header.setCursor(Qt.PointingHandCursor)
        hl = QHBoxLayout(self.header)
        hl.setContentsMargins(18, 0, 18, 0)
        hl.setSpacing(12)
        theme.sized(self.header, lambda w: w.setFixedHeight(theme.px(50)))
        self.mark = label("○", "foldmark")
        theme.sized(self.mark, lambda w: w.setFixedWidth(theme.px(16)))
        hl.addWidget(self.mark)
        self.title = label(title, "h2")
        hl.addWidget(self.title)
        self.summary = label("", "foldsum")
        self.summary.setTextInteractionFlags(Qt.NoTextInteraction)
        hl.addWidget(self.summary, 1)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(8)
        hl.addLayout(self.actions)
        self.chev = label("▸", "foldchev")
        hl.addWidget(self.chev)
        lay.addWidget(self.header)
        self.body = QWidget()
        self.body.setObjectName("foldbody")
        self.inner = QVBoxLayout(self.body)
        self.inner.setContentsMargins(46, 4, 18, 18)
        self.inner.setSpacing(10)
        self.body.hide()
        lay.addWidget(self.body)
        self.header.mousePressEvent = lambda e: self.set_open(not self.is_open()) if e.button() == Qt.LeftButton else None

    def add(self, w):
        if isinstance(w, Panel):              # a panel inside a fold loses its own frame and heading
            w.setObjectName("bare")
            w.body.setContentsMargins(0, 0, 0, 0)
            for name in ("title", "sub"):
                if hasattr(w, name):
                    getattr(w, name).hide()
        (self.inner.addLayout if not isinstance(w, QWidget) else self.inner.addWidget)(w)
        return w

    def add_action(self, b):
        self.actions.addWidget(b)
        return b

    def is_open(self) -> bool:
        return not self.body.isHidden()

    def set_open(self, open_: bool):
        if open_ == self.is_open():
            return
        self.body.setVisible(open_)
        self.chev.setText("▾" if open_ else "▸")
        self.setProperty("open", open_)
        self.style().unpolish(self)
        self.style().polish(self)
        self.toggled.emit(open_)

    def set_state(self, mark: str, summary: str):
        """mark: ✓ done, ! needs him, ● the next thing to do, ○ not started."""
        self.mark.setText(mark)
        self.summary.setText(summary)


class Switch(QAbstractButton):
    """An on/off switch for a yes/no question, with the answer written beside it."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)

    def sizeHint(self):
        return QSize(theme.px(74), theme.px(26))

    def paintEvent(self, _e):
        c = theme.colors()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        k = theme.px(100) / 100
        p.save()
        p.scale(k, k)
        track = QRectF(1, 3, 38, 20)
        on = self.isChecked()
        p.setPen(QPen(QColor(c["ink"]), 1.5))
        p.setBrush(QColor(c["inv"] if on else c["field"]))
        p.drawRoundedRect(track, 10, 10)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(c["invtext"] if on else c["ink"]))
        p.drawEllipse(QRectF(track.x() + (20 if on else 3), track.y() + 3, 14, 14))
        if self.hasFocus():
            p.setPen(QPen(QColor(c["ink"]), 1, Qt.DotLine))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(track.adjusted(-2, -2, 2, 2), 12, 12)
        p.restore()
        p.setPen(QColor(c["ink"] if on else c["ink3"]))
        f = p.font()
        f.setBold(True)
        p.setFont(f)
        p.drawText(QRectF(46 * k, 0, 30 * k, 26 * k), Qt.AlignVCenter | Qt.AlignLeft, "Yes" if on else "No")


class Segmented(QWidget):
    """A few short choices as a row of buttons. Clicking the chosen one again clears it."""
    changed = Signal()

    def __init__(self, options: list[str]):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(1, 0, 0, 0)
        lay.setSpacing(0)
        self.group = QButtonGroup(self)
        self.group.setExclusive(False)
        self.buttons: dict[str, QPushButton] = {}
        for o in options:
            b = button(o.replace("&", "&&"), "seg")
            b.setCheckable(True)
            b.setProperty("first", not self.buttons)
            self.group.addButton(b)
            lay.addWidget(b)
            self.buttons[o] = b
            b.clicked.connect(lambda checked, o=o: self._picked(o, checked))
        lay.addStretch(1)

    def set_room(self, width: int):
        """One under the other when the row doesn't fit."""
        row = sum(b.sizeHint().width() for b in self.buttons.values())
        self.layout().setDirection(QHBoxLayout.LeftToRight if row <= width else QHBoxLayout.TopToBottom)

    def _picked(self, option: str, checked: bool):
        for o, b in self.buttons.items():
            if o != option:
                b.setChecked(False)
        self.changed.emit()

    def value(self) -> str:
        return next((o for o, b in self.buttons.items() if b.isChecked()), "")

    def set_value(self, v: str):
        for o, b in self.buttons.items():
            b.setChecked(o == v)

    def suggest(self, v: str):
        """Outline the choice the case suggests until one is picked."""
        for o, b in self.buttons.items():
            b.setProperty("suggested", o == v)
            b.setToolTip("Suggested from the case: click to confirm" if o == v else "")
            b.style().unpolish(b)
            b.style().polish(b)


class TextBox(QPlainTextEdit):
    def __init__(self, rows: int = 3):
        super().__init__()
        self.setTabChangesFocus(True)
        theme.sized(self, lambda w: w.setFixedHeight(16 + theme.px(rows * 19)))


class _FocusHint(QObject):
    """Shows a field's help text only while it is being filled in."""

    def __init__(self, hint: QLabel):
        super().__init__(hint)
        self.hint = hint

    def eventFilter(self, _obj, e):
        if e.type() == QEvent.FocusIn:
            self.hint.show()
        elif e.type() == QEvent.FocusOut:
            self.hint.hide()
        return False


class ChoiceBox(QComboBox):
    """A drop-down that may be narrower than its longest choice; the open list shows each one in full."""

    def __init__(self):
        super().__init__()
        self.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(8)

    def showPopup(self):
        self.view().setMinimumWidth(max(self.width(), min(self.view().sizeHintForColumn(0) + theme.px(30), 900)))
        super().showPopup()

    def wheelEvent(self, e):
        e.ignore()                  # scrolling the page must not change the choice


class Field(QWidget):
    """One field from fields.py: its label, the control its kind calls for, and its help text."""
    changed = Signal()

    def __init__(self, f: fields.F, suggestions: list[str] | None = None):
        super().__init__()
        self.f = f
        c = f.control
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.hint = label(f.help, "hint", wrap=True) if f.help else None
        if c == "toggle":
            row = QHBoxLayout()
            text = label(f.label, wrap=True)
            row.addWidget(text, 1)
            self.input = Switch()
            self.input.toggled.connect(self.changed)
            text.mousePressEvent = lambda _e: self.input.toggle()
            row.addWidget(self.input)
            lay.addLayout(row)
            lay.addWidget(hrule())
            if f.help:
                self.input.setToolTip(f.help)
        else:
            lay.addWidget(label(f.label, "flabel", wrap=True))
            if c == "segmented":
                self.input = Segmented(f.options)
                self.input.changed.connect(self.changed)
            elif c == "select":
                self.input = ChoiceBox()
                self.input.addItem("—", "")
                for o in f.options:
                    self.input.addItem(o, o)
                self.input.currentIndexChanged.connect(self.changed)
            elif c == "date":
                self.input = DateBox()
                self.input.dateChanged.connect(self.changed)
            elif c in ("textarea", "picklist"):
                self.input = TextBox(3 if c == "textarea" else 2)
                self.input.textChanged.connect(self.changed)
            else:
                self.input = QLineEdit()
                if c == "money":
                    self.input.setAlignment(Qt.AlignRight)
                self.input.textChanged.connect(self.changed)
                sug = suggestions if f.suggest_setting else f.suggest
                if sug:
                    comp = QCompleter(sug, self.input)
                    comp.setCaseSensitivity(Qt.CaseInsensitive)
                    comp.setFilterMode(Qt.MatchContains)
                    self.input.setCompleter(comp)
            lay.addWidget(self.input)
            if c == "picklist" and f.picks:
                self.pick = button("Choose from the list" + "\u00a0" * 7, "drop", self._open_ticks)
                self.pick.setAccessibleName(f"Choose {f.label.lower()} from a list")
                lay.addWidget(self.pick, 0, Qt.AlignLeft)
                self.ticks: TickList | None = None
        if self.hint:
            lay.addWidget(self.hint)
            if c != "toggle":
                self.hint.hide()
                self.input.installEventFilter(_FocusHint(self.hint))
            else:
                self.hint.hide()
        self.extra = QVBoxLayout()           # room for a note under the field (e.g. a document it needs)
        lay.addLayout(self.extra)

    def _open_ticks(self):
        if self.ticks is None:
            self.ticks = TickList(self, self.f.picks)
            self.ticks.toggled.connect(self.set_phrase)
        self.ticks.open(self.pick, self.input.width(),
                        {p for p in self.f.picks if fields.has_phrase(self.input.toPlainText(), p)})

    def set_phrase(self, phrase: str, on: bool = True):
        self.input.setPlainText(fields.set_phrase(self.input.toPlainText(), phrase, on, self.f.joiner))

    def value(self) -> str:
        c, w = self.f.control, self.input
        if c == "toggle":
            return self.f.options[0] if w.isChecked() else self.f.options[1]
        if c == "segmented":
            return w.value()
        if c == "select":
            return w.currentData() or ""
        if c == "date":
            return w.value()
        if isinstance(w, QPlainTextEdit):
            return w.toPlainText()
        return w.text()

    def set_value(self, v):
        c, w = self.f.control, self.input
        v = self.f.default if v is None else v
        if c == "toggle":
            w.setChecked(v == self.f.options[0])
        elif c == "segmented":
            w.set_value(str(v))
        elif c == "select":
            i = w.findData(str(v))
            w.setCurrentIndex(i if i >= 0 else 0)
        elif c == "date":
            w.set_value(v)
        elif isinstance(w, QPlainTextEdit):
            w.setPlainText(str(v))
        else:
            w.setText(fields._num(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else str(v))

    def is_default(self) -> bool:
        """Still as the form starts it: a switch left off, or a field holding its standard text."""
        v = self.value()
        if self.f.control == "toggle":
            return v == self.f.options[1]
        return self.f.default is not None and str(v) == str(self.f.default)

    def focus_input(self):
        w = self.input
        if isinstance(w, (QLineEdit, QPlainTextEdit, QComboBox, DateBox)):
            w.setFocus(Qt.TabFocusReason)

    def set_placeholder(self, text: str):
        if isinstance(self.input, (QLineEdit, QPlainTextEdit)):
            self.input.setPlaceholderText(text or "")
        elif isinstance(self.input, Segmented):
            self.input.suggest(text)

    def set_options(self, allowed: list[str] | None):
        """Limit a list to the choices that fit another field (type of property → property)."""
        if not isinstance(self.input, QComboBox):
            return
        current = self.value()
        self.input.blockSignals(True)
        self.input.clear()
        self.input.addItem("—", "")
        for o in self.f.options:
            if allowed is None or o in allowed:
                self.input.addItem(o, o)
        i = self.input.findData(current)
        self.input.setCurrentIndex(i if i >= 0 else 0)
        self.input.blockSignals(False)
        if i < 0 and current:
            self.changed.emit()


class Grid(QWidget):
    """Fields on a four-column grid, each as wide as it needs (fields.F.size); two columns where there is
    little room, as with large text on a small screen."""

    SPAN = {"s": 1, "m": 2, "l": 4}
    columns = 4

    def __init__(self):
        super().__init__()
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(16)
        self.grid.setVerticalSpacing(14)
        for i in range(4):
            self.grid.setColumnStretch(i, 1)
        self.row, self.col = 0, 0

    def add(self, w: QWidget, size: str = "m"):
        self.items = getattr(self, "items", [])
        self.items.append((w, size))
        self._place(w, size)

    def _place(self, w: QWidget, size: str):
        span = min(self.SPAN[size], self.columns)
        if self.col + span > self.columns:
            self.row, self.col = self.row + 1, 0
        top = isinstance(w, Field) and w.f.control == "toggle"
        self.grid.addWidget(w, self.row, self.col, 1, span, Qt.AlignTop if top else Qt.AlignBottom)
        self.col += span
        if self.col >= self.columns:
            self.row, self.col = self.row + 1, 0

    def set_room(self, width: int):
        columns = 4 if width >= theme.px(620) else 2
        if columns != self.columns:
            self.columns = columns
            for i in range(4):
                self.grid.setColumnStretch(i, 1 if i < columns else 0)
            self.reflow()
        for w, size in getattr(self, "items", []):
            if isinstance(getattr(w, "input", None), Segmented):
                w.input.set_room(width * min(self.SPAN[size], columns) // columns - 16)

    def reflow(self):
        """Lay the shown fields out again, so a hidden field leaves no gap."""
        self.items = getattr(self, "items", [])
        for w, _ in self.items:
            self.grid.removeWidget(w)
        self.row, self.col = 0, 0
        for w, size in self.items:
            if not getattr(w, "rule_hidden", False):
                self._place(w, size)


class RowTable(QWidget):
    """Rows the valuer adds as needed (buildings, sale instances, machines). cols: (name, label, kind, options).
    computed(row) gives a read-only last column; total names a column whose sum is shown."""
    changed = Signal()

    def __init__(self, cols: list[tuple], computed=None, computed_label: str = "", total: str = "", blank: int = 2):
        super().__init__()
        self.cols, self.computed, self.total = cols, computed, total
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        n = len(cols) + (1 if computed else 0)
        self.table = QTableWidget(0, n)
        self.table.setObjectName("rows")
        self.table.setHorizontalHeaderLabels([c[1] for c in cols] + ([computed_label] if computed else []))
        theme.sized(self.table, lambda t: t.verticalHeader().setDefaultSectionSize(theme.px(34)))
        self.table.verticalHeader().setVisible(True)
        hh = self.table.horizontalHeader()
        for i, c in enumerate(cols):
            hh.setSectionResizeMode(i, QHeaderView.Stretch if c[2] in ("text", "textarea") else QHeaderView.ResizeToContents)
        self.table.itemChanged.connect(self._edited)
        lay.addWidget(self.table)
        foot = QHBoxLayout()
        add = button("+ Add row", "link", lambda: self.add_row({}))
        foot.addWidget(add)
        foot.addStretch(1)
        self.total_label = label("", "h3")
        foot.addWidget(self.total_label)
        lay.addLayout(foot)
        self.blank = blank
        self._loading = False

    def _fit(self):
        h = self.table.horizontalHeader().height() + sum(self.table.rowHeight(r) for r in range(self.table.rowCount()))
        self.table.setFixedHeight(min(h + 6, theme.px(520)))

    def add_row(self, row: dict):
        if self.table.rowCount() >= fields.MAX_SHED_ITEMS:
            return
        self._loading = True
        r = self.table.rowCount()
        self.table.insertRow(r)
        for i, (name, _lbl, kind, *opts) in enumerate(self.cols):
            v = row.get(name, "")
            if kind == "select":
                box = ChoiceBox()
                box.addItem("—", "")
                for o in (opts[0] if opts else []):
                    box.addItem(o, o)
                j = box.findData(v)
                box.setCurrentIndex(max(j, 0))
                box.currentIndexChanged.connect(self._edited)
                self.table.setCellWidget(r, i, box)
            else:
                text = fields._num(v) if isinstance(v, (int, float)) and v != "" else str(v or "")
                item = QTableWidgetItem(text)
                if kind in ("number", "money"):
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.table.setItem(r, i, item)
        if self.computed:
            item = QTableWidgetItem("")
            item.setFlags(Qt.ItemIsEnabled)
            item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.table.setItem(r, len(self.cols), item)
        self._loading = False
        self._refresh()
        self._fit()

    def set_rows(self, rows: list[dict]):
        self.table.setRowCount(0)
        for row in rows:
            self.add_row(row)
        for _ in range(self.blank):
            self.add_row({})

    def _cell(self, r: int, i: int) -> str:
        w = self.table.cellWidget(r, i)
        if isinstance(w, QComboBox):
            return w.currentData() or ""
        item = self.table.item(r, i)
        return item.text() if item else ""

    def rows(self) -> list[dict]:
        return [{c[0]: self._cell(r, i) for i, c in enumerate(self.cols)} for r in range(self.table.rowCount())]

    def columns(self, prefix: str) -> dict[str, list[str]]:
        """{prefix + column: [values]}, the way the saved record expects table columns."""
        rows = self.rows()
        return {prefix + c[0]: [row[c[0]] for row in rows] for c in self.cols}

    def _edited(self, *_):
        if self._loading:
            return
        self._refresh()
        self.changed.emit()

    def _refresh(self):
        total = 0.0
        self._loading, was = True, self._loading
        for r, row in enumerate(self.rows()):
            if self.computed:
                amount = self.computed(row)
                self.table.item(r, len(self.cols)).setText(fields.inr(amount, False) if amount else "")
                total += amount or 0
            elif self.total:
                total += fields.to_number(row.get(self.total)) or 0
        self._loading = was
        self.total_label.setText(f"Total {fields.inr(total)}" if total and (self.computed or self.total) else "")


class Ledger(QWidget):
    """Label / figure rows, figures right-aligned."""

    def __init__(self):
        super().__init__()
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(12)
        self.grid.setVerticalSpacing(4)
        self.grid.setColumnStretch(1, 1)

    def set_rows(self, rows: list[tuple[str, str] | tuple[str, str, str]]):
        while self.grid.count():
            w = self.grid.takeAt(0).widget()
            if w:
                w.hide()            # not drawn while it waits to be deleted
                w.deleteLater()
        for i, row in enumerate(rows):
            name, value = row[0], row[1]
            a = label(name, "flabel")
            b = label(value or "—")
            b.setAlignment(Qt.AlignRight | Qt.AlignTop)
            b.setWordWrap(True)
            if len(row) > 2 and row[2]:
                b.setText(f"{value or '—'}<br><span style='font-size:{9 * theme.px(100) / 100:.1f}pt'>{row[2]}</span>")
            if name in ("Total",):
                a.setObjectName("h3")
            self.grid.addWidget(a, i, 0, Qt.AlignTop)
            self.grid.addWidget(b, i, 1)


STATUS_MARK = {"allotted": "○", "site_visit": "◔", "draft": "◑", "sent": "◕", "invoiced": "●", "paid": "✓",
               "cancelled": "✕"}


def status_text(key: str, label_text: str) -> str:
    return f"{STATUS_MARK.get(key, '')}  {label_text}"


def expanding(w: QWidget) -> QWidget:
    w.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
    return w
