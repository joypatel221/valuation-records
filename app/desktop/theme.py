"""The look: a ruled office register in black and white, light and dark (the valuer's choice).
Square corners, hairline rules, a serif for titles and figures. One stylesheet, two sets of colours."""

from __future__ import annotations

import re
import tempfile
import weakref
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import isValid

LIGHT = {"paper": "#f4f4f2", "sheet": "#ffffff", "ink": "#121212", "ink2": "#3a3a3a", "ink3": "#595959",
         "rule": "#d9d9d6", "rule2": "#ececea", "field": "#ffffff", "fieldrule": "#b9b9b5", "hover": "#efefed",
         "inv": "#121212", "invtext": "#ffffff", "titleedge": "#101010"}
DARK = {"paper": "#0b0b0b", "sheet": "#141414", "ink": "#ededeb", "ink2": "#c8c8c4", "ink3": "#a6a6a0",
        "rule": "#2e2e2c", "rule2": "#212120", "field": "#0f0f0f", "fieldrule": "#4a4a47", "hover": "#1d1d1c",
        "inv": "#ededeb", "invtext": "#0b0b0b", "titleedge": "#4a4a47"}
SERIF, SANS = "Cambria", "Segoe UI"

QSS = """
* {{ font-family: "{sans}"; font-size: 10pt; color: {ink}; }}
QMainWindow, QDialog, QWizard, QStackedWidget, QScrollArea, QScrollArea > QWidget > QWidget#scrollBody {{ background: {paper}; }}
QWidget#page, QWidget#scrollBody {{ background: {paper}; }}
QToolTip {{ background: {sheet}; color: {ink}; border: 1px solid {ink}; padding: 4px; }}

/* top bar */
QFrame#topbar {{ background: {sheet}; border: none; border-bottom: 1px solid {rule}; }}
QLabel#brand {{ font-family: "{serif}"; font-size: 13pt; font-weight: 600; }}
QPushButton#nav {{ background: transparent; color: {ink2}; border: none; border-bottom: 2px solid transparent;
  border-top: 2px solid transparent; padding: 0 12px; font-weight: 500; text-align: left; }}
QPushButton#nav:hover {{ color: {ink}; background: {hover}; }}
QPushButton#nav:checked {{ color: {ink}; border-bottom: 2px solid {ink}; }}
QPushButton#iconbtn {{ background: transparent; border: 1px solid transparent; padding: 0; }}
QPushButton#iconbtn:hover {{ background: {hover}; border-color: {rule}; }}
QLineEdit#search {{ background: {paper}; border: 1px solid {rule}; padding: 6px 8px; }}
QLineEdit#search:hover {{ border-color: {fieldrule}; }}
QLineEdit#search:focus {{ background: {field}; border: 2px solid {ink}; padding: 5px 7px; }}
QPushButton#quiet {{ background: transparent; border: 1px solid transparent; color: {ink2}; padding: 5px 10px; }}
QPushButton#quiet:hover {{ border-color: {fieldrule}; color: {ink}; }}

/* headings and text */
QLabel#welcome {{ font-family: "{serif}"; font-size: 28pt; font-weight: 600; }}
QLineEdit#password {{ font-size: 13pt; padding: 9px 12px; }}
QLineEdit#password:focus {{ padding: 8px 11px; }}
QLabel#h1 {{ font-family: "{serif}"; font-size: 21pt; font-weight: 600; }}
QLabel#h2 {{ font-family: "{serif}"; font-size: 13pt; font-weight: 600; padding: 1px 0 4px 0; }}
QLabel#h3 {{ font-family: "{serif}"; font-size: 11pt; font-weight: 600; padding: 1px 0 4px 0; }}
QLabel#secno {{ font-family: "{serif}"; font-size: 13pt; color: {ink3}; }}
QLabel#crumb, QLabel#sub, QLabel#hint {{ color: {ink3}; font-size: 9.5pt; }}
QLabel#flabel {{ color: {ink2}; font-size: 9.5pt; font-weight: 500; }}
QLabel#big {{ font-family: "{serif}"; font-size: 22pt; font-weight: 600; }}
QLabel#count {{ font-family: "{serif}"; font-size: 22pt; font-weight: 600; }}
QLabel#mono {{ font-family: Consolas; font-size: 9.5pt; color: {ink3}; }}
QLabel#flash {{ background: {sheet}; border: none; border-left: 3px solid {ink}; padding: 8px 12px; }}
QLabel#flash[error="true"] {{ border-left: 6px solid {ink}; font-weight: 600; }}
QLabel#needsdoc {{ background: {hover}; border-left: 2px solid {ink}; padding: 5px 9px; font-size: 9.5pt; }}
QLabel#recovery {{ font-family: Consolas; font-size: 17pt; letter-spacing: 2px; border: 2px dashed {ink}; padding: 14px; background: {sheet}; }}

/* the dark heading of each screen, and the values' title block: the same in both colours */
QWidget#band QLabel, QFrame#titleblock QLabel {{ color: #ffffff; background: transparent; }}
QWidget#band QLabel#crumb, QWidget#band QLabel#sub, QWidget#band QLabel#nextlabel, QFrame#titleblock QLabel#sub,
  QFrame#titleblock QLabel#mono, QFrame#titleblock QLabel#flabel {{ color: #c9c9c5; }}
QWidget#band QPushButton {{ background: #ffffff; color: #101010; border: 1px solid #ffffff; }}
QWidget#band QPushButton:hover {{ background: #dededa; border-color: #dededa; }}
QWidget#band QPushButton#secondary {{ background: #101010; color: #ffffff; border: 1px solid #8a8a86; }}
QWidget#band QPushButton#secondary:hover {{ border-color: #ffffff; background: #262626; }}
QWidget#band QPushButton#link {{ background: transparent; border: none; color: #dededa; }}
QWidget#band QPushButton#link:hover {{ color: #ffffff; }}
QWidget#band QFrame#nextstep {{ background: transparent; border: none; border-left: 4px solid #ffffff; }}
QFrame#counts {{ background: transparent; border: none; border-top: 1px solid #6e6e6a; }}
QWidget#band QFrame#count {{ background: transparent; border: none; border-right: 1px solid #4a4a47; }}
QWidget#band QFrame#count[last="true"] {{ border-right: none; }}
QWidget#band QFrame#count:hover {{ background: #262626; }}
QWidget#band QLabel#count, QWidget#band QLabel#count:hover {{ background: transparent; border: none; }}
QFrame#titleblock {{ background: #101010; border: 1px solid {titleedge}; }}

/* panels: a ruled sheet with a heavy top edge */
QFrame#panel {{ background: {sheet}; border: 1px solid {rule}; }}
QFrame#rule {{ background: {rule}; max-height: 1px; min-height: 1px; border: none; }}
QFrame#inkrule {{ background: {ink}; max-height: 2px; min-height: 2px; border: none; }}
QFrame#count {{ background: {sheet}; border: none; border-right: 1px solid {rule2}; }}
QLabel#count, QLabel#count:hover {{ background: transparent; border: none; }}
QFrame#count:hover {{ background: {hover}; }}

/* the case page's folding parts */
QFrame#fold {{ background: {sheet}; border: 1px solid {rule}; border-top: none; }}
QFrame#fold[first="true"] {{ border-top: 1px solid {rule}; }}
QFrame#foldhead {{ background: transparent; border: none; }}
QFrame#foldhead:hover {{ background: {hover}; }}
QFrame#fold[open="true"] QFrame#foldhead {{ border-bottom: 1px solid {rule2}; }}
QLabel#foldmark {{ font-size: 11pt; font-weight: 700; }}
QLabel#foldsum {{ color: {ink2}; font-size: 9.5pt; padding-left: 10px; }}
QLabel#foldchev {{ color: {ink3}; font-size: 11pt; }}
QFrame#bare {{ background: transparent; border: none; }}
QFrame#nextstep {{ background: {sheet}; border: 1px solid {rule}; border-left: 4px solid {ink}; }}
QFrame#updatebar {{ background: {sheet}; border: 1px solid {ink}; }}
QLabel#nextlabel {{ color: {ink3}; font-size: 9.5pt; font-weight: 600; letter-spacing: 1px; }}
QLabel#nexttext {{ font-family: "{serif}"; font-size: 14pt; font-weight: 600; padding: 1px 0 4px 0; }}

/* inputs */
QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QDateEdit, QSpinBox {{
  background: {field}; border: 1px solid {fieldrule}; border-radius: 1px; padding: 5px 7px; min-height: @22px;
  selection-background-color: {inv}; selection-color: {invtext}; }}
QLineEdit:hover, QPlainTextEdit:hover, QComboBox:hover, QDateEdit:hover {{ border-color: {ink3}; }}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QDateEdit:focus {{ border: 2px solid {ink}; padding: 4px 6px; }}
QLineEdit[placeholderText] {{ }}
QComboBox::drop-down {{ border: none; width: @26px; }}
QComboBox::down-arrow {{ image: url("{pic_down}"); width: @16px; height: @16px; }}
QDateEdit::drop-down {{ border: none; border-left: 1px solid {fieldrule}; width: @32px; }}
QDateEdit::drop-down:hover {{ background: {hover}; }}
QDateEdit::down-arrow {{ image: url("{pic_calendar}"); width: @20px; height: @20px; }}
QComboBox QAbstractItemView::item {{ min-height: @28px; padding: 0 6px; }}
QPushButton#drop {{ background: {field}; color: {ink}; border: 1px solid {fieldrule}; padding: 5px 10px 5px 12px; font-weight: 500; text-align: left;
  image: url("{pic_down}"); image-position: right; }}
QPushButton#drop:hover {{ border-color: {ink}; background: {hover}; }}
QFrame#popup {{ background: {sheet}; border: 1px solid {ink}; }}
QListWidget#ticks {{ background: {sheet}; border: 1px solid {rule}; outline: none; }}
QListWidget#ticks::item {{ padding: 6px 4px; border-bottom: 1px solid {rule2}; color: {ink}; }}
QListWidget#ticks::item:hover, QListWidget#ticks::item:selected {{ background: {hover}; color: {ink}; }}
QListWidget#ticks::indicator {{ width: @18px; height: @18px; border: 1px solid {ink}; background: {field}; }}
QListWidget#ticks::indicator:checked {{ image: url("{pic_tick}"); }}
QCalendarWidget QAbstractItemView {{ background: {sheet}; color: {ink}; border: none; outline: none;
  selection-background-color: {inv}; selection-color: {invtext}; }}
QCalendarWidget QAbstractItemView:disabled {{ color: {ink3}; }}
QComboBox QAbstractItemView {{ background: {sheet}; border: 1px solid {ink}; selection-background-color: {inv};
  selection-color: {invtext}; outline: none; }}
QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: @14px; height: @14px; border: 1px solid {ink}; background: {field}; }}
QCheckBox::indicator:checked {{ background: {inv}; image: none; }}

/* buttons */
QPushButton {{ background: {inv}; color: {invtext}; border: 1px solid {inv}; padding: 7px 18px; font-weight: 600; min-height: @20px; }}
QPushButton:hover {{ background: {ink2}; border-color: {ink2}; }}
QPushButton:disabled {{ background: {rule}; border-color: {rule}; color: {ink3}; }}
QPushButton#secondary {{ background: transparent; color: {ink}; border: 1px solid {fieldrule}; }}
QPushButton#secondary:hover {{ border-color: {ink}; background: {hover}; }}
QPushButton#secondary:disabled {{ background: transparent; color: {ink3}; border: 1px solid {rule}; }}
QPushButton#link:disabled {{ color: {ink3}; }}
QTreeWidget::item {{ padding: 4px 0; }}
QPushButton#danger {{ background: transparent; color: {ink}; border: 1px dashed {ink}; }}
QPushButton#danger:disabled {{ background: transparent; color: {ink3}; border: 1px dashed {rule}; }}
QPushButton#link {{ background: transparent; border: none; color: {ink2}; padding: 0; font-weight: 500; text-decoration: underline; }}
QPushButton#link:hover {{ color: {ink}; }}
QPushButton#seg {{ background: {field}; color: {ink}; border: 1px solid {fieldrule}; padding: 6px 12px; font-weight: 400; margin-left: -1px; }}
QPushButton#seg[first="true"] {{ margin-left: 0; }}
QPushButton#seg:hover {{ background: {hover}; }}
QPushButton#seg:checked {{ background: {inv}; color: {invtext}; border-color: {inv}; font-weight: 600; }}
QPushButton#seg[suggested="true"]:!checked {{ border: 1px dashed {ink}; }}
QToolButton {{ background: transparent; border: none; color: {ink2}; text-decoration: underline; padding: 2px 0; }}
QToolButton:hover {{ color: {ink}; }}
QToolButton::menu-indicator {{ image: none; }}
QMenu {{ background: {sheet}; border: 1px solid {ink}; padding: 4px; }}
QMenu::item {{ padding: 5px 14px; }}
QMenu::item:selected {{ background: {inv}; color: {invtext}; }}

/* section list */
QListWidget#sections {{ background: transparent; border: none; border-left: 1px solid {rule}; outline: none; }}
QListWidget#sections::item {{ padding: 5px 8px; color: {ink2}; border-left: 2px solid transparent; }}
QListWidget#sections::item:hover {{ color: {ink}; }}
QListWidget#sections::item:selected {{ color: {ink}; font-weight: 600; border-left: 2px solid {ink}; background: transparent; }}

/* photo thumbnails */
QListWidget#photos {{ background: {sheet}; border: 1px solid {rule}; outline: none; }}
QListWidget#photos::item {{ color: {ink}; border: 1px solid transparent; padding: 4px; }}
QListWidget#photos::item:selected {{ background: transparent; color: {ink}; border: 2px solid {ink}; }}
QListWidget#photos::item:hover {{ border: 1px solid {rule}; }}

/* tables: a register */
QTableWidget, QTableView {{ background: {sheet}; border: 1px solid {rule}; gridline-color: {rule2};
  selection-background-color: {hover}; selection-color: {ink}; alternate-background-color: {sheet}; }}
QTableWidget#rows {{ border-top: 1px solid {ink}; }}
QTableWidget::item {{ padding: 0 8px; border-bottom: 1px solid {rule2}; }}
QTableWidget::item:hover {{ background: {hover}; }}
QHeaderView::section {{ background: {sheet}; color: {ink2}; border: none; border-bottom: 1px solid {ink}; padding: 6px 8px;
  font-size: 9.5pt; font-weight: 600; }}
QTableCornerButton::section {{ background: {sheet}; border: none; }}

QScrollBar:vertical {{ background: {paper}; width: 12px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {rule}; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: {ink3}; }}
QScrollBar:horizontal {{ background: {paper}; height: 12px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: {rule}; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QFrame#savebar {{ background: {paper}; border: none; border-top: 1px solid {rule}; }}
QWizard QLabel {{ font-size: 10pt; }}
"""

