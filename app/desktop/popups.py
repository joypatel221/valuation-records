"""What opens under a box: a calendar for a date, and a list to tick for a field made of set phrases."""

from __future__ import annotations

from PySide6.QtCore import QDate, QEvent, QLocale, QPoint, Qt, Signal
from PySide6.QtGui import QColor, QTextCharFormat
from PySide6.QtWidgets import (QCalendarWidget, QComboBox, QDateEdit, QFrame, QHBoxLayout, QLineEdit, QListWidget,
                               QListWidgetItem, QVBoxLayout, QWidget)

from . import theme

BLANK_DATE = QDate(1900, 1, 1)
FIRST_YEAR, LAST_YEAR = 1901, 2150          # old leases, and the end of 99-year ones


def open_under(popup: QWidget, box: QWidget) -> None:
    """Show a popup below a box, or above it when there is no room below, always inside the screen."""
    popup.adjustSize()
    size, room = popup.size(), box.screen().availableGeometry()
    at = box.mapToGlobal(QPoint(0, box.height() + 2))
    if at.y() + size.height() > room.bottom():
        at.setY(max(room.top(), box.mapToGlobal(QPoint(0, 0)).y() - size.height() - 2))
    at.setX(max(room.left(), min(at.x(), room.right() - size.width())))
    popup.move(at)
    popup.show()


class CalendarPopup(QFrame):
    """A month to click a day in. Month and year are chosen at the top, for dates long ago."""
    picked = Signal(QDate)

    def __init__(self, parent: QWidget):
        super().__init__(parent, Qt.Popup)
        from .widgets import button
        self.setObjectName("popup")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        top = QHBoxLayout()
        self.back = button("‹", "secondary", lambda: self._step(-1))
        self.back.setAccessibleName("Month before")
        self.on = button("›", "secondary", lambda: self._step(1))
        self.on.setAccessibleName("Month after")
        self.month, self.year = QComboBox(), QComboBox()
        en = QLocale(QLocale.English)
        self.month.addItems([en.monthName(m) for m in range(1, 13)])
        self.month.setMaxVisibleItems(12)
        self.year.addItems([str(y) for y in range(FIRST_YEAR, LAST_YEAR + 1)])
        self.year.setMaxVisibleItems(12)
        self.month.activated.connect(self._turn)
        self.year.activated.connect(self._turn)
        for w, stretch in ((self.back, 0), (self.month, 1), (self.year, 0), (self.on, 0)):
            top.addWidget(w, stretch)
        lay.addLayout(top)
        self.cal = QCalendarWidget()
        self.cal.setLocale(en)
        self.cal.setNavigationBarVisible(False)
        self.cal.setVerticalHeaderFormat(QCalendarWidget.NoVerticalHeader)
        self.cal.setHorizontalHeaderFormat(QCalendarWidget.ShortDayNames)
        self.cal.setFirstDayOfWeek(Qt.Monday)
        self.cal.setDateRange(QDate(FIRST_YEAR, 1, 1), QDate(LAST_YEAR, 12, 31))
        self.cal.setMinimumSize(theme.px(300), theme.px(220))
        self.cal.clicked.connect(self._pick)
        self.cal.activated.connect(self._pick)
        self.cal.currentPageChanged.connect(self._page_changed)
        lay.addWidget(self.cal)
        foot = QHBoxLayout()
        foot.addWidget(button("Today", "secondary", lambda: self._pick(QDate.currentDate())))
        foot.addWidget(button("Clear", "secondary", lambda: self._pick(BLANK_DATE)))
        foot.addStretch(1)
        lay.addLayout(foot)
        c = theme.colors()
        day = QTextCharFormat()
        day.setForeground(QColor(c["ink"]))
        head = QTextCharFormat()
        head.setForeground(QColor(c["ink2"]))
        head.setBackground(QColor(c["sheet"]))
        self.cal.setHeaderTextFormat(head)
        for d in (Qt.Saturday, Qt.Sunday):              # Qt prints them red
            self.cal.setWeekdayTextFormat(d, day)
        today = QTextCharFormat()
        today.setForeground(QColor(c["ink"]))
        today.setFontUnderline(True)
        today.setFontWeight(700)
        self.cal.setDateTextFormat(QDate.currentDate(), today)

    def open(self, box: QWidget, at: QDate) -> None:
        d = at if at.isValid() and at != BLANK_DATE else QDate.currentDate()
        self.cal.setSelectedDate(d)
        self.cal.setCurrentPage(d.year(), d.month())
        self._page_changed(d.year(), d.month())
        open_under(self, box)
        self.cal.setFocus()

    def _page_changed(self, year: int, month: int):
        for w, v in ((self.month, month - 1), (self.year, year - FIRST_YEAR)):
            w.blockSignals(True)
            w.setCurrentIndex(v)
            w.blockSignals(False)

    def _turn(self, *_):
        self.cal.setCurrentPage(self.year.currentIndex() + FIRST_YEAR, self.month.currentIndex() + 1)

    def _step(self, d: int):
        self.cal.showNextMonth() if d > 0 else self.cal.showPreviousMonth()

    def _pick(self, d: QDate):
        self.close()
        self.picked.emit(d)


