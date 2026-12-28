"""The Formats screen's Word templates: the documents a report is filled into, for the chosen format.

He brings in one of his finished reports (it becomes a template: its old values give way to «Name»
placeholders and its photos are taken out), adds a Word file that already is a template, or starts
from a plain one listing the format's fields. "Open in Word" opens a working copy; each time he
saves it in Word, the template here is updated."""

from __future__ import annotations

import io
import os
import re
import zipfile
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QHBoxLayout, QHeaderView, QInputDialog,
                               QMessageBox, QPlainTextEdit, QVBoxLayout)
from sqlalchemy import select

from .. import fields, formulas, reports, services
from ..config import DATA_DIR
from ..db import ReportFormat, ReportTemplate, SessionLocal, get_settings
from .screens import fill, register
from . import theme
from .widgets import Panel, button, label

METHODS = [("", "Any method"), (fields.LB, "L&B cases only"), (fields.COMP, "Composite cases only")]
EDITING_DIR = DATA_DIR / "editing"

HELP = ("Two kinds of placeholder are filled in. Merge fields, as in your earlier reports (Insert → Quick Parts → "
        "Field → MergeField): your workbook's names, such as Owners_Name or MV, keep working. Or type a name "
        "in braces, such as {owner_name} or {market_value}: each field's name is shown above when it is "
        "selected. A table row holding {ip_sales.price} or {shed_items.desc} is repeated for each row of "
        "that table.")