TEXT_SIZES = [("100", "Normal"), ("115", "Medium"), ("130", "Large"), ("150", "Extra large")]
DEFAULT_TEXT = "130"

_current = {"colors": LIGHT, "scale": 1.0, "sheet": "", "started": False}
_sized: "weakref.WeakKeyDictionary[QWidget, object]" = weakref.WeakKeyDictionary()


def colors() -> dict:
    return _current["colors"]


def px(n: float) -> int:
    """A height or an icon size, grown with the text."""
    return round(n * _current["scale"])


def wide(n: float) -> int:
    """A column's width: grown with the text, but less, so the form beside it keeps its room."""
    return round(n * (1 + (_current["scale"] - 1) * 0.6))


def sized(w: QWidget, setter) -> QWidget:
    """Give a widget a size worked out with px() or wide(), and again whenever the text size changes."""
    _sized[w] = setter
    setter(w)
    return w


def system_is_dark() -> bool:
    app = QApplication.instance()
    try:
        return app.styleHints().colorScheme() == Qt.ColorScheme.Dark
    except AttributeError:     # older Qt
        return False


def _pictures(c: dict) -> dict:
    """The small marks in boxes. A stylesheet takes pictures only from files, so they are drawn into a
    folder of the program's own that goes when it closes."""
    from . import icons
    if _current.get("folder") is None:
        _current["folder"] = tempfile.TemporaryDirectory(prefix="valuation-marks-", ignore_cleanup_errors=True)
    out = {}
    for name, size in (("down", 16), ("calendar", 20), ("tick", 18)):
        size = px(size)
        path = Path(_current["folder"].name) / f"{name}-{size}-{c['ink'].lstrip('#')}.png"
        if not path.exists():
            icons.pixmap(name, size, c["ink"], 1.0).save(str(path))
        out["pic_" + name] = path.as_posix()
    return out


