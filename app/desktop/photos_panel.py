"""The case screen's Photos panel: the site photos, location maps and Jantri screenshots that go in the
report, in order. Pictures are added with the button or dropped from Explorer, put in order by dragging,
and each can get a caption, a turn, a place on the cover, or be left out."""

from __future__ import annotations

import math
import os

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QHBoxLayout, QInputDialog, QListView, QListWidget,
                               QListWidgetItem, QMenu, QMessageBox)

from .. import services
from ..db import Case, Document, SessionLocal
from . import theme
from .widgets import Panel, button, label

PICTURES = "Pictures (*.jpg *.jpeg *.png *.tif *.tiff *.heic)"
THUMB = QSize(200, 150)
CELL = QSize(222, 212)
KIND_NOTE = {"Location map": "Map", "Jantri screenshot": "Jantri"}

HELP = ("Site photos print two across on the photo pages, in this order. The cover shows the two marked "
        "for it, or else the first two. Maps and Jantri screenshots print full width. Drag to change the "
        "order; drop pictures from Explorer to add them.")


def _cell() -> QSize:
    """A thumbnail and the lines of words under it, which grow with the text."""
    return QSize(CELL.width(), THUMB.height() + theme.px(CELL.height() - THUMB.height()))


class PhotoList(QListWidget):
    """Thumbnails in rows. Dragging inside puts them in order; files dropped from outside are added."""
    files_dropped = Signal(list)
    reordered = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("photos")
        self.setViewMode(QListView.IconMode)
        self.setIconSize(THUMB)
        self.setResizeMode(QListView.Adjust)
        self.setMovement(QListView.Snap)
        self.setWrapping(True)
        self.setWordWrap(True)
        self.setSpacing(0)
        self.setUniformItemSizes(True)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.setDefaultDropAction(Qt.MoveAction)
        self.setAcceptDrops(True)
        theme.sized(self, lambda w: (w.setGridSize(_cell()), w.setMinimumHeight(_cell().height() + 12)))

    def _outside(self, e) -> bool:
        return e.source() is not self and e.mimeData().hasUrls()

    def dragEnterEvent(self, e):
        if self._outside(e):
            e.acceptProposedAction()
        else:
            super().dragEnterEvent(e)

    def dragMoveEvent(self, e):
        if self._outside(e):
            e.acceptProposedAction()
        else:
            super().dragMoveEvent(e)

    def dropEvent(self, e):
        if self._outside(e):
            paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
            e.acceptProposedAction()
            if paths:
                self.files_dropped.emit(paths)
            return
        super().dropEvent(e)
        self.reordered.emit()

    def fit_height(self):
        per_row = max(1, ((self.viewport().width() or 900) - 24) // _cell().width())
        rows = max(1, math.ceil(self.count() / per_row))
        self.setFixedHeight(min(rows, 3) * _cell().height() + 12)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.fit_height()

    def ids(self) -> list[int]:
        return [self.item(i).data(Qt.UserRole) for i in range(self.count())]

    def selected_ids(self) -> list[int]:
        return [it.data(Qt.UserRole) for it in self.selectedItems()]


def _icon(thumb: bytes | None, faded: bool) -> QIcon:
    pix = QPixmap()
    if not thumb or not pix.loadFromData(thumb):
        pix = QPixmap(THUMB)
        pix.fill(Qt.lightGray)
    pix = pix.scaled(THUMB, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    canvas = QPixmap(THUMB)
    canvas.fill(Qt.transparent)
    p = QPainter(canvas)
    if faded:
        p.setOpacity(0.3)
    p.drawPixmap((THUMB.width() - pix.width()) // 2, (THUMB.height() - pix.height()) // 2, pix)
    p.end()
    return QIcon(canvas)


class PhotosPanel(Panel):
    def __init__(self, win, on_change=None):
        super().__init__("Photos for the report", "in report order")
        self.win, self.on_change = win, on_change
        self.case_id: int | None = None
        self.add(label(HELP, "sub", wrap=True))
        self.list = PhotoList()
        self.list.files_dropped.connect(lambda paths: self._add(paths, "Photo"))
        self.list.reordered.connect(self._reordered)
        self.list.itemDoubleClicked.connect(lambda it: self.open(it.data(Qt.UserRole)))
        self.list.itemSelectionChanged.connect(self._selection)
        self.add(self.list)
        self.empty = label("No photos yet. Add the site photos, or drop them here from Explorer.", "sub")
        self.add(self.empty)

        row = QHBoxLayout()
        row.addWidget(button("Add photos…", on_click=lambda: self.pick("Photo")))
        other = button("Add a map or Jantri screenshot", "secondary")
        menu = QMenu(other)
        menu.addAction("Location map (Google satellite view)…", lambda: self.pick("Location map"))
        menu.addAction("Jantri screenshot (GARVI)…", lambda: self.pick("Jantri screenshot"))
        other.setMenu(menu)
        row.addWidget(other)
        row.addSpacing(16)
        self.b_caption = button("Caption…", "secondary", self.caption)
        self.b_turn = button("Turn ↻", "secondary", lambda: self.change(turn=90))
        self.b_cover = button("On the cover", "secondary", self.toggle_cover)
        self.b_out = button("Leave out", "secondary", self.toggle_out)
        self.b_remove = button("Remove", "secondary", self.remove)
        for b in (self.b_caption, self.b_turn, self.b_cover, self.b_out, self.b_remove):
            row.addWidget(b)
        row.addStretch(1)
        self.add(row)
        self._selection()

    # ------------------------------------------------------------ showing

    def load(self, db, case: Case, docs: list[Document], coords=None):
        self.case_id = case.id
        keep = set(self.list.selected_ids())
        self.list.clear()
        n = 0
        for d in docs:
            ph = d.photo
            if d.kind == "Photo":
                n += 1
            status = [KIND_NOTE.get(d.kind, "")]
            if not ph.place:
                status.append("Left out")
            elif ph.place == "cover":
                status.append("Cover")
            if not ph.readable:
                status.append("Can't be printed: save as JPG")
            tip = [d.filename]
            if ph.taken_at:
                status.append(f"{ph.taken_at:%d-%m-%Y}")
                tip.append(f"Taken {ph.taken_at:%d-%m-%Y %H:%M}")
            if ph.latitude is not None:
                tip.append(f"Geotag {ph.latitude:.5f}, {ph.longitude:.5f}")
                if coords:
                    km = services._km(coords[0], coords[1], ph.latitude, ph.longitude)
                    status.append(f"{km:.1f} km away" if km >= 0.1 else "at the site")
            elif d.kind == "Photo":
                tip.append("No geotag in this photo")
            title = ph.caption or d.filename
            head = f"{n}. {title}" if d.kind == "Photo" else title
            it = QListWidgetItem(_icon(ph.thumb, not ph.place), head + "\n" + " · ".join(s for s in status if s))
            it.setData(Qt.UserRole, d.id)
            it.setToolTip("\n".join(tip))
            it.setTextAlignment(Qt.AlignHCenter | Qt.AlignTop)
            it.setFlags(it.flags() | Qt.ItemIsDragEnabled)
            if not ph.place:
                it.setForeground(Qt.gray)
            self.list.addItem(it)
            if d.id in keep:
                it.setSelected(True)
        self.list.setVisible(bool(docs))
        self.empty.setVisible(not docs)
        self.list.fit_height()
        self._selection()

    def _selection(self):
        ids = self.list.selected_ids()
        for b in (self.b_caption, self.b_turn, self.b_cover, self.b_out, self.b_remove):
            b.setEnabled(bool(ids))
        self.b_caption.setEnabled(len(ids) == 1)
        if not ids:
            return
        with SessionLocal() as db:
            docs = [db.get(Document, i) for i in ids]
            docs = [d for d in docs if d is not None and d.photo is not None]
            self.b_cover.setText("Off the cover" if docs and all(d.photo.place == "cover" for d in docs)
                                 else "On the cover")
            self.b_cover.setEnabled(any(d.kind == "Photo" for d in docs))
            self.b_out.setText("Put back in" if docs and all(not d.photo.place for d in docs) else "Leave out")

    # ------------------------------------------------------------ changing

    def _done(self, message: str = ""):
        if message:
            self.win.flash(message)
        if self.on_change:
            self.on_change()

    def pick(self, kind: str):
        paths, _ = QFileDialog.getOpenFileNames(self, "Add " + ("photos" if kind == "Photo" else kind.lower()),
                                                "", PICTURES)
        if paths:
            self._add(paths, kind)

    def _add(self, paths: list[str], kind: str):
        with SessionLocal() as db:
            case = db.get(Case, self.case_id)
            added, problems = services.add_photos(db, case, paths, self.win.key, kind)
        for p in problems:
            self.win.flash(p, error=True)
        self._done(f"Added {len(added)} picture{'s' if len(added) != 1 else ''}." if added else "")

    def _reordered(self):
        with SessionLocal() as db:
            services.order_photos(db, db.get(Case, self.case_id), self.list.ids())
        self._done()

    def change(self, **kw):
        with SessionLocal() as db:
            for i in self.list.selected_ids():
                doc = db.get(Document, i)
                if doc is not None:
                    services.set_photo(db, doc, self.win.key, **kw)
        self._done()

    def caption(self):
        ids = self.list.selected_ids()
        if len(ids) != 1:
            return
        with SessionLocal() as db:
            doc = db.get(Document, ids[0])
            old = doc.photo.caption if doc and doc.photo else ""
        text, ok = QInputDialog.getText(self, "Caption", "Printed under the picture (leave empty for none):",
                                        text=old)
        if ok:
            self.change(caption=text)

    def toggle_cover(self):
        self.change(place="photos" if self.b_cover.text() == "Off the cover" else "cover")

    def toggle_out(self):
        self.change(place="photos" if self.b_out.text() == "Put back in" else "")

    def open(self, doc_id: int):
        from .viewer import view_document
        view_document(self.win, doc_id)

    def remove(self):
        ids = self.list.selected_ids()
        if not ids:
            return
        what = "this picture" if len(ids) == 1 else f"these {len(ids)} pictures"
        if QMessageBox.question(self, "Remove", f"Remove {what} from the case?") != QMessageBox.Yes:
            return
        with SessionLocal() as db:
            for i in ids:
                doc = db.get(Document, i)
                if doc is not None:
                    services.delete_document(db, doc)
        self._done("Removed.")