class TemplatesPanel(Panel):
    def __init__(self, win):
        super().__init__("Word templates", "filled in when a report is made")
        self.win = win
        self.format_name = ""
        self.view: fields.FormatView | None = None
        self.editing: dict[int, tuple[Path, float]] = {}
        self.add(label(HELP, "sub", wrap=True))
        self.table = register(["Template", "Used for", "Changed", "Check"])
        self.table.cellDoubleClicked.connect(lambda *_: self.edit())
        self.table.currentCellChanged.connect(lambda *_: self._picked())
        self.add(self.table)
        row = QHBoxLayout()
        row.addWidget(button("Import one of your reports…", on_click=self.import_report))
        row.addWidget(button("Add a Word template…", "secondary", self.add_file))
        row.addWidget(button("Make a starting template", "secondary", self.make_starting))
        row.addWidget(button("All names…", "secondary", self.show_names))
        row.addStretch(1)
        self.add(row)
        row2 = QHBoxLayout()
        row2.addWidget(button("Open in Word", "secondary", self.edit))
        self.method = QComboBox()
        for key, text in METHODS:
            self.method.addItem(text, key)
        self.method.setToolTip("Which cases of this format the template is for")
        self.method.activated.connect(self._set_method)
        row2.addWidget(self.method)
        row2.addWidget(button("Rename…", "secondary", self.rename))
        row2.addWidget(button("Save a copy…", "secondary", self.save_copy))
        row2.addStretch(1)
        row2.addWidget(button("Remove", "danger", self.remove))
        self.add(row2)
        self.problems = label("", "sub", wrap=True)
        self.add(self.problems)
        self.timer = QTimer(self)
        self.timer.setInterval(2000)
        self.timer.timeout.connect(self.sync)

    # ---------------------------------------------------------------- list
    def show_format(self, name: str, view: fields.FormatView):
        self.format_name, self.view = name, view
        self.title.setText(f"Word templates for {name}")
        self.refresh()

    def refresh(self, select: int | None = None):
        keep = select or self._selected_id()
        with SessionLocal() as db:
            ts = services.templates(db, self.format_name)
            rows, ids, self.unknown = [], [], {}
            for t in ts:
                unknown = services.template_unknowns(t, self.view)
                self.unknown[t.id] = unknown
                rows.append([t.title, dict(METHODS).get(t.method, "Any method"), f"{t.updated_at:%d-%m-%Y %H:%M}",
                             f"{len(unknown)} unknown name{'s' if len(unknown) != 1 else ''}" if unknown else "ok"])
                ids.append(t.id)
        fill(self.table, rows, ids, min_rows=1)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for r in range(self.table.rowCount()):
            item = self.table.item(r, 0)
            if item and item.data(Qt.UserRole) == keep:
                self.table.setCurrentCell(r, 0)
                break
        else:
            if ids:
                self.table.setCurrentCell(0, 0)
        self._picked()

    def _selected_id(self) -> int | None:
        item = self.table.item(self.table.currentRow(), 0) if self.table.currentRow() >= 0 else None
        return item.data(Qt.UserRole) if item and item.data(Qt.UserRole) else None

    def _selected(self, db) -> ReportTemplate | None:
        tid = self._selected_id()
        return db.get(ReportTemplate, tid) if tid else None

    def _picked(self):
        tid = self._selected_id()
        unknown = getattr(self, "unknown", {}).get(tid, [])
        with SessionLocal() as db:
            t = db.get(ReportTemplate, tid) if tid else None
            method = t.method if t else ""
        self.method.setCurrentIndex(max(0, self.method.findData(method)))
        self.problems.setText(("Nothing fills these names, so they will come out blank (check the spelling): "
                               + ", ".join(unknown)) if unknown else "")

    # ---------------------------------------------------------------- adding
    def _ask_method(self, title: str) -> str | None:
        items = [text for _, text in METHODS]
        text, ok = QInputDialog.getItem(self, title, "Which cases of this format is it for?", items, 0, False)
        if not ok:
            return None
        return dict((t, k) for k, t in METHODS)[text]

    def import_report(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import one of your reports", "", "Word files (*.docx)")
        if not path:
            return
        method = self._ask_method("Import a report")
        if method is None:
            return
        photos = QMessageBox.question(
            self, "Import a report", "Take that client's photos, maps and pen marks out of the template?\n\n"
            "His stamp and the letterhead stay.", QMessageBox.Yes | QMessageBox.No) == QMessageBox.Yes
        try:
            with SessionLocal() as db:
                done = services.import_report(db, self.format_name, Path(path), method, photos)
                tid = done["template"].id
        except services.Problem as p:
            self.win.flash(str(p), error=True)
            return
        msg = (f"Imported as a template, with {done['fields']} merge fields. Text typed by hand for that client "
               "is still in it: open it in Word and tidy it.")
        if done["letterhead"]:
            msg += f" Its letterhead was kept for firm {done['letterhead']} (see Settings)."
        self.win.flash(msg)
        self.refresh(select=tid)

    def add_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Add a Word template", "", "Word files (*.docx)")
        if not path:
            return
        method = self._ask_method("Add a template")
        if method is None:
            return
        try:
            with SessionLocal() as db:
                tid = services.add_template_file(db, self.format_name, Path(path), method).id
        except services.Problem as p:
            self.win.flash(str(p), error=True)
            return
        self.win.flash("Template added.")
        self.refresh(select=tid)

    def make_starting(self):
        with SessionLocal() as db:
            fmt = db.scalar(select(ReportFormat).where(ReportFormat.name == self.format_name))
            if fmt is None:
                return
            tid = services.starting_template(db, fmt).id
        self.win.flash("Made a starting template listing this format's fields. Open it in Word to lay it out.")
        self.refresh(select=tid)

    # ---------------------------------------------------------------- changing
    def _set_method(self):
        with SessionLocal() as db:
            t = self._selected(db)
            if t:
                services.update_template(db, t, method=self.method.currentData())
        self.refresh()

    def rename(self):
        with SessionLocal() as db:
            t = self._selected(db)
            if not t:
                return
            title, ok = QInputDialog.getText(self, "Rename template", "Name:", text=t.title)
            if ok:
                services.update_template(db, t, title=title)
        self.refresh()

    def save_copy(self):
        with SessionLocal() as db:
            t = self._selected(db)
            if not t:
                return
            title, content = t.title, t.content
        path, _ = QFileDialog.getSaveFileName(self, "Save a copy", f"{_safe(title)}.docx", "Word files (*.docx)")
        if path:
            Path(path).write_bytes(content)
            self.win.flash("Saved.")

    def remove(self):
        with SessionLocal() as db:
            t = self._selected(db)
            if not t:
                return
            if QMessageBox.question(self, "Remove template", f"Remove the template {t.title}? Reports already "
                                    "made stay as they are.") != QMessageBox.Yes:
                return
            self.editing.pop(t.id, None)
            services.delete_template(db, t)
        self.refresh()

    # ---------------------------------------------------------------- editing in Word
    def edit(self):
        with SessionLocal() as db:
            t = self._selected(db)
            if not t:
                return
            tid, title, content = t.id, t.title, t.content
        EDITING_DIR.mkdir(parents=True, exist_ok=True)
        path = EDITING_DIR / f"{tid} {_safe(title)}.docx"
        if tid not in self.editing or not path.exists():
            try:
                path.write_bytes(content)
            except OSError:
                self.win.flash("That template is already open in Word.", error=True)
                return
        self.editing[tid] = (path, path.stat().st_mtime)
        os.startfile(str(path))  # noqa: S606 - opens in Word, as a double-click would
        self.timer.start()
        self.win.flash("Opened in Word. Each time you save it there, the template here is updated.")

    def sync(self):
        """Bring in what was saved in Word."""
        changed = []
        for tid, (path, seen) in list(self.editing.items()):
            try:
                mtime = path.stat().st_mtime
            except OSError:
                self.editing.pop(tid, None)
                continue
            if mtime == seen:
                continue
            try:
                data = path.read_bytes()
                with zipfile.ZipFile(io.BytesIO(data)) as z:
                    if z.testzip() is not None:
                        continue
            except (OSError, zipfile.BadZipFile):
                continue          # Word is still writing it; next time
            with SessionLocal() as db:
                t = db.get(ReportTemplate, tid)
                if t is None:
                    self.editing.pop(tid, None)
                    continue
                services.update_template(db, t, content=data)
                changed.append(t.title)
            self.editing[tid] = (path, mtime)
        if not self.editing:
            self.timer.stop()
        if changed:
            self.win.flash("Saved from Word: " + ", ".join(changed) + ".")
            if self.isVisible():
                self.refresh()

    # ---------------------------------------------------------------- names
    def show_names(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("Names a template can use")
        dlg.resize(theme.wide(640), 640)
        lay = QVBoxLayout(dlg)
        lay.addWidget(label("Type a name in braces, {like_this}, or use it as a merge field.", "sub", wrap=True))
        text = QPlainTextEdit()
        text.setReadOnly(True)
        text.setPlainText(_names_text(self.view))
        lay.addWidget(text)
        lay.addWidget(button("Close", "secondary", dlg.accept))
        dlg.exec()


def _safe(title: str) -> str:
    return re.sub(r'[<>:"/\\|?*]', "-", title).strip(" .")[:80] or "template"


def _names_text(view: fields.FormatView | None) -> str:
    from types import SimpleNamespace
    blank = SimpleNamespace(ref_no=0, purpose="", allotted_by="", allotment_date=None, inspection_date=None,
                            report_date=None, branch=None, clients=[])
    v = reports.values_for(blank, {}, fields.compute({}, {}), {}, view)
    with SessionLocal() as db:
        own = formulas.own_names(get_settings(db))
    labels = {}
    for _, title, fs in fields.SECTIONS:
        for f in fs:
            labels[f.name] = f"{title}: {f.label}"
    if view:
        for name in view.known:
            labels[name] = view.label(name)
    lines = ["THE CASE AND THE PRACTICE",
             *[f"  {{{k}}}" for k in ("ref_no", "report_date", "inspection_date", "allotment_date", "allotted_by",
                                      "purpose", "bank_name", "bank_short", "branch", "bank_city", "clients",
                                      "file_name", "today", "practice_name", "valuer_name", "registration_no",
                                      "practice_address", "phone", "email", "valuer_pan", "valuer_mobile",
                                      "valuer_capacity", "valuer_place")],
             "", "VALUES WORKED OUT (blank when a case doesn't have them)",
             *[f"  {{{k}}}" for k in reports.RESULT_NAMES],
             *(["", "YOUR OWN VALUES", *[f"  {{{n}}}    {formulas.title(f)}" for n, f in own.items()]] if own else []),
             "", "TABLES (in a table row; the row repeats for each entry)",
             *[f"  {{{t}.{c}}}" for t, rows in v.tables.items()
               for c in (["n", *[c.name for c in fields.TABLES[t].cols]] if t in fields.TABLES
                         else ["n", "desc", "area", "rate", "lump", "amount"] if t == "shed_items"
                         else ["n", "desc", "area"])],
             "", "THE PROPERTY FORM",
             *[f"  {{{k}}}    {labels[k]}" for k in labels],
             "", "YOUR WORKBOOK'S MERGE FIELDS (as in your earlier reports)",
             "  " + ", ".join(v.workbook)]
    return "\n".join(lines)