def _build_sheet(c: dict, sans: str) -> str:
    k = _current["scale"]
    css = QSS.format(serif=SERIF, sans=sans, **c, **_pictures(c))
    css = re.sub(r"([\d.]+)pt\b", lambda m: f"{float(m[1]) * k:.1f}pt", css)
    return re.sub(r"@(\d+)px", lambda m: f"{round(int(m[1]) * k)}px", css)


def apply(app: QApplication, mode: str = "auto", text: str | None = None) -> None:
    """mode: light, dark or auto (follow Windows). text: one of TEXT_SIZES, or None to leave it.

    Nothing already open is restyled here. Restyling every control of every screen took about two seconds, so
    each screen is given the new look by dress() when it is shown, and dialogs as they open."""
    dark = mode == "dark" or (mode == "auto" and system_is_dark())
    c = _current["colors"] = DARK if dark else LIGHT
    if text is not None:
        _current["scale"] = int(text if text in dict(TEXT_SIZES) else DEFAULT_TEXT) / 100
    if not _current["started"]:
        app.setStyle("Fusion")
        app._dresser = _Dresser(app)
        app.installEventFilter(app._dresser)
        _current["started"] = True
    pal = QPalette()
    for role, key in [(QPalette.Window, "paper"), (QPalette.Base, "field"), (QPalette.AlternateBase, "sheet"),
                      (QPalette.Text, "ink"), (QPalette.WindowText, "ink"), (QPalette.Button, "sheet"),
                      (QPalette.ButtonText, "ink"), (QPalette.Highlight, "inv"), (QPalette.HighlightedText, "invtext"),
                      (QPalette.PlaceholderText, "ink3"), (QPalette.Link, "ink"), (QPalette.LinkVisited, "ink"),
                      (QPalette.ToolTipBase, "sheet"), (QPalette.ToolTipText, "ink")]:
        pal.setColor(role, QColor(c[key]))
    sans = ui_font()
    _current["sheet"] = _build_sheet(c, sans)
    app.setPalette(pal)
    font = QFont(sans)
    font.setPointSizeF(10 * _current["scale"])
    app.setFont(font)
    if text is not None:
        for w, setter in list(_sized.items()):
            if isValid(w):
                setter(w)


