"""Updates inside the program: a strip under the top bar when an update file is found (on a pen drive,
in Downloads, on the desktop ...), and installing it with one click after a backup."""

from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QMessageBox, QVBoxLayout

from .. import services, updates
from ..db import SessionLocal, get_settings
from ..version import VERSION
from .widgets import button, label

LOOK_EVERY_MS = 2 * 60 * 1000            # a pen drive plugged in is noticed within two minutes


class _Found(QObject):
    found = Signal(object)


class UpdateBar(QFrame):
    """'Version 1.2.0 is ready to install' with its notes, Install now and Later."""

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.setObjectName("updatebar")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(18, 12, 18, 12)
        lay.setSpacing(16)
        text = QVBoxLayout()
        text.setSpacing(2)
        self.title = label("", "h3")
        self.notes = label("", "sub", wrap=True)
        text.addWidget(self.title)
        text.addWidget(self.notes)
        lay.addLayout(text, 1)
        self.later = button("Later", "secondary", self.dismiss)
        self.install = button("Install now", on_click=lambda: win.updater.install(self.update))
        lay.addWidget(self.later, 0, Qt.AlignVCenter)
        lay.addWidget(self.install, 0, Qt.AlignVCenter)
        self.update = None
        self.hide()

    def offer(self, update: updates.Update):
        self.update = update
        where = update.path.parent
        self.title.setText(f"Version {update.version} is ready to install")
        first = update.notes.splitlines()[0] if update.notes else ""
        self.notes.setText(f"{first}  ·  Found in {where}" if first else f"Found in {where}")
        self.notes.setToolTip(update.notes)
        self.show()

    def dismiss(self):
        if self.update is not None:
            self.win.updater.dismissed.add(str(self.update.path))
        self.hide()


class Updater:
    """Looks for update files now and then, and installs one when asked."""

    def __init__(self, win):
        self.win = win
        self.bar = UpdateBar(win)
        self.dismissed: set[str] = set()
        self._seen: dict[tuple, updates.Update | None] = {}
        self._busy = False
        self._signal = _Found()
        self._signal.found.connect(self._found)
        self.timer = QTimer(win, interval=LOOK_EVERY_MS, timeout=self.look)

    # ------------------------------------------------------------ looking
    def _extra_places(self) -> list[Path]:
        with SessionLocal() as db:
            return services.backup_destinations(get_settings(db))

    def look(self):
        """Look in the background, so the program never pauses for it."""
        if self._busy or not self.win.key:
            return
        self._busy = True
        extra = self._extra_places()
        threading.Thread(target=lambda: self._signal.found.emit(self._find(extra)), daemon=True).start()

    def _find(self, extra) -> updates.Update | None:
        try:
            return updates.find(extra)
        except Exception:                    # looking for updates must never trouble his work
            return None

    def _found(self, update):
        self._busy = False
        if update is not None and self.win.key and str(update.path) not in self.dismissed:
            self.bar.offer(update)

    def start(self):
        self.timer.start()
        QTimer.singleShot(1500, self.look)

    def stop(self):
        self.timer.stop()
        self.bar.hide()

    # ------------------------------------------------------------ installing
    def open_file(self, path: Path):
        """An update file he double-clicked or chose: check it and offer to install it."""
        try:
            update = updates.read(path)
        except updates.UpdateProblem as p:
            QMessageBox.warning(self.win, "Update", str(p))
            return
        if not update.newer:
            QMessageBox.information(self.win, "Update",
                                    f"This program is already version {VERSION}, so update {update.version} "
                                    "isn't needed.")
            return
        self.install(update)

    def install(self, update: updates.Update | None):
        if update is None or not self.win.key:
            return
        notes = f"\n\nWhat's new:\n{update.notes}" if update.notes else ""
        if QMessageBox.question(
                self.win, "Install update",
                f"Install version {update.version}? (This is {VERSION}.){notes}\n\n"
                "A backup is made first. The program closes, updates itself and opens again in about "
                "a minute. Your records stay as they are.") != QMessageBox.Yes:
            return
        win = self.win
        screen = win.screens.get(win.current)
        if screen is not None and getattr(screen, "dirty", False):
            screen.save(quiet=True)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            win.flash("Making a backup before updating…")
            QApplication.processEvents()
            results = services.run_backup(win.key)
            if results and not any(state.startswith("ok") for _, state in results):
                QApplication.restoreOverrideCursor()
                if QMessageBox.question(win, "Install update",
                                        "The backup didn't finish. Update anyway?") != QMessageBox.Yes:
                    return
                QApplication.setOverrideCursor(Qt.WaitCursor)
            setup = updates.unpack(update)
            win.prefs.setValue("update_notes", update.notes)
            win.prefs.setValue("update_from", VERSION)
            updates.launch(setup)
        except (updates.UpdateProblem, OSError) as p:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(win, "Install update", f"The update couldn't be started: {p}")
            return
        QApplication.restoreOverrideCursor()
        win.quitting_for_update = True
        win.close()

    def welcome_back(self):
        """After an update: say so once, with what changed."""
        prefs = self.win.prefs
        before = prefs.value("update_from", "")
        if not before or before == VERSION:
            return
        notes = prefs.value("update_notes", "")
        prefs.remove("update_from")
        prefs.remove("update_notes")
        first = notes.splitlines()[0] if notes else ""
        self.win.flash(f"Updated to version {VERSION}." + (f" {first}" if first else ""))
