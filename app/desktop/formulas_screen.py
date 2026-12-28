"""The Formulas screen: the valuer adds values of his own and changes how the program works its figures out.

What a formula may hold and how it is worked out is in formulas.py. Before one is saved, it can be tried
on a real case, and the cases whose figures would change are listed."""

from __future__ import annotations

from datetime import date

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QComboBox, QDialog, QFormLayout, QHBoxLayout, QHeaderView, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QPlainTextEdit, QVBoxLayout)
from sqlalchemy import select

from .. import fields, formulas, services
from ..db import Case, SessionLocal, get_settings
from ..reports import MONEY_RESULTS
from . import theme
from .popups import DateBox
from .screens import Page, ddmmyyyy, fill, register
from .widgets import Ledger, Panel, Segmented, Switch, button, label

STEP_NAMES = formulas.STEPS
HOW_TO = ("Use + − * / and brackets. ROUND({value}, 0) rounds to the rupee, and ROUND({value}, -5) to the lakh. "
          "IF({x} > 10, this, that) chooses between two. MIN and MAX take the smaller or larger. "
          "IFBLANK({x}, 0) uses 0 when a box is empty. Write numbers without commas.")


def shown(v, kind: str = "money") -> str:
    if v is None or v == "":
        return "—"
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return fields.inr(v) if kind == "money" else fields._num(v)
    return str(v)


def for_cases(f: dict) -> str:
    kinds = formulas.METHODS.get(f.get("method", ""), "All cases")
    return kinds + (f", {f['format']}" if f.get("format") else "")


