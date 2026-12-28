"""A case's documents: add, view, name their kind, save a copy, remove. The same panel is on the case page
and on the form's Documents page."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QFileDialog, QHBoxLayout, QHeaderView, QMessageBox,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)
from sqlalchemy import select

from .. import services
from ..db import DOCUMENT_KINDS, PHOTO_KINDS, Case, Document, SessionLocal
from . import theme
from .viewer import save_copy, view_document
from .widgets import ChoiceBox, button, label

KINDS = [k for k in DOCUMENT_KINDS if k not in PHOTO_KINDS]          # pictures go under Photos
CHOOSE = "Choose what it is…"
FILES = ("Documents (*.pdf *.jpg *.jpeg *.jfif *.png *.webp *.bmp *.heic *.tif *.tiff *.docx *.doc *.xlsx *.xls)"
         ";;All files (*.*)")


def add_files(win, case_id: int, paths: list[str], kind: str) -> tuple[list[int], list[str]]:
    """Returns the ids added, and a line for each file that wasn't, saying why."""
    added, problems = [], []
    QApplication.setOverrideCursor(Qt.WaitCursor)           # a long scan takes a moment to encrypt
    try:
        with SessionLocal() as db:
            case = db.get(Case, case_id)
            for p in paths:
                try:
                    added.append(services.add_document(db, case, Path(p), kind or "Other", win.key).id)
                except services.Problem as e:
                    problems.append(f"{Path(p).name} wasn't added. {e}")
                except OSError as e:
                    problems.append(f"{Path(p).name} wasn't added. Windows couldn't read or store it: {e.strerror or e}")
    finally:
        QApplication.restoreOverrideCursor()
    return added, problems


