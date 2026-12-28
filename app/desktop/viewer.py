"""Shows a case's documents inside the program: PDFs page by page, and pictures. A document is decrypted
into memory only; nothing readable is written to the disk, and the window empties when the app locks."""

from __future__ import annotations

import os
from pathlib import Path

import pypdfium2 as pdfium
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRect, QSize, Qt
from PySide6.QtGui import QColor, QImage, QImageIOHandler, QImageReader, QPainter, QPixmap, QTransform
from PySide6.QtWidgets import QDialog, QFileDialog, QHBoxLayout, QScrollArea, QVBoxLayout, QWidget

from .. import storage
from ..db import Document, SessionLocal
from . import theme
from .widgets import button, label

MOST_PIXELS = 30_000_000        # one page drawn no larger than this, whatever the zoom
KEEP_PAGES = 6                  # drawn pages kept in memory


class CannotShow(Exception):
    """This kind of file is opened in its own program instead."""


class PdfPages:
    def __init__(self, data: bytes):
        try:
            self.pdf = pdfium.PdfDocument(data)
            self.sizes = [self.pdf.get_page_size(i) for i in range(len(self.pdf))]
        except pdfium.PdfiumError as e:
            raise CannotShow("This PDF is damaged or has its own password.") from e
        if not self.sizes:
            raise CannotShow("This PDF has no pages.")
        self.natural = 96 / 72                          # screen pixels to a point at 100%

    def draw(self, i: int, scale: float, turn: int) -> QImage:
        page = self.pdf[i]
        try:
            bm = page.render(scale=scale, rotation=turn, prefer_bgrx=True)
            fmt = {3: QImage.Format_BGR888, 4: QImage.Format_RGB32, 1: QImage.Format_Grayscale8}[bm.n_channels]
            return QImage(bytes(bm.buffer), bm.width, bm.height, bm.stride, fmt).copy()
        finally:
            page.close()

    def close(self):
        self.pdf.close()


class PicturePages:
    """A photo or a scan; a TIFF may hold several pages."""
    natural = 1.0

    def __init__(self, data: bytes):
        self.data = QByteArray(data)
        reader, _buf = self._reader()
        n = max(1, reader.imageCount())
        self.sizes = []
        for i in range(n):
            if i:
                reader.jumpToImage(i)
            s = reader.size()
            if not s.isValid():
                break
            if reader.transformation() & QImageIOHandler.TransformationRotate90:
                s = s.transposed()
            self.sizes.append((s.width(), s.height()))
        if not self.sizes or not reader.canRead():
            raise CannotShow("This picture can't be shown here.")

    def _reader(self):
        buf = QBuffer(self.data)
        buf.open(QIODevice.ReadOnly)
        reader = QImageReader(buf)
        reader.setAutoTransform(True)                   # upright, as the phone was held
        reader.setAllocationLimit(1024)
        return reader, buf

    def draw(self, i: int, scale: float, turn: int) -> QImage:
        reader, _buf = self._reader()
        if i:
            reader.jumpToImage(i)
        img = reader.read()
        w, h = self.sizes[i]
        img = img.scaled(max(1, round(w * scale)), max(1, round(h * scale)), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        return img.transformed(QTransform().rotate(turn)) if turn else img

    def close(self):
        self.data = QByteArray()


def pages_of(filename: str, data: bytes):
    ext = Path(filename).suffix.lower()
    if ext == ".pdf":
        return PdfPages(data)
    if ext in (".jpg", ".jpeg", ".jfif", ".png", ".tif", ".tiff", ".webp", ".bmp"):
        return PicturePages(data)
    raise CannotShow("")


class _Page(QWidget):
    """One page: drawn when it first comes into view."""

    def __init__(self, view: "PagesView", i: int):
        super().__init__()
        self.view, self.i, self.pix = view, i, None

    def paintEvent(self, _e):
        if self.pix is None:
            self.pix = self.view.drawn(self)
        p = QPainter(self)
        p.fillRect(self.rect(), Qt.white)
        if self.pix is not None:
            p.drawPixmap(self.rect(), self.pix)
        p.setPen(QColor(theme.colors()["rule"]))
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))


