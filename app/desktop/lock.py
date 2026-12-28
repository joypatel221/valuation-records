"""Unlocking, the recovery key, and the first-run wizard."""

from __future__ import annotations

import sys
from datetime import datetime

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QDialog, QFormLayout, QHBoxLayout, QLineEdit, QSpinBox, QVBoxLayout, QWidget,
                               QWizard, QWizardPage)

from .. import services, vault
from ..db import SessionLocal
from ..version import VERSION
from . import theme
from .survey import SurveySheet
from .widgets import button, hrule, label


offer_restore = False        # set when the records file was found damaged: a backup is offered, not the wizard


class LockScreen(QWidget):
    """The way in: a survey sheet on the left, and the password on the right."""

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.setObjectName("page")
        whole = QHBoxLayout(self)
        whole.setContentsMargins(0, 0, 0, 0)
        whole.setSpacing(0)
        self.sheet = SurveySheet()
        whole.addWidget(self.sheet, 1)
        side = self.side = QWidget()
        theme.sized(side, lambda w: w.setFixedWidth(theme.wide(470)))
        col = QVBoxLayout(side)
        col.setContentsMargins(56, 32, 56, 28)
        col.setSpacing(8)
        col.addStretch(3)
        self.greeting = label("", "welcome", wrap=True)
        col.addWidget(self.greeting)
        self.sub = label("", "sub", wrap=True)
        col.addWidget(self.sub)
        col.addSpacing(theme.px(22))
        self.entry = QWidget()
        entry = QVBoxLayout(self.entry)
        entry.setContentsMargins(0, 0, 0, 0)
        entry.setSpacing(8)
        head = QHBoxLayout()
        head.addWidget(label("Password", "flabel"))
        head.addStretch(1)
        self.show_btn = button("Show", "link", lambda: self._show_password())
        self.show_btn.setFocusPolicy(Qt.NoFocus)
        head.addWidget(self.show_btn)
        entry.addLayout(head)
        self.password = QLineEdit()
        self.password.setObjectName("password")
        self.password.setEchoMode(QLineEdit.Password)
        self.password.returnPressed.connect(self.unlock)
        self.password.textEdited.connect(lambda _t: self._say(""))
        self.password.installEventFilter(self)
        entry.addWidget(self.password)
        col.addWidget(self.entry)
        self.error = label("", "h3", wrap=True)
        self.error.hide()
        col.addWidget(self.error)
        self.caps = label("Caps Lock is on.", "sub")
        self.caps.hide()
        col.addWidget(self.caps)
        col.addSpacing(6)
        self.unlock_btn = button("Unlock", on_click=self.unlock)
        self.setup_btn = button("Set up this laptop", on_click=self.first_run)
        self.restore_btn = button("Restore from a backup…", "secondary", self.restore)
        for b in (self.unlock_btn, self.setup_btn, self.restore_btn):
            theme.sized(b, lambda w: w.setMinimumHeight(theme.px(46)))
            col.addWidget(b)
        self.forgot = button("Forgot your password? Use the recovery key", "link", self.recover)
        col.addSpacing(6)
        col.addWidget(self.forgot, 0, Qt.AlignLeft)
        col.addStretch(4)
        col.addWidget(hrule())
        col.addWidget(label(f"Valuation Records {VERSION}  ·  Everything stays on this laptop.", "sub", wrap=True))
        whole.addWidget(side)

    def load(self):
        first = not vault.exists()
        with SessionLocal() as db:
            self.sheet.practice = "" if first else services.practice_name(db)
        hour = datetime.now().hour
        self.greeting.setText("Welcome" if first else "Good morning" if 4 <= hour < 12 else
                              "Good afternoon" if hour < 17 and hour >= 12 else "Good evening")
        self.sub.setText("Let's set up your records. It takes about two minutes." if first
                         else "Enter your password to open your records.")
        for w in (self.entry, self.unlock_btn, self.forgot):
            w.setVisible(not first)
        self.setup_btn.setVisible(first)
        self.restore_btn.setVisible(first)
        self._say("")
        self._show_password(False)
        self.password.clear()
        self.password.setFocus()
        self._caps()
        if first:
            QTimer.singleShot(300, self.restore if offer_restore else self.first_run)

    def _say(self, problem: str):
        self.error.setText(problem)
        self.error.setVisible(bool(problem))

    def _show_password(self, show: bool | None = None):
        if show is None:
            show = self.password.echoMode() == QLineEdit.Password
        self.password.setEchoMode(QLineEdit.Normal if show else QLineEdit.Password)
        self.show_btn.setText("Hide" if show else "Show")

    def _caps(self):
        on = False
        if sys.platform == "win32":
            import ctypes
            on = bool(ctypes.windll.user32.GetKeyState(0x14) & 1)
        self.caps.setVisible(on and vault.exists())

    def eventFilter(self, w, e):
        if e.type() in (QEvent.KeyRelease, QEvent.FocusIn):
            self._caps()
        return False

    def showEvent(self, e):
        super().showEvent(e)
        self._fit()
        self.sheet.play()

    def hideEvent(self, e):
        super().hideEvent(e)
        self.sheet.rest()
        self.password.clear()               # nothing typed stays behind once it is open

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()

    def _fit(self):
        """The sheet gives way on a narrow window."""
        self.sheet.setVisible(self.width() - self.side.width() >= theme.px(320))
        self.layout().setAlignment(self.side, Qt.AlignHCenter if self.sheet.isHidden() else Qt.Alignment())

    def unlock(self):
        try:
            key = services.unlock(self.password.text())
        except services.Problem as p:
            self._say(str(p))
            self.password.selectAll()
            return
        self.win.unlocked(key)

    def recover(self):
        d = RecoverDialog(self)
        if d.exec() == QDialog.Accepted and d.key:
            self.win.unlocked(d.key)
            self.win.flash("New password set. Your recovery key still works; keep it safe.")

    def first_run(self):
        if vault.exists() or getattr(self, "_wizard_open", False):
            return
        self._wizard_open = True
        w = FirstRunWizard(self)
        ok = w.exec() == QDialog.Accepted and w.key
        self._wizard_open = False
        if ok and w.restored:
            self.win.restored(w.key, w.restored)
        elif ok:
            self.win.unlocked(w.key)

    def restore(self):
        """On a laptop not set up yet: bring the records back from a backup instead of starting afresh."""
        if vault.exists() or getattr(self, "_wizard_open", False):
            return
        from .restore_dialog import RestoreDialog
        self._wizard_open = True
        d = RestoreDialog(self, None)
        ok = d.exec() == QDialog.Accepted
        self._wizard_open = False
        if ok:
            self.win.restored(d.key, d.said())


class RecoverDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.key = None
        self.setWindowTitle("Use your recovery key")
        lay = QVBoxLayout(self)
        lay.addWidget(label("Enter the key you wrote down at setup, and choose a new password.", "sub", wrap=True))
        form = QFormLayout()
        self.code = QLineEdit()
        self.code.setPlaceholderText("XXXX-XXXX-XXXX-XXXX-XXXX-XXXX")
        self.new = QLineEdit()
        self.new.setEchoMode(QLineEdit.Password)
        form.addRow("Recovery key", self.code)
        form.addRow("New password (10+ characters)", self.new)
        lay.addLayout(form)
        self.error = label("", wrap=True)
        lay.addWidget(self.error)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(button("Cancel", "secondary", self.reject))
        row.addWidget(button("Set new password", on_click=self.go))
        lay.addLayout(row)
        self.resize(theme.px(480), theme.px(200))

    def go(self):
        try:
            self.key = services.recover(self.code.text(), self.new.text())
        except services.Problem as p:
            self.error.setText(str(p))
            return
        self.accept()


# ---------------------------------------------------------------- first-run wizard

class _Practice(QWizardPage):
    def __init__(self):
        super().__init__()
        self.setTitle("Your practice")
        self.setSubTitle("Everything stays on this laptop. Nothing is sent anywhere.")
        form = QFormLayout(self)
        self.practice = QLineEdit()
        self.practice.setPlaceholderText("As it should appear on your reports")
        self.practice.textChanged.connect(self.completeChanged)
        self.valuer = QLineEdit()
        self.ref = QSpinBox()
        self.ref.setRange(1, 999999)
        form.addRow("Practice name", self.practice)
        form.addRow("Valuer's name", self.valuer)
        form.addRow("First reference no.", self.ref)
        form.addRow("", label("Continue from your record book: if your last report was 903, enter 904.", "sub", wrap=True))

    def isComplete(self):
        return bool(self.practice.text().strip())