class DocumentsPanel(QWidget):
    changed = Signal()

    def __init__(self, win):
        super().__init__()
        self.win, self.case_id, self.ids = win, None, []
        self.setAcceptDrops(True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        row = QHBoxLayout()
        self.kind = ChoiceBox()
        self.kind.addItem(CHOOSE, "")
        for k in KINDS:
            self.kind.addItem(k, k)
        self.kind.setMaxVisibleItems(16)
        row.addWidget(self.kind, 1)
        row.addWidget(button("Add documents…", on_click=lambda: self.add()))
        lay.addLayout(row)
        self.note = label("", "flash", wrap=True)
        self.note.hide()
        lay.addWidget(self.note)
        self.empty = label("No documents yet. Add them above, or drop files here from Explorer.", "sub", wrap=True)
        lay.addWidget(self.empty)
        t = self.table = QTableWidget(0, 3)
        t.setHorizontalHeaderLabels(["What it is", "File", "Added"])
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setSelectionMode(QAbstractItemView.SingleSelection)
        t.setShowGrid(False)
        t.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        t.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        t.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        theme.sized(t, lambda t: (t.verticalHeader().setDefaultSectionSize(theme.px(46)),
                                  t.setColumnWidth(0, theme.wide(210)), self._fit()))
        t.cellDoubleClicked.connect(lambda r, _c: self.view(r))
        t.itemSelectionChanged.connect(self._buttons)
        lay.addWidget(t)
        row = QHBoxLayout()
        self.b_view = button("View", "secondary", lambda: self.view())
        self.b_copy = button("Save a copy…", "secondary", self.copy)
        self.b_remove = button("Remove", "secondary", self.remove)
        for b in (self.b_view, self.b_copy, self.b_remove):
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addWidget(label("Kept encrypted on this laptop and included in every backup.", "sub", wrap=True))

    # ---------------------------------------------------------------- showing
    def load(self, case_id: int, select_id: int | None = None):
        if case_id != self.case_id:
            self.note.hide()
            self.kind.setCurrentIndex(0)
        self.case_id = case_id
        keep = select_id or self.doc_id()
        with SessionLocal() as db:
            docs = [d for d in db.scalars(select(Document).where(Document.case_id == case_id).order_by(Document.id))
                    if not services.is_photo(d)]
        self.ids = [d.id for d in docs]
        t = self.table
        t.setRowCount(0)
        t.setRowCount(len(docs))
        for r, d in enumerate(docs):
            box = ChoiceBox()
            for k in KINDS + ([d.kind] if d.kind not in KINDS else []):
                box.addItem(k, k)
            box.setCurrentIndex(box.findData(d.kind))
            box.setMaxVisibleItems(16)
            box.activated.connect(lambda _i, b=box, i=d.id: self._set_kind(i, b.currentData()))
            t.setCellWidget(r, 0, box)
            size = f"{d.size / 1048576:.1f} MB" if d.size >= 1048576 else f"{max(1, round(d.size / 1024))} KB"
            for c, text in ((1, d.filename), (2, f"{d.uploaded_at:%d-%m-%Y} · {size}")):
                item = QTableWidgetItem(text)
                item.setToolTip(d.filename)
                t.setItem(r, c, item)
        if docs:
            t.selectRow(self.ids.index(keep) if keep in self.ids else 0)
        t.setVisible(bool(docs))
        self.empty.setVisible(not docs)
        self._fit()
        self._buttons()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()

    def _fit(self):
        t = self.table
        narrow = self.width() < theme.px(520)
        t.setColumnHidden(2, narrow)                     # the file's name matters more than its date
        t.setColumnWidth(0, min(theme.wide(210), self.width() // 2) if narrow else theme.wide(210))
        rows = sum(t.rowHeight(r) for r in range(t.rowCount()))
        t.setFixedHeight(min(t.horizontalHeader().sizeHint().height() + rows + 6, theme.px(460)))

    def _buttons(self):
        on = self.doc_id() is not None
        for b in (self.b_view, self.b_copy, self.b_remove):
            b.setVisible(bool(self.ids))
            b.setEnabled(on)

    def doc_id(self, row: int | None = None) -> int | None:
        r = self.table.currentRow() if row is None else row
        return self.ids[r] if 0 <= r < len(self.ids) else None

    # ---------------------------------------------------------------- doing
    def add(self, kind: str = ""):
        if kind:
            self.kind.setCurrentIndex(max(self.kind.findData(kind), 0))
        paths, _ = QFileDialog.getOpenFileNames(self, "Add documents", "", FILES)
        if paths:
            self.add_paths(paths, kind)

    def add_paths(self, paths: list[str], kind: str = ""):
        kind = kind or self.kind.currentData()
        added, problems = add_files(self.win, self.case_id, paths, kind)
        lines = list(problems)
        if added:
            n = len(added)
            self.win.flash("Document added." if n == 1 else f"{n} documents added.")
            if not kind:
                lines.append("Now choose what it is, in the list." if n == 1 else "Now choose what each one is, in the list.")
            self.kind.setCurrentIndex(0)
        self.note.setText("\n".join(lines))
        self.note.setVisible(bool(lines))
        self.load(self.case_id, added[0] if added else None)
        if added:
            self.changed.emit()

    def _set_kind(self, doc_id: int, kind: str):
        with SessionLocal() as db:
            services.set_document_kind(db, db.get(Document, doc_id), kind)
        self.note.hide()
        QTimer.singleShot(0, self.changed.emit)      # after this list has closed: the page is redrawn

    def view(self, row: int | None = None):
        doc_id = self.doc_id(row)
        if doc_id is not None:
            view_document(self.win, doc_id)

    def copy(self):
        save_copy(self, self.win, self.doc_id())

    def remove(self):
        doc_id = self.doc_id()
        with SessionLocal() as db:
            doc = db.get(Document, doc_id) if doc_id else None
            if doc is None:
                return
            if QMessageBox.question(self, "Remove document", f"Remove {doc.filename} from this case?") != QMessageBox.Yes:
                return
            if self.win.viewer is not None and self.win.viewer.doc_id == doc_id:
                self.win.viewer.close()
            services.delete_document(db, doc)
        self.win.flash("Document removed.")
        self.load(self.case_id)
        self.changed.emit()

    # ---------------------------------------------------------------- dropped from Explorer
    def dragEnterEvent(self, e):
        if any(u.isLocalFile() for u in e.mimeData().urls()):
            e.acceptProposedAction()

    def dropEvent(self, e):
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        paths = [p for p in paths if Path(p).is_file()]
        e.acceptProposedAction()
        if paths:
            self.add_paths(paths)