class FormulasScreen(Page):
    def __init__(self, win):
        super().__init__(win, "Formulas", "formats")
        self.set_crumb("Formats")
        self.actions.addWidget(button("Back to formats", "secondary", lambda: win.go("formats")))
        self.outer.addWidget(label(
            "Add a value of your own, such as a parking charge, or change how a figure is worked out. A formula "
            "applies to valuations dated on or after the date you give it, so reports you have already sent keep "
            "their figures.", "sub", wrap=True))

        mine = Panel("Your formulas")
        self.table = register(["Value", "Used for", "From", "Formula"])
        self.table.cellDoubleClicked.connect(lambda *_: self.edit())
        self.table.currentCellChanged.connect(lambda *_: self._picked())
        mine.add(self.table)
        self.none = label("None yet. Every figure is worked out the standard way, shown below.", "sub", wrap=True)
        mine.add(self.none)
        row = QHBoxLayout()
        row.addWidget(button("Add a value…", on_click=self.add_value))
        self.edit_btn = button("Edit…", "secondary", self.edit)
        self.remove_btn = button("Remove", "danger", self.remove)
        row.addWidget(self.edit_btn)
        row.addStretch(1)
        row.addWidget(self.remove_btn)
        mine.add(row)
        self.outer.addWidget(mine)

        std = Panel("The standard calculation")
        std.add(label("How each figure is worked out where you have no formula of your own.", "sub", wrap=True))
        self.method = Segmented(list(formulas.METHODS.values()))
        self.method.set_value(formulas.METHODS[formulas.LB])
        self.method.changed.connect(self._standard)
        std.add(self.method)
        self.std_table = register(["Figure", "Formula", "Now"])
        self.std_table.cellDoubleClicked.connect(lambda *_: self.change())
        std.add(self.std_table)
        row = QHBoxLayout()
        row.addWidget(button("Change this calculation…", "secondary", self.change))
        row.addStretch(1)
        std.add(row)
        self.outer.addWidget(std)
        self.outer.addStretch(1)
        self.items: list[dict] = []

    def _label(self, name: str) -> str:
        if name in formulas.WORKED_OUT:
            return formulas.WORKED_OUT[name][0]
        own = next((f for f in self.items if f["target"] == name), None)
        return formulas.title(own) if own else self.names.get(name, name)

    def load(self, **kw):
        with SessionLocal() as db:
            self.items = sorted(formulas.stored(get_settings(db)),
                                key=lambda f: (not formulas.is_own(f), formulas.title(f).lower(), f.get("from", "")))
            self.names = services.formula_names(db)
        fill(self.table, [[formulas.title(f), for_cases(f), ddmmyyyy(f["from"]) if f.get("from") else "always",
                           formulas.in_words(f["text"], self._label)] for f in self.items],
             [f["id"] for f in self.items])
        self._fit(self.table, 3)
        self.table.setVisible(bool(self.items))
        self.none.setVisible(not self.items)
        self._picked()
        self._standard()

    def _fit(self, table, wide: int):
        """The formula takes the room that is left, and its row is as tall as it needs."""
        table.horizontalHeader().setSectionResizeMode(wide, QHeaderView.Stretch)

        def heights():
            table.resizeRowsToContents()
            for r in range(table.rowCount()):
                table.setRowHeight(r, max(table.rowHeight(r) + 8, theme.px(40)))
            table.setFixedHeight(table.horizontalHeader().height() + sum(table.rowHeight(r) for r in range(table.rowCount())) + 6)
        heights()
        QTimer.singleShot(0, heights)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.items or self.std_table.rowCount():
            self._fit(self.table, 3)
            self._fit(self.std_table, 1)

    def _method_key(self) -> str:
        return next((k for k, v in formulas.METHODS.items() if v == self.method.value()), formulas.LB)

    def _standard(self):
        m = self._method_key()
        self.method.set_value(formulas.METHODS[m])
        steps = [s for s in formulas.ORDER if (s, m) in formulas.DEFAULTS]
        today = date.today().isoformat()
        mine = {f["target"] for f in self.items if f.get("method", "") in ("", m) and f.get("from", "") <= today}
        fill(self.std_table, [[STEP_NAMES[s], formulas.in_words(formulas.DEFAULTS[(s, m)], self._label),
                               "yours" if s in mine else "standard"] for s in steps], steps)
        self._fit(self.std_table, 1)

    def _picked(self):
        on = self._current() is not None
        self.edit_btn.setEnabled(on)
        self.remove_btn.setEnabled(on)

    def _current(self) -> dict | None:
        item = self.table.item(self.table.currentRow(), 0) if self.table.currentRow() >= 0 else None
        return next((f for f in self.items if item and f["id"] == item.data(Qt.UserRole)), None)

    # ---------------------------------------------------------------- changes
    def _open(self, f: dict):
        d = FormulaDialog(self, f)
        if d.exec() == QDialog.Accepted:
            self.win.flash(f"{d.saved} saved." + (" The earlier formula is kept for valuations before that date."
                                                  if d.kept_earlier else ""))
        self.load()

    def add_value(self):
        self._open({"target": "", "kind": "money", "from": date.today().isoformat()})

    def change(self):
        r = self.std_table.currentRow()
        if r < 0:
            self.win.flash("Choose a figure in the list first.", error=True)
            return
        step, m = self.std_table.item(r, 0).data(Qt.UserRole), self._method_key()
        self._open({"target": step, "method": m, "text": formulas.DEFAULTS[(step, m)], "from": date.today().isoformat()})

    def edit(self):
        if f := self._current():
            self._open(f)

    def remove(self):
        f = self._current()
        if f is None:
            return
        with SessionLocal() as db:
            try:
                items = services.without_formula(db, f["id"])
            except services.Problem as p:
                self.win.flash(f"It is still used. {p}", error=True)
                return
            effects = services.formula_effects(db, items)
            after = "" if formulas.is_own(f) else " That figure goes back to the standard calculation."
            if QMessageBox.question(self, "Remove the formula", f"Remove the formula for {formulas.title(f)}?{after}"
                                    + effects_text(effects)) != QMessageBox.Yes:
                return
            services.store_formulas(db, items)
        self.win.flash("Formula removed.")
        self.load()