class PagesView(QScrollArea):
    def __init__(self, on_change):
        super().__init__()
        self.setWidgetResizable(True)
        self.setAlignment(Qt.AlignHCenter)
        self.on_change = on_change
        self.src, self.pages, self.recent = None, [], []
        self.zoom, self.fit, self.turn = 1.0, True, 0
        self.verticalScrollBar().valueChanged.connect(lambda _v: self.on_change())

    def show_pages(self, src):
        self.clear()
        self.src, self.fit, self.turn = src, True, 0
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(14)
        for i in range(len(src.sizes)):
            page = _Page(self, i)
            self.pages.append(page)
            lay.addWidget(page, 0, Qt.AlignHCenter)
        lay.addStretch(1)
        self.setWidget(body)
        self.lay_out()
        self.verticalScrollBar().setValue(0)

    def clear(self):
        self.pages, self.recent = [], []
        old = self.takeWidget()
        if old is not None:
            old.hide()
            old.deleteLater()
        if self.src is not None:
            self.src.close()
            self.src = None

    def _turned(self, i: int) -> tuple[float, float]:
        w, h = self.src.sizes[i]
        return (h, w) if self.turn % 180 else (w, h)

    def lay_out(self):
        """Size every page for the present zoom, keeping his place."""
        if self.src is None:
            return
        bar = self.verticalScrollBar()
        place = bar.value() / bar.maximum() if bar.maximum() else 0
        n = self.src.natural
        if self.fit:
            widest = max(self._turned(i)[0] for i in range(len(self.pages))) * n
            self.zoom = max(0.05, (self.viewport().width() - 40) / widest)
        for page in self.pages:
            w, h = self._turned(page.i)
            page.pix = None
            page.setFixedSize(QSize(max(1, round(w * n * self.zoom)), max(1, round(h * n * self.zoom))))
            page.update()
        self.recent = []
        self.widget().adjustSize()
        bar.setValue(round(place * bar.maximum()))
        self.on_change()

    def drawn(self, page: _Page) -> QPixmap | None:
        if self.src is None:
            return None
        ratio = self.devicePixelRatioF()
        scale = self.src.natural * self.zoom * ratio
        w, h = self.src.sizes[page.i]
        if w * h * scale * scale > MOST_PIXELS:
            scale = (MOST_PIXELS / (w * h)) ** 0.5
        pix = QPixmap.fromImage(self.src.draw(page.i, scale, self.turn))
        self.recent.append(page)
        if len(self.recent) > KEEP_PAGES:
            self.recent.pop(0).pix = None
        return pix

    def set_zoom(self, zoom: float):
        self.fit = False
        self.zoom = min(max(zoom, 0.05), 6.0)
        self.lay_out()

    def current(self) -> int:
        middle = self.verticalScrollBar().value() + self.viewport().height() // 2
        return next((p.i for p in self.pages if p.geometry().bottom() >= middle), len(self.pages) - 1)

    def go_page(self, i: int):
        if 0 <= i < len(self.pages):
            self.verticalScrollBar().setValue(self.pages[i].y() - 10)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.fit and e.size().width() != e.oldSize().width():
            self.lay_out()

    def wheelEvent(self, e):
        if e.modifiers() & Qt.ControlModifier:
            self.set_zoom(self.zoom * (1.15 if e.angleDelta().y() > 0 else 1 / 1.15))
            e.accept()
        else:
            super().wheelEvent(e)


