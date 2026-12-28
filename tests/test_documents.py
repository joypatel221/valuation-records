"""Documents in the Windows program: adding them, viewing them inside it, set phrases, and dates."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QDate, QPoint, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter, QPdfWriter  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QFileDialog, QMessageBox  # noqa: E402

from app import fields, services, storage  # noqa: E402
from app.db import Branch, Case, Document, SessionLocal  # noqa: E402

from .test_desktop import key, no_background_backup, qapp  # noqa: E402, F401


@pytest.fixture
def win(qapp, key):  # noqa: F811
    from app.desktop.window import MainWindow
    w = MainWindow()
    w.unlocked(key)
    yield w
    w.lock()


@pytest.fixture
def case_id(key):  # noqa: F811
    with SessionLocal() as db:
        case = services.create_case(db, branch_id=db.query(Branch).first().id, purpose="Housing Loan",
                                    clients=[("Raj Shah", "", "Owner")])
        return case.id


@pytest.fixture
def pdf(qapp, tmp_path):  # noqa: F811
    path = tmp_path / "deed.pdf"
    w = QPdfWriter(str(path))
    p = QPainter(w)
    for i in range(3):
        if i:
            w.newPage()
        p.drawText(400, 400, f"Page {i + 1}")
    p.end()
    return path


def pick(monkeypatch, *paths):
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", staticmethod(lambda *a, **k: ([str(p) for p in paths], "")))


def test_documents_are_added_on_the_form_without_leaving_it(win, case_id, pdf, tmp_path, monkeypatch, qapp):  # noqa: F811
    win.go("property", case_id=case_id)
    form = win.screens["property"]
    form.go_page("documents")
    assert form.docs.isVisibleTo(form)
    bad = tmp_path / "notes.txt"
    bad.write_text("x")
    pick(monkeypatch, pdf, bad)
    form.docs.add()
    assert win.current == "property" and len(form.docs.ids) == 1
    assert "notes.txt wasn't added" in form.docs.note.text() and "choose what it is" in form.docs.note.text()
    box = form.docs.table.cellWidget(0, 0)
    assert box.currentData() == "Other"
    box.setCurrentIndex(box.findData("Sale deed"))
    box.activated.emit(box.currentIndex())
    qapp.processEvents()
    with SessionLocal() as db:
        assert db.get(Document, form.docs.ids[0]).kind == "Sale deed"
    form.dirty = False
    win.go("case", case_id=case_id)                    # the same documents on the case page
    assert win.screens["case"].docs.ids == form.docs.ids


def test_a_document_the_form_asks_for_is_added_there(win, case_id, pdf, monkeypatch):
    win.go("property", case_id=case_id)
    form = win.screens["property"]
    pick(monkeypatch, pdf)
    form._upload("Acquisition notification")
    assert win.current == "property"
    with SessionLocal() as db:
        assert [d.kind for d in db.get(Case, case_id).documents] == ["Acquisition notification"]


def test_documents_open_inside_the_program_and_close_when_it_locks(win, case_id, pdf, tmp_path, monkeypatch):
    img = QImage(60, 40, QImage.Format_RGB32)
    img.fill(QColor("#c02020"))
    img.save(str(tmp_path / "scan.png"))
    monkeypatch.setattr(os, "startfile", lambda *a: pytest.fail("opened in another program"), raising=False)
    win.go("case", case_id=case_id)
    docs = win.screens["case"].docs
    docs.add_paths([str(pdf), str(tmp_path / "scan.png")], "Sale deed")
    docs.view(0)
    v = win.viewer
    assert v.isVisible() and len(v.view.pages) == 3 and v.where.text() == "Page 1 of 3"
    assert v.view.drawn(v.view.pages[2]).width() > 100
    assert not list(win.open_dir.glob("*"))             # nothing readable on the disk
    w, h = v.view.pages[0].width(), v.view.pages[0].height()
    v._turn()
    assert v.view.pages[0].width() / v.view.pages[0].height() == pytest.approx(h / w, rel=0.02)
    docs.view(1)
    assert len(v.view.pages) == 1 and v.view.drawn(v.view.pages[0]).toImage().pixelColor(5, 5) == QColor("#c02020")
    win.lock()
    assert not v.isVisible() and not v.view.pages and v.view.src is None


def test_a_file_that_cannot_be_shown_goes_to_its_own_program(win, case_id, tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(os, "startfile", lambda p, *a: opened.append(p), raising=False)
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"%PDF-1.4 nothing here")
    win.go("case", case_id=case_id)
    docs = win.screens["case"].docs
    docs.add_paths([str(broken)], "Other")
    docs.view(0)
    assert len(opened) == 1 and opened[0].name.endswith("broken.pdf")


def test_removing_and_saving_a_copy(win, case_id, pdf, tmp_path, monkeypatch):
    win.go("case", case_id=case_id)
    docs = win.screens["case"].docs
    docs.add_paths([str(pdf)], "Sale deed")
    copy = tmp_path / "copy.pdf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (str(copy), "")))
    docs.copy()
    assert copy.read_bytes() == pdf.read_bytes()
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    docs.remove()
    assert docs.ids == [] and docs.empty.isVisibleTo(docs)


@pytest.mark.parametrize("name,data,ok", [
    ("a.pdf", b"\r\n%PDF-1.4", True), ("a.pdf", b"not one", False), ("a.jfif", b"\xff\xd8\xff\xe0", True),
    ("a.webp", b"RIFF\0\0\0\0WEBPVP8 ", True), ("a.exe", b"MZ", False)])
def test_kinds_of_file_accepted(name, data, ok):
    assert storage.allowed(name, data) is ok


def test_a_phrase_is_its_own_entry():
    text = "Sale Deed, New Approved Plan"
    assert not fields.has_phrase(text, "Approved Plan")
    both = fields.set_phrase(text, "Approved Plan", True)
    assert both == "Sale Deed, New Approved Plan, Approved Plan"
    assert fields.set_phrase(both, "Approved Plan", False) == text
    assert fields.set_phrase(both, "Sale Deed", False) == "New Approved Plan, Approved Plan"
    assert fields.set_phrase("", "Sale Deed", True) == "Sale Deed"
    assert fields.set_phrase("Sale Deed", "Sale Deed", False) == ""
    f = fields.ALL_FIELDS["cons_illegal"]
    one, two = f.picks[:2]
    lines = fields.set_phrase(fields.set_phrase("", one, True, f.joiner), two, True, f.joiner)
    assert fields.has_phrase(lines, one) and fields.has_phrase(lines, two)
    assert two not in fields.set_phrase(lines, two, False, f.joiner)


def test_tick_list_shows_and_changes_the_text(win, case_id):
    win.go("property", case_id=case_id)
    f = win.screens["property"].fields["docs_provided"]
    f.set_value("Sale Deed, a note of his own")
    f._open_ticks()
    items = {f.ticks.list.item(i).text(): f.ticks.list.item(i) for i in range(f.ticks.list.count())}
    assert [t for t, i in items.items() if i.checkState() == Qt.Checked] == ["Sale Deed"]
    f.ticks._flip(items["Index-2"])
    f.ticks._flip(items["Sale Deed"])
    assert f.value() == "a note of his own, Index-2"
    f.ticks.find.setText("lease")
    assert all("lease" in t.lower() for t, i in items.items() if not i.isHidden())
    f.ticks.close()


def test_date_box_opens_a_calendar(qapp):  # noqa: F811
    from app.desktop.widgets import DateBox
    d = DateBox()
    d.resize(220, 34)
    d.show()
    assert d.value() == ""
    QTest.mouseClick(d.lineEdit(), Qt.LeftButton)       # anywhere in an empty box
    assert d.popup.isVisible() and d.popup.cal.selectedDate() == QDate.currentDate()
    d.popup._pick(QDate(1987, 3, 9))
    assert d.value() == "1987-03-09" and not d.popup.isVisible()
    QTest.mouseClick(d, Qt.LeftButton, pos=QPoint(d.width() - 6, 12))
    assert d.popup.isVisible() and d.popup.year.currentText() == "1987" and d.popup.month.currentText() == "March"
    d.popup.year.setCurrentText("2024")
    d.popup._turn()
    assert d.popup.cal.yearShown() == 2024
    from app.desktop.popups import BLANK_DATE
    d.popup._pick(BLANK_DATE)
    assert d.value() == "" and d.as_date() is None