class DateBox(QDateEdit):
    """A date that can be left empty. Clicking the calendar button, or anywhere in an empty box, opens the
    calendar; a date can also be typed."""

    def __init__(self):
        super().__init__()
        self.setCalendarPopup(True)                     # gives the box its button; the calendar is our own
        self.setDisplayFormat("dd-MM-yyyy")
        self.setMinimumDate(BLANK_DATE)
        self.setSpecialValueText(" ")
        self.setDate(BLANK_DATE)
        self.popup: CalendarPopup | None = None
        self.lineEdit().installEventFilter(self)
        self.setToolTip("Click the calendar to choose a date, or type it: day-month-year")

    def value(self) -> str:
        return "" if self.date() == BLANK_DATE else self.date().toString("yyyy-MM-dd")

    def set_value(self, v):
        d = QDate.fromString((v.isoformat() if hasattr(v, "isoformat") else str(v or ""))[:10], "yyyy-MM-dd")
        self.setDate(d if d.isValid() else BLANK_DATE)

    def as_date(self):
        return self.date().toPython() if self.value() else None

    def open_calendar(self):
        if self.popup is not None:
            self.popup.deleteLater()
        self.popup = CalendarPopup(self)
        self.popup.picked.connect(self.setDate)
        self.popup.open(self, self.date())

    def eventFilter(self, w, e):
        if w is self.lineEdit() and e.type() == QEvent.MouseButtonPress and e.button() == Qt.LeftButton \
                and not self.value() and self.isEnabled():
            self.setFocus(Qt.MouseFocusReason)
            self.open_calendar()
            return True
        return super().eventFilter(w, e)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and self.isEnabled():
            self.setFocus(Qt.MouseFocusReason)
            self.open_calendar()                        # a click that reaches here is on the button
            return
        super().mousePressEvent(e)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_F4 or (e.key() == Qt.Key_Down and (e.modifiers() & Qt.AltModifier or not self.value())):
            self.open_calendar()
            return
        if not self.value() and e.text().isdigit():     # start typing in an empty box
            self.setDate(QDate.currentDate())
            self.setSelectedSection(QDateEdit.DaySection)
        super().keyPressEvent(e)

    def wheelEvent(self, e):
        e.ignore()                                      # scrolling the form must not change a date


class TickList(QFrame):
    """Phrases to tick. It stays open until he clicks away, so several can be chosen; typing narrows it."""
    toggled = Signal(str, bool)

    def __init__(self, parent: QWidget, phrases: list[str]):
        super().__init__(parent, Qt.Popup)
        from .widgets import button
        self.setObjectName("popup")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        self.find = QLineEdit()
        self.find.setPlaceholderText("Type to find")
        self.find.textChanged.connect(self._narrow)
        self.find.returnPressed.connect(self._only_one)
        self.find.setVisible(len(phrases) > 8)
        lay.addWidget(self.find)
        self.list = QListWidget()
        self.list.setObjectName("ticks")
        self.list.setWordWrap(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        for p in phrases:
            item = QListWidgetItem(p)
            item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)     # ticked by a click anywhere on its line
            item.setCheckState(Qt.Unchecked)
            self.list.addItem(item)
        self.list.itemClicked.connect(self._flip)
        self.list.installEventFilter(self)
        lay.addWidget(self.list)
        lay.addWidget(button("Done", on_click=self.close), 0, Qt.AlignRight)

    def open(self, box: QWidget, width: int, ticked: set[str]) -> None:
        self.find.clear()
        for i in range(self.list.count()):
            item = self.list.item(i)
            item.setCheckState(Qt.Checked if item.text() in ticked else Qt.Unchecked)
        self.setFixedWidth(max(width, theme.px(300)))
        self.ensurePolished()
        rows = sum(self.list.sizeHintForRow(i) for i in range(min(self.list.count(), 9)))
        self.list.setFixedHeight(min(rows + 8, theme.px(330)))
        open_under(self, box)
        (self.find if self.find.isVisible() else self.list).setFocus()

    def _narrow(self, text: str):
        words = text.lower().split()
        for i in range(self.list.count()):
            item = self.list.item(i)
            item.setHidden(not all(w in item.text().lower() for w in words))

    def _only_one(self):
        shown = [self.list.item(i) for i in range(self.list.count()) if not self.list.item(i).isHidden()]
        if len(shown) == 1:
            self._flip(shown[0])
            self.find.selectAll()

    def _flip(self, item: QListWidgetItem):
        on = item.checkState() != Qt.Checked
        item.setCheckState(Qt.Checked if on else Qt.Unchecked)
        self.toggled.emit(item.text(), on)

    def eventFilter(self, w, e):
        if w is self.list and e.type() == QEvent.KeyPress and e.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter) \
                and self.list.currentItem():
            self._flip(self.list.currentItem())
            return True
        return super().eventFilter(w, e)