def dressed(w: QWidget) -> bool:
    return bool(w.styleSheet())


def dress(w: QWidget) -> bool:
    """Give a screen or dialog the present look, if it doesn't have it yet. True if it changed."""
    if w.styleSheet() == _current["sheet"]:
        return False
    w.setStyleSheet(_current["sheet"])
    return True


def dress_screen(screen: QWidget) -> None:
    """Dress a screen. One too large to do at once names its parts in dress_parts()."""
    parts = getattr(screen, "dress_parts", None)
    for w in parts() if parts else [screen]:
        dress(w)


class _Dresser(QObject):
    """Dresses dialogs, menus and pop-up lists as they open. One inside a dressed screen has its look already."""

    def eventFilter(self, w, e):
        # a part of a screen has no parent while the screen is being built, and so looks like a window when it is
        # polished: dressed then, it would keep those colours for good
        if e.type() in (QEvent.Polish, QEvent.Show) and w.isWidgetType() and w.isWindow() \
                and (e.type() == QEvent.Show or w.windowType() != Qt.Window) and not w.property("undressed"):
            p = w.parentWidget()
            while p is not None and not p.styleSheet():
                p = p.parentWidget()
            if p is None:
                dress(w)
        return False


def ui_font() -> str:
    """Windows 11's own interface font when it's there (crisper at small sizes), else Segoe UI."""
    from PySide6.QtGui import QFontDatabase
    return "Segoe UI Variable Text" if "Segoe UI Variable Text" in QFontDatabase.families() else SANS