class _Password(QWizardPage):
    def __init__(self):
        super().__init__()
        self.setTitle("Choose a password")
        self.setSubTitle("It locks your documents and backups. Choose one you won't forget: at least 10 characters.")
        form = QFormLayout(self)
        self.p1, self.p2 = QLineEdit(), QLineEdit()
        for p in (self.p1, self.p2):
            p.setEchoMode(QLineEdit.Password)
            p.textChanged.connect(self.completeChanged)
        form.addRow("Password", self.p1)
        form.addRow("Password again", self.p2)
        self.msg = label("", "sub", wrap=True)
        form.addRow("", self.msg)

    def isComplete(self):
        problem = vault.password_problem(self.p1.text()) if self.p1.text() else "Enter a password."
        if not problem and self.p1.text() != self.p2.text():
            problem = "The two passwords don't match yet."
        self.msg.setText(problem or "✓ Good.")
        return problem is None

    def validatePage(self):
        wiz = self.wizard()
        if wiz.key:
            return True
        practice = wiz.page(0)
        try:
            wiz.key, wiz.recovery = services.setup(practice.practice.text(), practice.valuer.text(),
                                                   practice.ref.value(), self.p1.text(), self.p2.text())
        except services.Problem as p:
            self.msg.setText(str(p))
            return False
        return True


class _Recovery(QWizardPage):
    def __init__(self):
        super().__init__()
        self.setTitle("Write down your recovery key")
        self.setSubTitle("If you ever forget your password, this key is the only way to open your records and backups.")
        lay = QVBoxLayout(self)
        self.code = label("", "recovery")
        self.code.setAlignment(Qt.AlignCenter)
        self.code.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.code)
        lay.addWidget(label("Write it on paper and keep it away from the laptop. Don't keep it in a file on this "
                            "laptop. It won't be shown again.", wrap=True))
        lay.addWidget(hrule())
        self.done = QCheckBox("I have written it down")
        self.done.toggled.connect(self.completeChanged)
        lay.addWidget(self.done)

    def initializePage(self):
        self.code.setText(self.wizard().recovery)

    def isComplete(self):
        return self.done.isChecked()


class FirstRunWizard(QWizard):
    def __init__(self, parent):
        super().__init__(parent)
        self.key, self.recovery, self.restored = None, "", ""
        self.setWindowTitle("Set up Valuation Records")
        self.setWizardStyle(QWizard.ModernStyle)
        self.setOption(QWizard.NoBackButtonOnLastPage)
        self.setOption(QWizard.NoCancelButtonOnLastPage)
        for p in (_Practice(), _Password(), _Recovery()):
            self.addPage(p)
        self.setButtonText(QWizard.FinishButton, "Start")
        self.setButtonText(QWizard.CustomButton1, "I have a backup…")
        self.setOption(QWizard.HaveCustomButton1)
        self.customButtonClicked.connect(self.from_backup)
        self.currentIdChanged.connect(lambda i: self.button(QWizard.CustomButton1).setVisible(i == 0))
        self.resize(theme.px(620), theme.px(460))

    def from_backup(self, _which=0):
        from .restore_dialog import RestoreDialog
        d = RestoreDialog(self, None)
        if d.exec() == QDialog.Accepted:
            self.key, self.restored = d.key, d.said()
            self.accept()
