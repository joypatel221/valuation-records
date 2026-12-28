"""Restore from a backup: choose one, see what is in it, then put it back."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QFileDialog, QHBoxLayout, QHeaderView, QLineEdit,
                               QMessageBox, QTableWidget, QTableWidgetItem, QVBoxLayout)
from sqlalchemy import func, select

from .. import restore
from ..config import BACKUP_DIR
from ..db import Case, SessionLocal
from ..services import Problem
from . import theme
from .widgets import button, label


class _Work(QThread):
    done = Signal(object)

    def __init__(self, work):
        super().__init__()
        self.work = work

    def run(self):
        try:
            result = self.work()
        except Problem as e:
            result = e
        except Exception as e:  # noqa: BLE001 - shown to him rather than crashing the program
            result = Problem(f"Something went wrong: {e}")
        self.done.emit(result)


def _n(count: int, what: str) -> str:
    return f"{count} {what}{'' if count == 1 else 's'}"


class RestoreDialog(QDialog):
    """After it is accepted, key opens the restored records. current: the key in use, None at first run."""

    def __init__(self, parent, current: bytes | None):
        super().__init__(parent)
        self.current, self.key, self.ready = current, None, None
        self.worker: _Work | None = None
        self.setWindowTitle("Restore from a backup")
        self.resize(theme.wide(720), theme.wide(480))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(10)
        lay.addWidget(label("Restore from a backup", "h2"))
        lay.addWidget(label(
            "Your records go back to how they were when the backup was made. What you have now is backed up "
            "first, so this can be undone." if current else
            "Connect the pen drive or disk that has your backups, then choose the one to bring back.",
            "sub", wrap=True))
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Made on", "Documents", "Where"])
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.table.setColumnWidth(0, theme.px(170))
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.ElideMiddle)
        self.table.setFocusPolicy(Qt.NoFocus)
        self.table.itemSelectionChanged.connect(self._chosen)
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.other = button("Look in another folder…", "secondary", self.pick)
        self.again = button("Look again", "secondary", lambda: self.show_found(restore.find()))
        row.addWidget(self.other)
        row.addWidget(self.again)
        row.addStretch(1)
        lay.addLayout(row)
        self.secret_label = label("This backup's password (the one used when it was made), or its recovery key",
                                  "flabel", wrap=True)
        self.secret = QLineEdit()
        self.secret.setEchoMode(QLineEdit.Password)
        self.secret.returnPressed.connect(self.start)
        lay.addWidget(self.secret_label)
        lay.addWidget(self.secret)
        self.message = label("", wrap=True)
        lay.addWidget(self.message)
        end = QHBoxLayout()
        end.addStretch(1)
        self.cancel = button("Cancel", "secondary", self.reject)
        self.go = button("Restore this backup…", on_click=self.start)
        end.addWidget(self.cancel)
        end.addWidget(self.go)
        lay.addLayout(end)
        self.found: list[restore.Found] = []
        self.show_found(restore.find())

    # ---------------------------------------------------------------- choosing
    def show_found(self, found: list[restore.Found]):
        self.found = found
        self.table.setRowCount(len(found))
        for i, f in enumerate(found):
            place = "This laptop" if f.folder.parent == BACKUP_DIR else str(f.folder.parent)
            for j, text in enumerate((f"{f.made:%d-%m-%Y  %H:%M}", str(f.documents), place)):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                self.table.setItem(i, j, item)
        self._ask_secret(self.current is None)
        self.message.setText("" if found else "No backups found. Connect the pen drive and look again, or choose the "
                                              "folder they are in.")
        if found:
            self.table.selectRow(0)
        self.go.setEnabled(bool(found))

    def pick(self):
        d = QFileDialog.getExistingDirectory(self, "Folder with the backups")
        if not d:
            return
        found = restore.look_in(Path(d))
        if found:
            self.show_found(found)
        else:
            self.message.setText("There are no backups in that folder. They are folders named like "
                                 "backup-20261224-163400.")

    def _chosen(self):
        self.message.setText("")
        self._ask_secret(self.current is None)

    def _ask_secret(self, needed: bool):
        self.secret_label.setVisible(needed)
        self.secret.setVisible(needed)

    # ---------------------------------------------------------------- restoring
    def _busy(self, text: str):
        on = bool(text)
        self.message.setText(text)
        for w in (self.table, self.other, self.again, self.secret, self.cancel, self.go):
            w.setEnabled(not on)

    def _run(self, work, then, text: str):
        self._busy(text)
        self.worker = _Work(work)
        self.worker.done.connect(lambda result: self._done(result, then))
        self.worker.start()

    def _done(self, result, then):
        self.worker.wait()
        self.worker = None
        self._busy("")
        if isinstance(result, Exception):
            self.message.setText(str(result))
            return
        then(result)

    def start(self):
        row = self.table.currentRow()
        if self.worker is not None or not 0 <= row < len(self.found):
            return
        folder, current = self.found[row].folder, self.current
        secret = self.secret.text() if self.secret.isVisibleTo(self) else ""

        def check():
            key = restore.open_with(folder, current, secret)
            return restore.prepare(folder, key) if key else None
        self._run(check, self._checked, "Checking the backup…")

    def _checked(self, ready: restore.Ready | None):
        if ready is None:
            self._ask_secret(True)
            self.secret.setFocus()
            self.message.setText("Enter this backup's password. It was made with a different one from today's records."
                                 if self.current else "Enter this backup's password or recovery key.")
            return
        text = f"The backup of {ready.made:%d-%m-%Y %H:%M} has {_n(ready.cases, 'case')} and " \
               f"{_n(ready.documents, 'document')}."
        if self.current:
            with SessionLocal() as db:
                now = db.scalar(select(func.count(Case.id)))
            text += f"\nYour records now have {_n(now, 'case')}.\n\nAnything entered or changed after the backup will " \
                    "no longer be in the program. It is backed up first, and you can bring it back the same way."
            if ready.key != self.current:
                text += "\n\nFrom then on, the program opens with this backup's password and recovery key."
        if ready.lost:
            text += f"\n\n{_n(len(ready.lost), 'document')} can't be read from this backup and will be missing: " \
                    + ", ".join(ready.lost[:6]) + ("…" if len(ready.lost) > 6 else "")
        box = QMessageBox(QMessageBox.Question, "Restore this backup", text, parent=self)
        yes = box.addButton("Restore", QMessageBox.AcceptRole)
        box.setDefaultButton(box.addButton("Cancel", QMessageBox.RejectRole))
        box.exec()
        if box.clickedButton() is not yes:
            restore.discard()
            return
        self.ready = ready
        self._run(lambda: restore.put_back(ready, self.current), self._restored,
                  "Backing up what you have now, then restoring…" if self.current else "Restoring…")

    def _restored(self, _before):
        self.key = self.ready.key
        self.accept()

    def reject(self):
        if self.worker is None:             # never closed half way
            super().reject()

    def closeEvent(self, e):
        if self.worker is not None:
            e.ignore()
        else:
            super().closeEvent(e)

    def said(self) -> str:
        return f"Restored the backup of {self.ready.made:%d-%m-%Y %H:%M}: {_n(self.ready.cases, 'case')}, " \
               f"{_n(self.ready.documents - len(self.ready.lost), 'document')}."
