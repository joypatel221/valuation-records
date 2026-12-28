"""The main window: the top bar, the screens behind it, locking and the daily backup."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QSettings, QSize, Qt, QTimer
from PySide6.QtGui import QIcon, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMessageBox,
                               QPushButton, QStackedWidget, QVBoxLayout, QWidget)

from .. import services, vault
from ..config import IDLE_LOCK_MINUTES, picture
from ..db import SessionLocal, init_db
from . import icons, theme
from .drawings import Slide, moving
from .widgets import button, label

NAV = [("dashboard", "Dashboard"), ("cases", "Cases"), ("new_case", "New case"), ("banks", "Banks"),
       ("formats", "Formats"), ("activity", "Activity"), ("settings", "Settings")]


class _Strip(QWidget):
    """Room for a message under the top bar, there only while the message is."""

    def __init__(self, w: QWidget):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(40, 12, 40, 0)
        shown = not w.isHidden()
        lay.addWidget(w)
        w.setVisible(shown)
        self.setVisible(shown)
        w.installEventFilter(self)

    def eventFilter(self, w, e):
        if e.type() in (QEvent.ShowToParent, QEvent.HideToParent):
            self.setVisible(e.type() == QEvent.ShowToParent)
        return False


class _Activity(QObject):
    """Any key press or click counts as use, and puts off the idle lock."""

    def __init__(self, on_use):
        super().__init__()
        self.on_use = on_use

    def eventFilter(self, _obj, e):
        if e.type() in (QEvent.KeyPress, QEvent.MouseButtonPress, QEvent.Wheel):
            self.on_use()
        return False


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        init_db()
        self.key: bytes | None = None
        self.prefs = QSettings("Valuation Records", "Valuation Records")
        self.setProperty("undressed", True)          # its parts are dressed one by one: see restyle()
        self.setWindowTitle("Valuation Records")
        self.setWindowIcon(QIcon(str(picture("app.ico"))))
        self.resize(1360, 860)
        self.viewer = None                  # the window that shows documents, made when first needed
        self.open_dir = Path(tempfile.mkdtemp(prefix="valuation-open-"))   # documents opened in other programs

        root = QWidget()
        root.setObjectName("page")
        lay = QVBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.topbar = self._topbar()
        lay.addWidget(self.topbar)
        from .updating import Updater
        self.updater = Updater(self)
        self.pending_update: Path | None = None        # an update file he double-clicked, offered once unlocked
        self.quitting_for_update = False
        lay.addWidget(_Strip(self.updater.bar))
        self.flash_label = label("", "flash", wrap=True)
        self.flash_label.hide()
        lay.addWidget(_Strip(self.flash_label))
        self.stack = QStackedWidget()
        lay.addWidget(self.stack, 1)
        self.setCentralWidget(root)

        from .formats import FormatsScreen
        from .formulas_screen import FormulasScreen
        from .lock import LockScreen
        from .property_form import PropertyScreen
        from .screens import ActivityScreen, BanksScreen, CaseScreen, CasesScreen, DashboardScreen, NewCaseScreen, \
            SettingsScreen
        self.lock_screen = LockScreen(self)
        self.screens = {"dashboard": DashboardScreen(self), "cases": CasesScreen(self), "new_case": NewCaseScreen(self),
                        "case": CaseScreen(self), "property": PropertyScreen(self), "banks": BanksScreen(self), "formats": FormatsScreen(self),
                        "formulas": FormulasScreen(self),
                        "activity": ActivityScreen(self), "settings": SettingsScreen(self)}
        self.stack.addWidget(self.lock_screen)
        for s in self.screens.values():
            self.stack.addWidget(s)
        self.current = ""

        self.idle = QTimer(self, singleShot=True, interval=IDLE_LOCK_MINUTES * 60 * 1000, timeout=self.lock)
        self._activity = _Activity(lambda: self.key and self.idle.start())
        QApplication.instance().installEventFilter(self._activity)
        self.backup_timer = QTimer(self, interval=60 * 60 * 1000, timeout=self._backup_if_due)
        self.flash_timer = QTimer(self, singleShot=True, interval=7000, timeout=self.flash_label.hide)
        QShortcut(QKeySequence("Ctrl+F"), self, activated=lambda: (self.search.setFocus(), self.search.selectAll()))
        QShortcut(QKeySequence("Ctrl+N"), self, activated=lambda: self.key and self.go("new_case"))
        QShortcut(QKeySequence("Ctrl+L"), self, activated=self.lock)
        self.lock()

    # ---------------------------------------------------------------- top bar
    def _topbar(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("topbar")
        theme.sized(bar, lambda w: w.setFixedHeight(theme.px(60)))
        bar.setMinimumWidth(1)              # the window may be narrower than the full bar: see _fit_topbar
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(24, 0, 18, 0)
        lay.setSpacing(2)
        self.logo = QLabel()
        lay.addWidget(self.logo)
        lay.addSpacing(6)
        self.brand = label("", "brand")
        lay.addWidget(self.brand)
        lay.addSpacing(28)
        self.nav: dict[str, QPushButton] = {}
        for key, text in NAV:
            b = button(text, "nav", lambda _c=False, k=key: self.go(k))
            b.setCheckable(True)
            theme.sized(b, lambda w: w.setFixedHeight(theme.px(60)))
            self.nav[key] = b
            lay.addWidget(b)
        lay.addStretch(1)
        self.search = QLineEdit()
        self.search.setObjectName("search")
        self.search.setPlaceholderText("Search cases   Ctrl+F")
        theme.sized(self.search, lambda w: w.setFixedWidth(theme.wide(240)))
        self.search_icon = self.search.addAction(icons.icon("search", 16), QLineEdit.LeadingPosition)
        self.search.returnPressed.connect(lambda: self.go("cases", q=self.search.text()))
        lay.addWidget(self.search)
        lay.addSpacing(10)
        self.theme_btn = button("", "iconbtn", self.cycle_theme)
        self.lock_btn = button("", "iconbtn", self.lock)
        self.lock_btn.setToolTip("Lock now  (Ctrl+L)")
        for b in (self.theme_btn, self.lock_btn):
            theme.sized(b, lambda w: w.setFixedSize(theme.px(38), theme.px(38)))
            lay.addWidget(b)
        return bar

    def _refresh_icons(self):
        inv = theme.colors()["ink"]
        for key, b in self.nav.items():
            b.setIcon(icons.icon(key, theme.px(18), inv))
            b.setIconSize(QSize(theme.px(18), theme.px(18)))
        self.search_icon.setIcon(icons.icon("search", theme.px(16)))
        mode = self.prefs.value("theme", "auto")
        self.theme_btn.setIcon(icons.icon(f"theme_{mode}", theme.px(20)))
        self.lock_btn.setIcon(icons.icon("lock", theme.px(20)))
        for b in (self.theme_btn, self.lock_btn):
            b.setIconSize(QSize(theme.px(20), theme.px(20)))

    def _refresh_brand(self):
        dark = theme.colors() is theme.DARK
        pix = QPixmap(str(picture("logo-white.png" if dark else "logo-black.png")))
        if not pix.isNull():
            self.logo.setPixmap(pix.scaledToHeight(theme.px(34), Qt.SmoothTransformation))
        with SessionLocal() as db:
            self.brand.setText(services.practice_name(db) or "Valuation Records")
        mode = self.prefs.value("theme", "auto")
        self.theme_btn.setToolTip({"auto": "Colours follow Windows", "light": "Light colours",
                                   "dark": "Dark colours"}[mode] + "  (click to change)")
        self._refresh_icons()

    def cycle_theme(self):
        mode = {"auto": "light", "light": "dark", "dark": "auto"}[self.prefs.value("theme", "auto")]
        self.prefs.setValue("theme", mode)
        theme.apply(QApplication.instance(), mode)
        self.restyle()

    def text_size(self) -> str:
        size = str(self.prefs.value("text_size", theme.DEFAULT_TEXT))
        return size if size in dict(theme.TEXT_SIZES) else theme.DEFAULT_TEXT

    def set_text_size(self, size: str):
        if size == self.text_size() and theme.px(100) == int(size):
            return
        self.prefs.setValue("text_size", size)
        theme.apply(QApplication.instance(), self.prefs.value("theme", "auto"), size)
        self.restyle()

    def restyle(self):
        """Give what is on screen the present look. The other screens get theirs when they are opened."""
        self.setUpdatesEnabled(False)
        try:
            for w in (self.topbar, self.updater.bar, self.flash_label, self.stack.currentWidget()):
                theme.dress_screen(w)
            if self.viewer is not None:
                theme.dress(self.viewer)
            self._refresh_brand()
            redraw = getattr(self.stack.currentWidget(), "restyled", None)
            if redraw:
                redraw()
        finally:
            self.setUpdatesEnabled(True)
        self._fit_topbar()

    def _fit_topbar(self):
        """On a narrow window or with large text, the bar gives up what matters least: the name, then the
        icons beside the words, then part of the search box."""
        if not hasattr(self, "nav"):
            return
        lay = self.topbar.layout()
        room = self.width()

        def fits() -> bool:
            lay.invalidate()
            return lay.minimumSize().width() <= room
        size = QSize(theme.px(18), theme.px(18))
        self.brand.show()
        self.search.setFixedWidth(theme.wide(240))
        for b in self.nav.values():
            b.setIconSize(size)
        if not fits():
            self.brand.hide()
        if not fits():
            for b in self.nav.values():
                b.setIconSize(QSize(0, 0))
        if not fits():
            self.search.setFixedWidth(max(90, self.search.width() - (lay.minimumSize().width() - room)))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit_topbar()

    # ---------------------------------------------------------------- moving between screens
    def go(self, name: str, **kw):
        if not self.key:
            return
        leaving = self.screens.get(self.current)
        if leaving is not None and hasattr(leaving, "can_leave") and not leaving.can_leave():
            return
        screen = self.screens[name]
        theme.dress_screen(screen)
        screen.load(**kw)
        self.stack.setCurrentWidget(screen)
        self.current = name
        if hasattr(screen, "play"):
            screen.play()
        active = {"case": "cases", "property": "cases", "formulas": "formats"}.get(name, name)
        for k, b in self.nav.items():
            b.setChecked(k == active)

    def flash(self, message: str, error: bool = False):
        self.flash_label.setText(message)
        self.flash_label.setProperty("error", error)
        self.flash_label.style().unpolish(self.flash_label)
        self.flash_label.style().polish(self.flash_label)
        self.flash_label.show()
        self.flash_timer.start()

    # ---------------------------------------------------------------- locking
    def unlocked(self, key: bytes):
        self.key = key
        lock = self.lock_screen
        leaving = lock.grab() if lock.isVisible() and moving() else None
        self.topbar.show()
        self.restyle()
        self.idle.start()
        self.backup_timer.start()
        services.maybe_backup(key)
        self.current = ""
        self.go("dashboard")
        if leaving is not None:
            Slide(self.centralWidget(), leaving)
        self.updater.start()
        self.updater.welcome_back()
        if self.pending_update is not None:
            path, self.pending_update = self.pending_update, None
            QTimer.singleShot(0, lambda: self.updater.open_file(path))

    def restored(self, key: bytes, message: str):
        """The records were replaced: start afresh on them, keeping nothing of the old ones on screen."""
        self.screens["case"].case_id = None
        if self.viewer is not None:
            self.viewer.close()
        self._clear_opened()
        self.unlocked(key)
        self.flash(message)

    def open_update_file(self, path: Path):
        """An update file was double-clicked: offer it now, or as soon as the program is unlocked."""
        self.showNormal()
        self.raise_()
        self.activateWindow()
        if self.key:
            self.updater.open_file(path)
        else:
            self.pending_update = path

    def lock(self):
        leaving = self.screens.get(self.current) if hasattr(self, "screens") else None
        if self.key and leaving is not None and getattr(leaving, "dirty", False):
            leaving.save(quiet=True)        # nothing typed is lost when the app locks itself
        if self.viewer is not None:
            self.viewer.close()             # nothing stays readable while the app is locked
        self.key = None
        self.idle.stop()
        if hasattr(self, "updater"):
            self.updater.stop()
        if hasattr(self, "backup_timer"):
            self.backup_timer.stop()
        self.topbar.hide()
        self.flash_label.hide()
        self._clear_opened()
        theme.dress(self.lock_screen)
        self.lock_screen.load()
        self.stack.setCurrentWidget(self.lock_screen)
        self.current = ""

    def _backup_if_due(self):
        if self.key:
            services.maybe_backup(self.key)

    def _clear_opened(self):
        """Documents decrypted to open in Word or a PDF viewer are removed when the app locks or closes."""
        for p in self.open_dir.glob("*"):
            try:
                p.unlink()
            except OSError:
                pass                      # still open in the other program; removed on close

    def closeEvent(self, e):
        screen = self.screens.get(self.current)
        if self.key and screen is not None and getattr(screen, "dirty", False) and not self.quitting_for_update:
            answer = QMessageBox.question(self, "Unsaved changes", "Save the changes before closing?",
                                          QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
            if answer == QMessageBox.Cancel:
                e.ignore()
                return
            if answer == QMessageBox.Save:
                screen.save(quiet=True)
        if self.viewer is not None:
            self.viewer.close()
        self._clear_opened()
        shutil.rmtree(self.open_dir, ignore_errors=True)
        super().closeEvent(e)


def first_run_needed() -> bool:
    return not vault.exists()
