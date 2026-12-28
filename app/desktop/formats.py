"""Report formats: the valuer changes what each format's form asks for, without a programmer.

Each format (CBI,UBI, SBI, CBDT, Form 170, and copies of them) lists its sections and fields. He can
rename, reorder, hide and show them, move a field to another section, add his own fields and sections,
and copy a format into a new one. Fields that the values are worked out from stay in the program; in a
format they can only be renamed, moved or hidden. Hiding never deletes answers already saved in cases."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QInputDialog, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QPlainTextEdit, QTreeWidget, QTreeWidgetItem, QDialog,
                               QFormLayout, QVBoxLayout, QWidget)

from .. import fields, formulas, services
from ..db import ReportFormat, SessionLocal
from .screens import Page
from . import theme
from .widgets import Panel, Switch, button, hrule, label

KIND_NAMES = {**fields.CUSTOM_KINDS, "picklist": "Text with phrase list", "select": "Choice from a list"}
SECTION, FIELD = 1, 2


class AddFormat(QDialog):
    """A new format: its name, and which set of questions it starts from."""

    def __init__(self, parent):
        super().__init__(parent)
        self.fmt_id = None
        self.setWindowTitle("Add a report format")
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit()
        self.name.setPlaceholderText("For example: SBI")
        self.base = QComboBox()
        for key, text in services.STARTERS.items():
            self.base.addItem(text, key)
        form.addRow("Name", self.name)
        form.addRow("Starts from", self.base)
        lay.addLayout(form)
        lay.addWidget(label("It starts with every standard question. Hide, rename or add questions afterwards.", "sub",
                            wrap=True))
        self.error = label("", wrap=True)
        lay.addWidget(self.error)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(button("Cancel", "secondary", self.reject))
        row.addWidget(button("Add format", on_click=self.go))
        lay.addLayout(row)
        self.resize(theme.px(480), theme.px(220))

    def go(self):
        with SessionLocal() as db:
            try:
                self.fmt_id = services.add_format(db, self.name.text(), self.base.currentData()).id
            except services.Problem as p:
                self.error.setText(str(p))
                return
        self.accept()


class FormatsScreen(Page):
    def __init__(self, win):
        super().__init__(win, "Report formats", "formats")
        self.set_crumb("What each format's property form asks for")
        self.actions.addWidget(button("Formulas…", "secondary", lambda: win.go("formulas")))
        self.fmt_id: int | None = None
        self.view: fields.FormatView | None = None
        self.dirty = False
        self.outer.addWidget(label(
            "Changes apply to every case in that format, from the next time it is opened. Hiding a field never "
            "deletes answers already saved. Fields the values are worked out from can be renamed, moved or "
            "hidden, but not removed.", "sub", wrap=True))
        self.empty = Panel("No report formats yet")
        self.empty.add(label("A report format decides what the property form asks for and which Word template the report "
                             "uses. Add one for each bank or purpose you report for.", wrap=True))
        first = QHBoxLayout()
        first.addWidget(button("Add a format…", on_click=self.add_format))
        first.addStretch(1)
        self.empty.add(first)
        self.outer.addWidget(self.empty)
        self.main = QWidget()
        cols = QHBoxLayout(self.main)
        cols.setContentsMargins(0, 0, 0, 0)
        cols.setSpacing(20)

        # formats
        left = Panel("Formats")
        theme.sized(left, lambda w: w.setFixedWidth(theme.wide(235)))
        self.list = QListWidget()
        self.list.setObjectName("sections")
        self.list.currentItemChanged.connect(self._pick_format)
        self.list.setMinimumHeight(250)
        left.add(self.list)
        for text, fn in [("Add a format…", self.add_format), ("Copy into a new format…", self.copy), ("Rename…", self.rename),
                         ("Reset the fields…", self.reset), ("Delete", self.delete)]:
            left.add(button(text, "secondary", fn))
        self.based = label("", "sub", wrap=True)
        left.add(self.based)
        left.body.addStretch(1)
        cols.addWidget(left, 0)

        # sections and fields
        mid = Panel("Sections and fields", "tick to show")
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["On the form", "Kind"])
        theme.sized(self.tree, lambda w: w.setColumnWidth(0, theme.wide(330)))
        self.tree.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tree.setMinimumHeight(520)
        self.tree.itemChanged.connect(self._ticked)
        self.tree.currentItemChanged.connect(self._pick_item)
        mid.add(self.tree)
        row = QHBoxLayout()
        row.addWidget(button("↑ Up", "secondary", lambda: self._move(-1)))
        row.addWidget(button("↓ Down", "secondary", lambda: self._move(1)))
        self.move_to = QComboBox()
        self.move_to.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.move_to.setMinimumContentsLength(6)
        self.move_to.setToolTip("Move the selected field to another section")
        row.addWidget(self.move_to, 1)
        row.addWidget(button("Move there", "secondary", self._move_to))
        mid.add(row)
        row2 = QHBoxLayout()
        row2.addWidget(button("+ Add a field…", "secondary", self.add_field))
        row2.addWidget(button("+ Add a section…", "secondary", self.add_section))
        row2.addStretch(1)
        row2.addWidget(button("Remove", "danger", self.remove))
        mid.add(row2)
        cols.addWidget(mid, 3)

        # the selected item
        right = Panel("Selected")
        theme.sized(right, lambda w: w.setFixedWidth(theme.wide(290)))
        self.what = label("Choose a section or field.", "sub", wrap=True)
        right.add(self.what)
        right.add(label("Name on the form", "flabel"))
        self.e_label = QLineEdit()
        self.e_label.textEdited.connect(self._edit_label)
        right.add(self.e_label)
        self.help_label = label("Help text, shown while it is filled in", "flabel")
        right.add(self.help_label)
        self.e_help = QPlainTextEdit()
        theme.sized(self.e_help, lambda w: w.setFixedHeight(theme.px(60)))
        self.e_help.textChanged.connect(self._edit_help)
        right.add(self.e_help)
        show_row = QHBoxLayout()
        show_row.addWidget(label("Shown on the form"), 1)
        self.e_shown = Switch()
        self.e_shown.toggled.connect(self._edit_shown)
        show_row.addWidget(self.e_shown)
        right.add(show_row)
        self.kind_label = label("Kind of answer", "flabel")
        right.add(self.kind_label)
        self.e_kind = QComboBox()
        for k, v in fields.CUSTOM_KINDS.items():
            self.e_kind.addItem(v, k)
        self.e_kind.currentIndexChanged.connect(self._edit_kind)
        right.add(self.e_kind)
        self.opts_label = label("Choices, one per line", "flabel")
        right.add(self.opts_label)
        self.e_opts = QPlainTextEdit()
        theme.sized(self.e_opts, lambda w: w.setFixedHeight(theme.px(90)))
        self.e_opts.textChanged.connect(self._edit_opts)
        right.add(self.e_opts)
        right.add(hrule())
        self.tag = label("", "mono", wrap=True)
        self.tag.setTextInteractionFlags(Qt.TextSelectableByMouse)
        right.add(self.tag)
        right.body.addStretch(1)
        cols.addWidget(right, 0)
        self.outer.addWidget(self.main)

        self.savebar = QWidget()
        bar = QHBoxLayout(self.savebar)
        bar.setContentsMargins(0, 0, 0, 0)
        bar.addStretch(1)
        self.unsaved = label("●  Unsaved changes")
        self.unsaved.hide()
        bar.addWidget(self.unsaved)
        bar.addWidget(button("Discard changes", "secondary", lambda: self._load_format(self.fmt_id, force=True)))
        bar.addWidget(button("Save format", on_click=self.save))
        self.outer.addWidget(self.savebar)
        from .templates_panel import TemplatesPanel
        self.templates = TemplatesPanel(win)
        self.outer.addWidget(self.templates)
        self.outer.addStretch(1)
        self._editing = False
        self._set_editor(None)

    # ---------------------------------------------------------------- formats list
    def load(self, select_id: int | None = None, format_name: str = "", **kw):
        with SessionLocal() as db:
            rows = services.formats(db)
            if format_name:
                select_id = next((f.id for f in rows if f.name == format_name), select_id)
                self._scroll_to_templates = True
            info = [(f.id, f.name, f.base, f.name == f.base, services.cases_using(db, f)) for f in rows]
        self.empty.setVisible(not info)
        for w in (self.main, self.savebar, self.templates):
            w.setVisible(bool(info))
        self.list.blockSignals(True)
        self.list.clear()
        for fid, name, base, standard, n in info:
            item = QListWidgetItem(f"{name}\n{n or 'no'} case{'s' if n != 1 else ''}")
            item.setData(Qt.UserRole, fid)
            self.list.addItem(item)
        self.list.blockSignals(False)
        if not info:
            self.fmt_id, self.view = None, None
            self.set_dirty(False)
            return
        ids = [i[0] for i in info]
        want = next((i for i in (select_id, self.fmt_id) if i in ids), ids[0])
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.UserRole) == want:
                self.list.setCurrentRow(i)
                break
        self._load_format(want, force=True)

    def _pick_format(self, item, _prev):
        if item is None or item.data(Qt.UserRole) == self.fmt_id:
            return
        if not self.can_leave():
            self.list.blockSignals(True)
            for i in range(self.list.count()):
                if self.list.item(i).data(Qt.UserRole) == self.fmt_id:
                    self.list.setCurrentRow(i)
            self.list.blockSignals(False)
            return
        self._load_format(item.data(Qt.UserRole), force=True)

    def _load_format(self, fmt_id, force=False):
        if fmt_id is None:
            return
        with SessionLocal() as db:
            fmt = db.get(ReportFormat, fmt_id)
            if fmt is None:
                return
            self.fmt_id = fmt.id
            self.view = services.view_of(db, fmt)
            self.based.setText(f"Based on: {services.STARTERS.get(fmt.base, fmt.base)}. Every case set to this format "
                               "uses this list.")
        self._fill_tree()
        self.set_dirty(False)
        self.templates.show_format(self.view.name, self.view)
        if getattr(self, "_scroll_to_templates", False):     # came from a case's "add a template"
            self._scroll_to_templates = False
            QTimer.singleShot(0, lambda: self.ensureWidgetVisible(self.templates))

    def _selected_format(self, db) -> ReportFormat:
        return db.get(ReportFormat, self.fmt_id)

    def add_format(self):
        if not self.can_leave():
            return
        d = AddFormat(self)
        if d.exec() == AddFormat.Accepted:
            self.win.flash(f"Added {d.name.text().strip()}. Change what it asks for, then add its Word template below.")
            self.load(select_id=d.fmt_id)

    def copy(self):
        if not self.can_leave():
            return
        with SessionLocal() as db:
            src = self._selected_format(db)
            name, ok = QInputDialog.getText(self, "Copy format", f"Name of the new format (a copy of {src.name}):",
                                            text=f"{src.name} (new)")
            if not ok:
                return
            try:
                new = services.copy_format(db, src, name)
            except services.Problem as p:
                self.win.flash(str(p), error=True)
                return
            new_id, new_name = new.id, new.name
        self.win.flash(f"Made {new_name}. Change its fields, then save. Choose it on a case under Report format.")
        self.load(select_id=new_id)

    def rename(self):
        if not self.can_leave():
            return
        with SessionLocal() as db:
            fmt = self._selected_format(db)
            name, ok = QInputDialog.getText(self, "Rename format", "New name:", text=fmt.name)
            if not ok:
                return
            try:
                moved = services.rename_format(db, fmt, name)
            except services.Problem as p:
                self.win.flash(str(p), error=True)
                return
        self.win.flash(f"Renamed. {moved} case{'s' if moved != 1 else ''} moved to the new name." if moved else "Renamed.")
        self.load()

    def reset(self):
        with SessionLocal() as db:
            fmt = self._selected_format(db)
            if QMessageBox.question(self, "Reset format", f"Put {fmt.name} back to the standard fields? Your own "
                                    "fields leave the form; answers already saved in cases stay.") != QMessageBox.Yes:
                return
            try:
                services.reset_format(db, fmt)
            except services.Problem as p:
                self.win.flash(str(p), error=True)
                return
        self.win.flash("Reset to the standard fields.")
        self._load_format(self.fmt_id, force=True)

    def delete(self):
        with SessionLocal() as db:
            fmt = self._selected_format(db)
            if QMessageBox.question(self, "Delete format", f"Delete {fmt.name}?") != QMessageBox.Yes:
                return
            try:
                services.delete_format(db, fmt)
            except services.Problem as p:
                self.win.flash(str(p), error=True)
                return
        self.fmt_id = None
        self.set_dirty(False)
        self.win.flash("Format deleted.")
        self.load()

    # ---------------------------------------------------------------- the tree
    def _fill_tree(self, keep: str | None = None):
        self._editing = True
        self.tree.clear()
        self.move_to.clear()
        select = None
        for s in self.view.sections:
            top = QTreeWidgetItem([s["title"], "your section" if s["custom"] else "section"])
            top.setData(0, Qt.UserRole, (SECTION, s["key"]))
            flags = top.flags() | Qt.ItemIsUserCheckable
            top.setFlags(flags if s["key"] not in fields.LOCKED_SECTIONS else top.flags())
            top.setCheckState(0, Qt.Unchecked if s["hidden"] else Qt.Checked)
            f = top.font(0)
            f.setBold(True)
            top.setFont(0, f)
            self.tree.addTopLevelItem(top)
            self.move_to.addItem(f"to {s['title']}", s["key"])
            for e in s["fields"]:
                fd = self.view.effective(e)
                kind = KIND_NAMES.get(fd.control, KIND_NAMES.get(fd.kind, fd.kind))
                if fd.control == "segmented":
                    kind = "Row of buttons"
                child = QTreeWidgetItem([fd.label, ("yours · " if self.view.is_custom(e["name"]) else "") + kind])
                child.setData(0, Qt.UserRole, (FIELD, e["name"]))
                if e["name"] not in fields.LOCKED:
                    child.setFlags(child.flags() | Qt.ItemIsUserCheckable)
                    child.setCheckState(0, Qt.Unchecked if e.get("hidden") else Qt.Checked)
                top.addChild(child)
                if e["name"] == keep:
                    select = child
            if s["key"] == keep:
                select = top
            top.setExpanded(s["key"] == keep or (select is not None and select.parent() is top))
        self._editing = False
        if select is not None:
            self.tree.setCurrentItem(select)
            self.tree.scrollToItem(select)
        else:
            self._set_editor(None)

    def _current(self):
        item = self.tree.currentItem()
        return item.data(0, Qt.UserRole) if item else None

    def _ticked(self, item, col):
        if self._editing or col != 0:
            return
        kind, key = item.data(0, Qt.UserRole)
        hidden = item.checkState(0) != Qt.Checked
        if kind == SECTION:
            self.view.section(key)["hidden"] = hidden
        else:
            e = self.view.entry(key)[1]
            e["hidden"] = hidden
        self.set_dirty(True)
        if self._current() == (kind, key):
            self._editing = True
            self.e_shown.setChecked(not hidden)
            self._editing = False

    def _pick_item(self, item, _prev):
        self._set_editor(item.data(0, Qt.UserRole) if item else None)

    def _set_editor(self, sel):
        self._editing = True
        is_field = bool(sel) and sel[0] == FIELD
        custom = is_field and self.view is not None and self.view.is_custom(sel[1])
        for w in (self.e_label, self.e_shown):
            w.setEnabled(bool(sel))
        for w in (self.help_label, self.e_help):
            w.setVisible(is_field)
        for w in (self.kind_label, self.e_kind):
            w.setVisible(custom)
        self.e_opts.setVisible(False)
        self.opts_label.setVisible(False)
        self.tag.setText("")
        if not sel:
            self.what.setText("Choose a section or field.")
            self.e_label.clear()
            self._editing = False
            return
        if sel[0] == SECTION:
            s = self.view.section(sel[1])
            self.what.setText("Your own section." if s["custom"] else "A section of the standard form.")
            self.e_label.setText(s["title"])
            self.e_shown.setChecked(not s["hidden"])
            self.e_shown.setEnabled(sel[1] not in fields.LOCKED_SECTIONS)
        else:
            s, e = self.view.entry(sel[1])
            fd = self.view.effective(e)
            std = fields.ALL_FIELDS.get(sel[1])
            self.e_label.setText(fd.label)
            self.e_help.setPlainText(e.get("help") or (std.help if std else fd.help))
            self.e_shown.setChecked(not e.get("hidden"))
            self.e_shown.setEnabled(sel[1] not in fields.LOCKED)
            if custom:
                self.what.setText("Your own field. Its answer is saved with each case.")
                d = self.view.layout.get("custom", {}).get(sel[1], {})
                self.e_kind.setCurrentIndex(max(self.e_kind.findData(d.get("kind", "text")), 0))
                self._show_opts(d.get("kind") == "select")
                self.e_opts.setPlainText("\n".join(d.get("options", [])))
            else:
                self.what.setText(f"A standard field{' (the standard name is ' + std.label + ')' if std and std.label != fd.label else ''}. "
                                  "It can be renamed, moved or hidden.")
            self.tag.setText(f"Word template tag: {{{sel[1]}}}")
        self._editing = False

    def _show_opts(self, show: bool):
        self.opts_label.setVisible(show)
        self.e_opts.setVisible(show)

    # ---------------------------------------------------------------- edits
    def _edit_label(self, text):
        sel = self._current()
        if self._editing or not sel or not text.strip():
            return
        item = self.tree.currentItem()
        if sel[0] == SECTION:
            self.view.section(sel[1])["title"] = text.strip()
            self.move_to.setItemText(self.move_to.findData(sel[1]), f"to {text.strip()}")
        else:
            e = self.view.entry(sel[1])[1]
            if self.view.is_custom(sel[1]):
                self.view.layout["custom"][sel[1]]["label"] = text.strip()
                self.view.update_custom(sel[1])
            else:
                std = fields.ALL_FIELDS[sel[1]].label
                e["label"] = "" if text.strip() == std else text.strip()
        self._editing = True
        item.setText(0, text.strip())
        self._editing = False
        self.set_dirty(True)

    def _edit_help(self):
        sel = self._current()
        if self._editing or not sel or sel[0] != FIELD:
            return
        text = self.e_help.toPlainText().strip()
        if self.view.is_custom(sel[1]):
            self.view.layout["custom"][sel[1]]["help"] = text
            self.view.update_custom(sel[1])
        else:
            e = self.view.entry(sel[1])[1]
            e["help"] = "" if text == fields.ALL_FIELDS[sel[1]].help else text
        self.set_dirty(True)

    def _edit_shown(self, on):
        sel = self._current()
        if self._editing or not sel:
            return
        self.tree.currentItem().setCheckState(0, Qt.Checked if on else Qt.Unchecked)

    def _edit_kind(self):
        sel = self._current()
        if self._editing or not sel or not self.view.is_custom(sel[1]):
            return
        kind = self.e_kind.currentData()
        self.view.update_custom(sel[1], kind=kind)
        self._show_opts(kind == "select")
        self._refresh_kind_column(sel[1])
        self.set_dirty(True)

    def _edit_opts(self):
        sel = self._current()
        if self._editing or not sel or not self.view.is_custom(sel[1]):
            return
        self.view.update_custom(sel[1], options=self.e_opts.toPlainText().splitlines())
        self._refresh_kind_column(sel[1])
        self.set_dirty(True)

    def _refresh_kind_column(self, name):
        fd = self.view.custom[name]
        kind = "Row of buttons" if fd.control == "segmented" else KIND_NAMES.get(fd.control, fd.control)
        self._editing = True
        self.tree.currentItem().setText(1, "yours · " + kind)
        self._editing = False

    def _move(self, step):
        sel = self._current()
        if not sel:
            return
        self.view.move(sel[1], step)
        self.set_dirty(True)
        self._fill_tree(keep=sel[1])

    def _move_to(self):
        sel = self._current()
        if not sel or sel[0] != FIELD:
            self.win.flash("Choose a field to move.", error=True)
            return
        self.view.move_to(sel[1], self.move_to.currentData())
        self.set_dirty(True)
        self._fill_tree(keep=sel[1])

    def add_field(self):
        sel = self._current()
        section = sel[1] if sel and sel[0] == SECTION else (self.view.entry(sel[1])[0]["key"] if sel else
                                                             self.view.sections[-1]["key"])
        name, ok = QInputDialog.getText(self, "Add a field", f"Name of the new field (added to "
                                        f"{self.view.section(section)['title']}):")
        if not ok or not name.strip():
            return
        kinds = list(fields.CUSTOM_KINDS.values())
        kind_label, ok = QInputDialog.getItem(self, "Add a field", "Kind of answer:", kinds, 0, False)
        if not ok:
            return
        kind = next(k for k, v in fields.CUSTOM_KINDS.items() if v == kind_label)
        options = []
        if kind == "select":
            text, ok = QInputDialog.getMultiLineText(self, "Add a field", "Choices, one per line:")
            options = text.splitlines() if ok else []
        new = self.view.add_field(section, name, kind, options)
        self.set_dirty(True)
        self._fill_tree(keep=new)
        if kind in ("number", "money"):
            self.win.flash("Field added. After saving, use Formulas… at the top to put it into a calculation.")

    def add_section(self):
        title, ok = QInputDialog.getText(self, "Add a section", "Name of the new section:")
        if not ok or not title.strip():
            return
        key = self.view.add_section(title)
        self.set_dirty(True)
        self._fill_tree(keep=key)

    def remove(self):
        sel = self._current()
        if not sel:
            return
        try:
            what = self.view.section(sel[1])["title"] if sel[0] == SECTION else self.view.label(sel[1])
            if sel[0] == FIELD and not self.view.is_custom(sel[1]):
                raise ValueError("Standard fields can be hidden (untick them), not removed: the values may be "
                                 "worked out from them.")
            with SessionLocal() as db:
                names = [sel[1]] if sel[0] == FIELD else [e["name"] for e in self.view.section(sel[1])["fields"]]
                used = next((f for n in names if (f := services.formula_using(db, n, self._selected_format(db)))), None)
            if used:
                raise ValueError(f"Your formula for {formulas.title(used)} uses it. Change that formula first.")
            if QMessageBox.question(self, "Remove", f"Remove {what} from this format? Answers already saved in "
                                    "cases stay.") != QMessageBox.Yes:
                return
            self.view.remove(sel[1])
        except ValueError as e:
            self.win.flash(str(e), error=True)
            return
        self.set_dirty(True)
        self._fill_tree()

    # ---------------------------------------------------------------- saving
    def set_dirty(self, dirty: bool):
        self.dirty = dirty
        self.unsaved.setVisible(dirty)

    def save(self, quiet: bool = False):
        if not self.view:
            return
        with SessionLocal() as db:
            services.save_format(db, self._selected_format(db), self.view)
        self.set_dirty(False)
        if not quiet:
            self.win.flash(f"{self.view.name} saved. Cases in this format show the new form when opened.")
        keep = self._current()
        self.load()
        if keep:
            self._fill_tree(keep=keep[1])

    def can_leave(self) -> bool:
        if not self.dirty:
            return True
        answer = QMessageBox.question(self, "Unsaved changes", "Save the changes to this format?",
                                      QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if answer == QMessageBox.Cancel:
            return False
        if answer == QMessageBox.Save:
            self.save(quiet=True)
        self.set_dirty(False)
        return True