def effects_text(effects: list[dict]) -> str:
    """What saving would change, for the question before it."""
    if not effects:
        return ""
    lines = []
    for e in effects[:6]:
        k, a, b = e["changes"][0]
        lines.append(f"Case {e['ref_no']}: {STEP_NAMES[k]} {shown(a)} → {shown(b)}")
    if len(effects) > 6:
        lines.append(f"and {len(effects) - 6} more")
    done = sum(e["status"] in ("sent", "invoiced", "paid") for e in effects)
    note = (f"\n\n{done} of these {'was' if done == 1 else 'were'} already sent. To leave them as they are, choose a "
            "later starting date.") if done else ""
    n = len(effects)
    return f"\n\nThe figures of {n} case{'s' if n != 1 else ''} will change:\n" + "\n".join(lines) + note


class ValuePicker(QDialog):
    """Choose a value to put in the formula, by the name it has on the form."""

    def __init__(self, parent, groups: list[tuple[str, list[tuple[str, str]]]]):
        super().__init__(parent)
        self.setWindowTitle("Insert a value")
        self.name = ""
        lay = QVBoxLayout(self)
        self.q = QLineEdit()
        self.q.setPlaceholderText("Search, for example: land area")
        self.q.textChanged.connect(self._filter)
        lay.addWidget(self.q)
        self.list = QListWidget()
        for group, values in groups:
            for name, text in values:
                item = QListWidgetItem(f"{text}\n{group}  ·  {{{name}}}")
                item.setData(Qt.UserRole, name)
                self.list.addItem(item)
        self.list.itemDoubleClicked.connect(lambda _i: self.choose())
        lay.addWidget(self.list, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(button("Cancel", "secondary", self.reject))
        ok = button("Insert", on_click=self.choose)
        ok.setDefault(True)
        row.addWidget(ok)
        lay.addLayout(row)
        self.resize(theme.px(460), theme.px(480))
        self._filter("")

    def _filter(self, text: str):
        words = text.lower().split()
        first = None
        for i in range(self.list.count()):
            item = self.list.item(i)
            hit = all(w in item.text().lower() for w in words)
            item.setHidden(not hit)
            first = first or (item if hit else None)
        self.list.setCurrentItem(first)

    def choose(self):
        item = self.list.currentItem()
        if item and not item.isHidden():
            self.name = item.data(Qt.UserRole)
            self.accept()


class FormulaDialog(QDialog):
    def __init__(self, parent, f: dict):
        super().__init__(parent)
        self.f, self.saved, self.kept_earlier = dict(f), "", False
        self.own = f["target"] not in formulas.STEPS
        self.setWindowTitle("Your own value" if self.own else f"How to work out the {STEP_NAMES[f['target']].lower()}")
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        form = QFormLayout()
        form.setVerticalSpacing(8)
        self.name = QLineEdit(f.get("label", ""))
        self.name.setPlaceholderText("For example: Parking value")
        self.kind = Segmented(list(formulas.KINDS.values()))
        self.kind.set_value(formulas.KINDS.get(f.get("kind", "money")))
        if self.own:
            form.addRow(label("Name", "flabel"), self.name)
            form.addRow(label("It is", "flabel"), self.kind)
        self.method = QComboBox()
        self.method.addItem("All cases", "")
        for k, v in formulas.METHODS.items():
            if self.own or (f["target"], k) in formulas.DEFAULTS:
                self.method.addItem(v, k)
        self.method.setCurrentIndex(max(self.method.findData(f.get("method", "")), 0))
        self.format = QComboBox()
        self.format.addItem("Every report format", "")
        with SessionLocal() as db:
            for x in services.formats(db):
                self.format.addItem(x.name, x.name)
            self.cases = [(c.id, f"{c.ref_no}  {c.client_names}") for c in
                          db.scalars(select(Case).order_by(Case.ref_no.desc())).all() if c.property and c.property.data]
            self.names = services.formula_names(db)
            self.others = [g for g in formulas.stored(get_settings(db)) if g.get("id") != f.get("id")]
        self.format.setCurrentIndex(max(self.format.findData(f.get("format", "")), 0))
        scope = QHBoxLayout()
        scope.addWidget(self.method, 1)
        scope.addWidget(self.format, 1)
        form.addRow(label("Used for", "flabel"), scope)
        self.start = DateBox()
        self.start.set_value(f.get("from", ""))
        form.addRow(label("Valuations dated from", "flabel"), self.start)
        lay.addLayout(form)

        self.text = QPlainTextEdit(f.get("text", ""))
        self.text.setPlaceholderText("{x_parking_spaces} * 250000")
        self.text.setFixedHeight(theme.px(92))
        lay.addWidget(self.text)
        row = QHBoxLayout()
        row.addWidget(button("Insert a value…", "secondary", self.insert))
        row.addStretch(1)
        row.addWidget(label("Count empty boxes as 0"))
        self.blanks0 = Switch()
        self.blanks0.setChecked(bool(f.get("blanks0")))
        row.addWidget(self.blanks0)
        lay.addLayout(row)
        self.reads = label("", wrap=True)
        lay.addWidget(self.reads)
        self.problem = label("", "flash", wrap=True)
        self.problem.setProperty("error", True)
        lay.addWidget(self.problem)
        lay.addWidget(label(HOW_TO, "sub", wrap=True))

        tried = Panel("Try it on a case")
        self.case = QComboBox()
        for cid, text in self.cases:
            self.case.addItem(text, cid)
        tried.add(self.case)
        self.result = Ledger()
        tried.add(self.result)
        tried.setVisible(bool(self.cases))
        lay.addWidget(tried)
        lay.addStretch(1)
        end = QHBoxLayout()
        end.addStretch(1)
        end.addWidget(button("Cancel", "secondary", self.reject))
        self.ok = button("Save", on_click=self.save)
        end.addWidget(self.ok)
        lay.addLayout(end)
        self.resize(theme.px(680), theme.px(640))

        self.timer = QTimer(self, singleShot=True, interval=250, timeout=self.check)
        for signal in (self.text.textChanged, self.name.textChanged, self.blanks0.toggled, self.kind.changed,
                       self.method.currentIndexChanged, self.format.currentIndexChanged, self.start.dateChanged,
                       self.case.currentIndexChanged):
            signal.connect(lambda *_: self.timer.start())
        self.check()

    def _label(self, name: str) -> str:
        if name in formulas.WORKED_OUT:
            return formulas.WORKED_OUT[name][0]
        own = next((g for g in self.others if g["target"] == name), None)
        return formulas.title(own) if own else self.names.get(name, name)

    def draft(self) -> dict:
        kind = next((k for k, v in formulas.KINDS.items() if v == self.kind.value()), "money")
        return {**self.f, "label": self.name.text(), "kind": kind, "method": self.method.currentData(),
                "format": self.format.currentData(), "from": self.start.value(),
                "text": self.text.toPlainText(), "blanks0": self.blanks0.isChecked()}

    def insert(self):
        at = formulas.ORDER.index(self.f["target"]) if not self.own else len(formulas.ORDER)
        own = {g["target"]: formulas.title(g) for g in self.others if formulas.is_own(g) and g["target"] != self.f["target"]}
        with SessionLocal() as db:
            fmt = self.format.currentData()
            view = services.view_for(db, fmt) if fmt else None
        added = {n: t for n, t in self.names.items() if n not in fields.ALL_FIELDS and (view is None or n in view.known)}
        numbers = {n: t for n, t in self.names.items() if n in fields.ALL_FIELDS
                   and fields.ALL_FIELDS[n].kind in ("number", "money") and n not in formulas.WORKED_OUT}
        rest = {n: t for n, t in self.names.items() if n in fields.ALL_FIELDS and n not in numbers
                and n not in formulas.WORKED_OUT}
        d = ValuePicker(self, [("your field", sorted(added.items(), key=lambda x: x[1])),
                               ("your value", sorted(own.items(), key=lambda x: x[1])),
                               ("worked out", [(n, t) for n, (t, when) in formulas.WORKED_OUT.items() if when <= at]),
                               ("on the form", list(numbers.items())), ("on the form", list(rest.items()))])
        if d.exec() == QDialog.Accepted:
            self.text.insertPlainText(f"{{{d.name}}}")
        self.text.setFocus()

    def check(self) -> list[dict] | None:
        """Read the formula back, say what is wrong with it, and try it on the case chosen."""
        self.timer.stop()
        f, items, problem = self.draft(), None, ""
        with SessionLocal() as db:
            try:
                items = services.formula_items(db, {**f, "label": f["label"].strip() or ("New value" if self.own else "")},
                                               self.f.get("id"))
            except services.Problem as p:
                problem = str(p).removeprefix(f"{formulas.title(f)}: ").removeprefix("New value: ")
            settings = get_settings(db)
            case = db.get(Case, self.case.currentData()) if self.cases else None
            data, when = (dict(case.property.data), case.report_date) if case else ({}, None)
        written = bool(f["text"].strip())
        self.problem.setText(problem)
        self.problem.setVisible(bool(problem) and written)
        self.ok.setEnabled(items is not None and (not self.own or bool(f["label"].strip())))
        self.reads.setText(f"It reads: {formulas.in_words(f['text'], self._label)}" if written else "")
        self.result.setVisible(items is not None and bool(data))
        if items is not None and data:
            self._try(items, f, settings, data, when)
        return items

    def _try(self, items, f, settings, data, when):
        import json
        mine = next(g for g in items if g not in self.others and g["text"] == f["text"].strip())
        # tried as if it already applied, whatever its starting date and the case's kind
        trial = [g for g in items if g is not mine and not (g["target"] == mine["target"])]
        trial.append({**mine, "from": "", "method": "", "format": ""})
        a = fields.compute(data, settings, when)
        b = fields.compute(data, {**settings, "formulas": json.dumps(trial)}, when)
        rows = []
        for n in formulas.names_in(mine["text"])[:8]:
            v = b.get(n) if b.get(n) not in (None, "") else data.get(n)
            f_ = fields.ALL_FIELDS.get(n)
            own = next((g for g in items if g["target"] == n), None)
            money = n in MONEY_RESULTS or (own or {}).get("kind") == "money" or (f_ is not None and f_.kind == "money")
            rows.append((self._label(n), shown(v, "money" if money else "number") if v not in (None, "") else "empty"))
        wrong = next((p for p in b["own_problems"] if p[0] == mine["target"]), None)
        why = (f"{self._label(wrong[2])} is empty in this case" if wrong and wrong[2] else wrong[3] if wrong else "")
        if self.own:
            v = b.get(mine["target"])
            rows.append(("Result", shown(v, mine["kind"]), why or ("a box it needs is empty in this case" if v is None else "")))
        else:
            rows.append(("At present", shown(a.get(mine["target"]))))
            rows.append(("With this formula", shown(b.get(mine["target"])), why))
            if mine["target"] != "market_value" and a.get("market_value") != b.get("market_value"):
                rows.append(("Market value then", shown(b.get("market_value"))))
        self.result.set_rows(rows)

    def save(self):
        items = self.check()
        if items is None or not self.ok.isEnabled():
            return
        f, old = self.draft(), next((g for g in self._stored() if g["id"] == self.f.get("id")), None)
        new_id = self.f.get("id")
        if old and old.get("from", "") < f["from"] and (old["text"] != f["text"].strip()):
            # a later starting date: the formula used until then is kept for the earlier valuations
            with SessionLocal() as db:
                try:
                    items = services.formula_items(db, f, None)
                except services.Problem as p:
                    self.problem.setText(str(p))
                    self.problem.show()
                    return
            new_id = None
        with SessionLocal() as db:
            effects = services.formula_effects(db, items)
            if effects and QMessageBox.question(self, "Save the formula", "Save this formula?" + effects_text(effects)) \
                    != QMessageBox.Yes:
                return
            services.store_formulas(db, items)
        self.saved = formulas.title(f) if not self.own else f["label"].strip()
        self.kept_earlier = old is not None and new_id is None
        self.accept()

    def _stored(self) -> list[dict]:
        with SessionLocal() as db:
            return formulas.stored(get_settings(db))