class Viewer(QDialog):
    """One window, used again for each document. The case or form behind it can still be worked in."""

    def __init__(self, win):
        super().__init__(win, Qt.Window)
        self.win, self.doc_id, self.name, self.data = win, None, "", b""
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        self.title = label("", "h2")
        lay.addWidget(self.title)
        bar = QHBoxLayout()
        self.b_out = button("−", "secondary", lambda: self.view.set_zoom(self.view.zoom / 1.25))
        self.b_out.setToolTip("Smaller")
        self.b_in = button("+", "secondary", lambda: self.view.set_zoom(self.view.zoom * 1.25))
        self.b_in.setToolTip("Larger")
        self.b_fit = button("Fit", "secondary", self._fit)
        self.b_turn = button("Turn ↻", "secondary", self._turn)
        self.b_prev = button("‹", "secondary", lambda: self.view.go_page(self.view.current() - 1))
        self.b_prev.setToolTip("Page before")
        self.where = label("")
        self.b_next = button("›", "secondary", lambda: self.view.go_page(self.view.current() + 1))
        self.b_next.setToolTip("Next page")
        for w in (self.b_out, self.b_in, self.b_fit, self.b_turn, self.b_prev, self.where, self.b_next):
            bar.addWidget(w)
        for b in (self.b_out, self.b_in, self.b_fit, self.b_turn, self.b_prev, self.b_next):
            b.setAutoDefault(False)
        bar.addStretch(1)
        save = button("Save a copy…", "secondary", lambda: save_copy(self, self.win, self.doc_id))
        save.setAutoDefault(False)
        bar.addWidget(save)
        lay.addLayout(bar)
        self.view = PagesView(self._place)
        lay.addWidget(self.view, 1)

    def show_doc(self, doc_id: int, title: str, src):
        first = self.doc_id is None
        self.doc_id = doc_id
        self.title.setText(title)
        self.setWindowTitle(title)
        if first:
            room = self.win.screen().availableGeometry()
            w, h = min(theme.px(860), room.width() - 40), room.height() - 60
            self.setGeometry(QRect(room.right() - w - 10, room.top() + 40, w, h))
        self.show()
        self.view.show_pages(src)
        self.raise_()
        self.activateWindow()
        self.view.setFocus()

    def _fit(self):
        self.view.fit = True
        self.view.lay_out()

    def _turn(self):
        self.view.turn = (self.view.turn + 90) % 360
        self.view.lay_out()

    def _place(self):
        n = len(self.view.pages)
        i = self.view.current() if n else 0
        self.where.setText(f"Page {i + 1} of {n}")
        for w in (self.b_prev, self.where, self.b_next):
            w.setVisible(n > 1)
        self.b_prev.setEnabled(i > 0)
        self.b_next.setEnabled(i + 1 < n)

    def done(self, r):
        self.view.clear()                   # Esc, the close button and locking all come through here
        super().done(r)


def _read(win, doc_id: int) -> tuple[Document, bytes] | None:
    with SessionLocal() as db:
        doc = db.get(Document, doc_id)
        if doc is None:
            return None
        try:
            return doc, storage.load(doc.stored_name, win.key)
        except OSError:
            win.flash(f"{doc.filename} is missing from this laptop. A backup may still have it.", error=True)
            return None


def view_document(win, doc_id: int) -> None:
    """Show a document here, or in its own program (Word, Excel) when it can't be shown here."""
    got = _read(win, doc_id)
    if got is None:
        return
    doc, data = got
    try:
        src = pages_of(doc.filename, data)
    except CannotShow as e:
        if str(e):
            win.flash(f"{e} Opening it in Windows instead.")
        target = win.open_dir / f"{doc.id}-{doc.filename}"
        try:
            target.write_bytes(data)
            os.startfile(target)            # noqa: S606 - opens in the program Windows uses for that kind of file
        except OSError:
            win.flash(f"No program on this laptop could open {doc.filename}, or it is already open.", error=True)
        return
    if win.viewer is None:
        win.viewer = Viewer(win)
    win.viewer.show_doc(doc.id, f"{doc.kind}  ·  {doc.filename}", src)


def save_copy(parent, win, doc_id: int | None) -> None:
    got = _read(win, doc_id) if doc_id else None
    if got is None:
        return
    doc, data = got
    path, _ = QFileDialog.getSaveFileName(parent, "Save a copy", str(Path.home() / "Documents" / doc.filename))
    if not path:
        return
    try:
        Path(path).write_bytes(data)
        win.flash(f"Copy saved: {path}")
    except OSError as e:
        win.flash(f"The copy couldn't be saved: {e.strerror or e}", error=True)
