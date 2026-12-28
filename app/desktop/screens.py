"""Dashboard, cases, one case, banks, activity and settings."""

from __future__ import annotations

import hashlib
from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFileDialog, QFormLayout, QFrame, QGridLayout,
                               QHBoxLayout, QHeaderView, QInputDialog, QLineEdit, QMessageBox, QPlainTextEdit,
                               QScrollArea, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)
from sqlalchemy import func, select

from .. import backup, fields, services
from ..config import BACKUP_DIR
from ..db import DOCUMENT_KINDS, PHOTO_KINDS, PURPOSES, STATUSES, Bank, Case, SessionLocal, get_settings, next_ref_no
from . import theme
from .drawings import Band, CasePlan, Drawn, PlotSketch, StageLine
from .widgets import DateBox, Fold, Ledger, Panel, Segmented, button, expanding, hrule, label, status_text


def ddmmyyyy(d) -> str:
    if not d:
        return ""
    if isinstance(d, str):
        try:
            d = date.fromisoformat(d[:10])
        except ValueError:
            return d
    return d.strftime("%d-%m-%Y")


def greeting(hour: int) -> str:
    return "Good morning" if 4 <= hour < 12 else "Good afternoon" if 12 <= hour < 17 else "Good evening"


class Page(QScrollArea):
    """A screen: a scrolling sheet under a dark heading, with the plan and the screen's own mark in it."""

    def __init__(self, win, title: str = "", mark: str = ""):
        super().__init__()
        self.win = win
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        body = QWidget()
        body.setObjectName("scrollBody")
        self.setWidget(body)
        whole = QVBoxLayout(body)
        whole.setContentsMargins(0, 0, 0, 0)
        whole.setSpacing(0)
        self.band = Band(mark)
        whole.addWidget(self.band)
        self.outer = QVBoxLayout()
        self.outer.setContentsMargins(40, 24, 40, 48)
        self.outer.setSpacing(16)
        whole.addLayout(self.outer, 1)
        head = self.head = QHBoxLayout()
        titles = self.titles = QVBoxLayout()
        titles.setSpacing(2)
        self.crumb = label("", "crumb")
        self.crumb.setVisible(False)
        titles.addWidget(self.crumb)
        self.h1 = label(title, "h1")
        titles.addWidget(self.h1)
        head.addLayout(titles)
        head.addStretch(1)
        self.actions = QHBoxLayout()
        head.addLayout(self.actions)
        self.band.lay.addLayout(head)

    def play(self):
        """The screen was opened: its drawings draw themselves."""
        for w in self.widget().findChildren(Drawn):
            w.play()

    def set_crumb(self, text: str):
        self.crumb.setText(text)
        self.crumb.setVisible(bool(text))

    def load(self, **kw):
        pass


def register(cols: list[str], right: tuple[int, ...] = ()) -> QTableWidget:
    t = QTableWidget(0, len(cols))
    t.setHorizontalHeaderLabels(cols)
    t.verticalHeader().setVisible(False)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setSelectionMode(QAbstractItemView.SingleSelection)
    t.setShowGrid(False)
    t.setWordWrap(True)
    theme.sized(t, lambda t: t.verticalHeader().setDefaultSectionSize(theme.px(40)))
    t.setFocusPolicy(Qt.StrongFocus)
    t.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)     # each screen says which stretch
    for c in right:
        t.horizontalHeaderItem(c).setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
    t.right_cols = right
    return t


def fill(t: QTableWidget, rows: list[list[str]], keys: list | None = None, min_rows: int = 0):
    t.setRowCount(len(rows))
    for r, row in enumerate(rows):
        for c, v in enumerate(row):
            item = QTableWidgetItem(str(v))
            if c in t.right_cols:
                item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            if keys is not None:
                item.setData(Qt.UserRole, keys[r])
            t.setItem(r, c, item)
    h = t.horizontalHeader().height() + sum(t.rowHeight(r) for r in range(t.rowCount())) + 6
    t.setFixedHeight(max(h, t.horizontalHeader().height() + theme.px(40) * max(min_rows, 1) + 6))


# ---------------------------------------------------------------- dashboard

class DashboardScreen(Page):
    def __init__(self, win):
        super().__init__(win, "Dashboard")
        self.h1.setObjectName("welcome")
        self.h1.setWordWrap(True)
        self.need = label("", "nexttext", wrap=True)
        self.titles.addWidget(self.need)
        self.titles.addSpacing(10)
        self.carry_id = None
        self.carry = button("", on_click=lambda: win.go("case", case_id=self.carry_id))
        self.new_btn = button("New case", "secondary", lambda: win.go("new_case"))
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(self.carry)
        row.addWidget(self.new_btn)
        row.addStretch(1)
        self.titles.addLayout(row)
        self.titles.addSpacing(10)
        self.key = label("■  to do      ▨  fee to come      □  finished", "sub")
        self.titles.addWidget(self.key)
        self.titles.addSpacing(12)
        self.titles.addStretch(1)
        self.plan = CasePlan()
        self.plan.opened.connect(lambda i: win.go("case", case_id=i))
        theme.sized(self.plan, lambda w: w.setFixedHeight(theme.px(226)))
        self.head.setStretch(0, 2)
        self.head.setStretch(1, 0)
        self.head.insertWidget(1, self.plan, 3)
        self.band.lay.setContentsMargins(40, 14, 40, 0)
        self.band.lay.setSpacing(0)
        self.start = Panel("Getting started")
        self.start_box = QVBoxLayout()
        self.start_box.setSpacing(6)
        self.start.add(self.start_box)
        hide = QHBoxLayout()
        hide.addStretch(1)
        hide.addWidget(button("Hide this list", "link", self.hide_start))
        self.start.add(hide)
        self.backup_note = label("", "flash", wrap=True)
        self.outer.addWidget(self.backup_note)
        self.counts = QFrame()
        self.counts.setObjectName("counts")
        self.count_grid = QHBoxLayout(self.counts)
        self.count_grid.setContentsMargins(0, 0, 0, 0)
        self.count_grid.setSpacing(0)
        self.count_labels = {}
        for key, text in STATUSES:
            if key == "cancelled":
                continue
            cell = QFrame()
            cell.setObjectName("count")
            cell.setCursor(Qt.PointingHandCursor)
            v = QVBoxLayout(cell)
            v.setContentsMargins(16, 12, 16, 12)
            n = label("0", "count")
            v.addWidget(n)
            v.addWidget(label(status_text(key, text)))
            cell.mousePressEvent = lambda _e, k=key: self.win.go("cases", status=k)
            self.count_labels[key] = n
            self.count_grid.addWidget(cell, 1)
        cell.setProperty("last", True)
        self.band.lay.addWidget(self.counts)
        two = QHBoxLayout()
        two.setSpacing(20)
        self.progress = Panel("In progress")
        self.progress_table = register(["Ref", "Client and bank", "Allotted", "Next"])
        self.progress_table.cellClicked.connect(lambda r, _c: self._open(self.progress_table, r))
        self.progress_table.setCursor(Qt.PointingHandCursor)
        self.progress.add(self.progress_table)
        self.unpaid = Panel("Awaiting payment")
        self.unpaid_table = register(["Ref", "Bank", "Sent", "Fee"], right=(3,))
        self.unpaid_table.cellClicked.connect(lambda r, _c: self._open(self.unpaid_table, r))
        self.unpaid_table.setCursor(Qt.PointingHandCursor)
        self.unpaid.add(self.unpaid_table)
        two.addWidget(self.progress, 1, Qt.AlignTop)
        two.addWidget(self.unpaid, 1, Qt.AlignTop)
        self.outer.addLayout(two)
        self.outer.addWidget(self.start)            # under the day's work; first when there is none yet
        self.footnote = label("", "sub")
        self.outer.addWidget(self.footnote)
        self.outer.addStretch(1)

    def hide_start(self):
        with SessionLocal() as db:
            services.hide_getting_started(db)
        self.start.hide()

    def _load_start(self, db):
        """The list of first things to do, until they are done or he hides it."""
        _clear(self.start_box)
        steps = [] if get_settings(db).get("getting_started") == "hidden" else services.getting_started(db)
        self.start.setVisible(any(not done for _, _, done, _ in steps))
        self.start.sub.setText(f"{sum(d for _, _, d, _ in steps)} of {len(steps)} done")
        for what, why, done, screen in steps:
            row = QHBoxLayout()
            row.addWidget(label("✓" if done else "○", "h3"))
            row.addWidget(label(what, "h3"))
            row.addWidget(label("" if done else why, "sub"), 1)
            if not done:
                row.addWidget(button("Open", "secondary", lambda _=False, s=screen: self.win.go(s)))
            self.start_box.addLayout(row)

    def _open(self, table, r):
        self.win.go("case", case_id=table.item(r, 0).data(Qt.UserRole))

    def _load_plan(self, db, open_cases, unpaid, steps: dict, waiting: int):
        """The heading: a greeting, what is waiting, and the plan with a plot for each case."""
        now = datetime.now()
        self.set_crumb(f"{now:%A}, {now.day} {now:%B %Y}")
        self.h1.setText(greeting(now.hour))
        known = {c.id for c in [*open_cases, *unpaid]}
        done = db.scalars(select(Case).where(Case.status != "cancelled", Case.id.not_in(known))
                          .order_by(Case.ref_no.desc()).limit(60)).all()

        def plot(c, kind):
            p = c.property
            what = ", ".join(x for x in (p.property_type, p.building, p.locality) if x) if p else ""
            last = "Next: " + steps[c.id] if c.id in steps else \
                f"{c.status_label}, fee {fields.inr(c.fee) or 'not entered'}" if kind == "unpaid" else c.status_label
            return {"id": c.id, "ref": c.ref_no, "kind": kind,
                    "lines": [x for x in (f"{c.ref_no}  {c.client_names}", what, last) if x]}
        self.plan.set_cases([plot(c, "open") for c in open_cases] + [plot(c, "unpaid") for c in unpaid]
                            + [plot(c, "open" if c.status in ("allotted", "site_visit", "draft") else "done") for c in done])
        self.key.setVisible(bool(self.plan.cases) and not self.plan.isHidden())
        if waiting:
            self.need.setText(f"{waiting} case{'s' if waiting > 1 else ''} to work on.")
        elif known or done:
            self.need.setText("Nothing is waiting for you.")
        else:
            self.need.setText("Your plan is empty. Each case you add becomes a plot on it.")
        first = open_cases[0] if open_cases else None
        self.carry_id = first.id if first else None
        self.carry.setText(f"Carry on with {first.ref_no}" if first else "")
        self.carry.setVisible(first is not None)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        wide = self.viewport().width() >= theme.px(740)
        self.plan.setVisible(wide)
        self.key.setVisible(wide and bool(self.plan.cases))

    def load(self, **kw):
        with SessionLocal() as db:
            counts = dict(db.execute(select(Case.status, func.count()).group_by(Case.status)).all())
            open_cases = db.scalars(select(Case).where(Case.status.in_(["allotted", "site_visit", "draft"]))
                                    .order_by(Case.allotment_date.desc(), Case.ref_no.desc()).limit(12)).all()
            unpaid = db.scalars(select(Case).where(Case.status.in_(["sent", "invoiced"])).order_by(Case.report_date)).all()
            steps = {c.id: services.case_next(db, c)[1] for c in open_cases}
            self._load_plan(db, open_cases, unpaid, steps, sum(counts.get(k, 0) for k in ("allotted", "site_visit", "draft")))
            for k, n in self.count_labels.items():
                n.setText(str(counts.get(k, 0)))
            fill(self.progress_table, [[c.ref_no, f"{c.client_names}\n{c.branch.label if c.branch else ''}",
                                        ddmmyyyy(c.allotment_date), steps[c.id]]
                                       for c in open_cases], [c.id for c in open_cases])
            fill(self.unpaid_table, [[c.ref_no, c.branch.label if c.branch else c.client_names,
                                      ddmmyyyy(c.report_date), fields.inr(c.fee)] for c in unpaid], [c.id for c in unpaid])
            self.unpaid.sub.setText(fields.inr(sum(c.fee or 0 for c in unpaid)))
            last = get_settings(db).get("last_backup_at")
            self._load_start(db)
            any_cases = bool(counts)
        for w in (self.counts, self.progress, self.unpaid, self.footnote):
            w.setVisible(any_cases)
        for t in (self.progress_table, self.unpaid_table):
            t.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.progress_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.backup_note.setVisible(not last)
        self.backup_note.setText("No backup yet. One starts automatically; see Settings, Backups.")
        running = " · backing up now…" if services.backup_status["running"] else ""
        self.footnote.setText(f"Last backup {last.replace('T', ' ') if last else 'never'}{running}   ·   "
                              "Click a case to open it.")


# ---------------------------------------------------------------- cases

class CasesScreen(Page):
    def __init__(self, win):
        super().__init__(win, "Cases", "cases")
        self.actions.addWidget(button("New case", on_click=lambda: win.go("new_case")))
        bar = QHBoxLayout()
        self.q = QLineEdit()
        self.q.setPlaceholderText("Ref no, client, phone, building, locality, TP or FP no.")
        self.q.returnPressed.connect(self.refresh)
        bar.addWidget(self.q, 1)
        self.status = QComboBox()
        self.status.addItem("All statuses", "")
        for k, v in STATUSES:
            self.status.addItem(v, k)
        self.status.currentIndexChanged.connect(self.refresh)
        bar.addWidget(self.status)
        self.bank = QComboBox()
        self.bank.currentIndexChanged.connect(self.refresh)
        bar.addWidget(self.bank)
        bar.addWidget(button("Search", "secondary", self.refresh))
        self.found = label("", "sub")
        bar.addWidget(self.found)
        self.outer.addLayout(bar)
        self.table = register(["Ref", "Client", "Property", "Bank", "Allotted", "Value", "Status"], right=(5,))
        self.table.cellClicked.connect(lambda r, _c: win.go("case", case_id=self.table.item(r, 0).data(Qt.UserRole)))
        self.table.setCursor(Qt.PointingHandCursor)
        self.table.itemActivated.connect(lambda item: win.go("case", case_id=self.table.item(item.row(), 0).data(Qt.UserRole)))
        self.outer.addWidget(self.table)
        self.outer.addStretch(1)

    def load(self, q: str | None = None, status: str | None = None, **kw):
        if q is not None:
            self.q.setText(q)
        self.bank.blockSignals(True)
        current = self.bank.currentData()
        self.bank.clear()
        self.bank.addItem("All banks", 0)
        with SessionLocal() as db:
            for b in services.banks(db):
                self.bank.addItem(b.short or b.name, b.id)
        i = self.bank.findData(current)
        self.bank.setCurrentIndex(max(i, 0))
        self.bank.blockSignals(False)
        if status is not None:
            self.status.blockSignals(True)
            self.status.setCurrentIndex(max(self.status.findData(status), 0))
            self.status.blockSignals(False)
        self.refresh()
        self.q.setFocus()

    def refresh(self):
        with SessionLocal() as db:
            cases = services.search(db, self.q.text(), self.status.currentData() or "", self.bank.currentData() or 0)
            rows = []
            for c in cases:
                p = c.property
                prop = ""
                if p:
                    prop = ", ".join(x for x in (p.property_type, p.building) if x)
                    where = " · ".join(x for x in (p.locality, p.tp_scheme) if x) + (f", {p.fp_no}" if p.fp_no else "")
                    prop += f"\n{where}" if where else ""
                rows.append([c.ref_no, c.client_names, prop, c.branch.label if c.branch else "", ddmmyyyy(c.allotment_date),
                             fields.inr(p.market_value) if p else "", status_text(c.status, c.status_label)])
            fill(self.table, rows, [c.id for c in cases], min_rows=1)
        hh = self.table.horizontalHeader()
        for i in range(7):
            hh.setSectionResizeMode(i, QHeaderView.Stretch if i in (1, 2) else QHeaderView.ResizeToContents)
        self.found.setText(f"{len(cases)} found")


# ---------------------------------------------------------------- clients (new case and case)

class ClientRows(QWidget):
    def __init__(self):
        super().__init__()
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(6)
        self.lay.addWidget(label("Clients", "h3"))
        self.rows_box = QVBoxLayout()
        self.rows_box.setSpacing(6)
        self.lay.addLayout(self.rows_box)
        self.lay.addWidget(button("+ Another client (copies the surname)", "link", self.another), 0, Qt.AlignLeft)
        self.rows: list[tuple[QLineEdit, QLineEdit, QComboBox]] = []

    def add(self, name="", phone="", role="Owner"):
        n, p, r = QLineEdit(name), QLineEdit(phone), QComboBox()
        n.setPlaceholderText("Full name")
        p.setPlaceholderText("Phone")
        r.addItems(services.CLIENT_ROLES)
        r.setCurrentText(role)
        row = QHBoxLayout()
        row.addWidget(n, 3)
        row.addWidget(p, 2)
        row.addWidget(r, 2)
        self.rows_box.addLayout(row)
        self.rows.append((n, p, r))
        return n

    def another(self):
        names = [n.text().strip() for n, _, _ in self.rows if n.text().strip()]
        surname = names[-1].split()[-1] if names else ""
        n = self.add(" " + surname if surname else "")
        n.setFocus()
        n.setCursorPosition(0)

    def set(self, clients):
        while self.rows_box.count():
            item = self.rows_box.takeAt(0)
            while item.layout() and item.layout().count():
                w = item.layout().takeAt(0).widget()
                if w:
                    w.hide()
                    w.deleteLater()
        self.rows = []
        for c in clients:
            self.add(c.name, c.phone, c.role)
        for _ in range(1):
            self.add()

    def values(self):
        return [(n.text(), p.text(), r.currentText()) for n, p, r in self.rows]


def branch_box(db, selected: int | None = None, blank: str = "Choose…") -> QComboBox:
    box = QComboBox()
    box.addItem(blank, None)
    for b in services.branches(db):
        box.addItem(b.label, b.id)
    if selected:
        box.setCurrentIndex(max(box.findData(selected), 0))
    return box


class NewCaseScreen(Page):
    def __init__(self, win):
        super().__init__(win, "New case", "new_case")
        self.panel = Panel()
        theme.sized(self.panel, lambda w: w.setMaximumWidth(theme.px(820)))
        two = QHBoxLayout()
        two.setSpacing(20)
        two.addWidget(self.panel, 3, Qt.AlignTop)
        self.sketch = PlotSketch(ground=True)       # the plot this case will be, named as he types
        theme.sized(self.sketch, lambda w: w.setFixedHeight(theme.px(300)))
        two.addWidget(self.sketch, 2, Qt.AlignTop)
        self.outer.addLayout(two)
        self.outer.addStretch(1)

    def load(self, **kw):
        body = self.panel.body
        while body.count():
            item = body.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
            elif item.layout():
                _clear(item.layout())
        with SessionLocal() as db:
            self.ref = next_ref_no(db)
            self.set_crumb(f"Reference no. {self.ref}")
            grid = QGridLayout()
            grid.setHorizontalSpacing(16)
            grid.setVerticalSpacing(6)
            self.branch = branch_box(db)
            self.allotted_by = QLineEdit()
            self.purpose = QComboBox()
            self.purpose.addItems(PURPOSES)
            self.allotted = DateBox()
            self.allotted.set_value(date.today())
            self.new_bank, self.new_branch = QLineEdit(), QLineEdit()
            self.new_bank.setPlaceholderText("Short name, e.g. SBI")
            self.new_branch.setPlaceholderText("e.g. Drive in road")
            from PySide6.QtWidgets import QCompleter
            self.new_bank.setCompleter(QCompleter([b.short or b.name for b in services.banks(db)], self.new_bank))
        for i, (text, w) in enumerate([("Bank and branch", self.branch), ("Allotted by (officer)", self.allotted_by),
                                       ("Purpose", self.purpose), ("Allotment date", self.allotted)]):
            grid.addWidget(label(text, "flabel"), (i // 2) * 2, i % 2)
            grid.addWidget(w, (i // 2) * 2 + 1, i % 2)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        body.addLayout(grid)
        quick_box = QWidget()
        ql = QVBoxLayout(quick_box)
        ql.setContentsMargins(0, 0, 0, 0)
        ql.addWidget(label("Saved under Banks, and used instead of the list above.", "sub", wrap=True))
        quick = QHBoxLayout()
        quick.addWidget(self.new_bank)
        quick.addWidget(self.new_branch)
        ql.addLayout(quick)
        quick_box.hide()
        body.addWidget(button("+ Bank or branch not in the list", "link",
                              lambda: (quick_box.show(), self.new_bank.setFocus())), 0, Qt.AlignLeft)
        body.addWidget(quick_box)
        body.addSpacing(6)
        body.addWidget(hrule())
        self.clients = ClientRows()
        self.clients.set([])
        body.addWidget(self.clients)
        body.addSpacing(6)
        row = QHBoxLayout()
        row.addWidget(label("Next, the property details.", "sub"))
        row.addStretch(1)
        row.addWidget(button("Create case  →", on_click=self.create))
        body.addLayout(row)
        self.branch.currentIndexChanged.connect(self._draw)
        self.new_bank.textChanged.connect(self._draw)
        self.clients.rows[0][0].textChanged.connect(self._draw)
        self._draw()
        self.branch.setFocus()

    def _draw(self, *_):
        bank = self.new_bank.text().strip() or (self.branch.currentText() if self.branch.currentData() else "")
        self.sketch.set_new(self.ref, self.clients.rows[0][0].text().strip(), bank)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.sketch.setVisible(self.viewport().width() >= theme.px(960))

    def create(self):
        with SessionLocal() as db:
            try:
                case = services.create_case(db, branch_id=self.branch.currentData(), new_bank=self.new_bank.text(),
                                            new_branch=self.new_branch.text(), purpose=self.purpose.currentText(),
                                            allotted_by=self.allotted_by.text(), allotment_date=self.allotted.as_date(),
                                            clients=self.clients.values())
            except services.Problem as p:
                self.win.flash(str(p), error=True)
                return
            case_id, ref = case.id, case.ref_no
        self.win.flash(f"Case {ref} created. Fill in the property details next.")
        self.win.go("property", case_id=case_id)


def _clear(layout):
    while layout.count():
        item = layout.takeAt(0)
        if item.widget():
            item.widget().deleteLater()
        elif item.layout():
            _clear(item.layout())


# ---------------------------------------------------------------- one case

class CaseScreen(Page):
    """One case, as a page of parts that fold away: case details, property, photos, checks, report,
    documents, history. A line at the top says what comes next, with a button that does it, and that
    part is opened."""
    PARTS = ["case", "property", "photos", "checks", "report", "docs", "history"]

    def __init__(self, win):
        super().__init__(win, "")
        self.case_id = None
        self.opened_for = None

        # what comes next
        self.next = QFrame()
        self.next.setObjectName("nextstep")
        nl = QHBoxLayout(self.next)
        nl.setContentsMargins(16, 4, 0, 4)
        nl.setSpacing(16)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        texts.addWidget(label("NEXT", "nextlabel"))
        self.next_text = label("", "nexttext", wrap=True)
        texts.addWidget(self.next_text)
        nl.addLayout(texts, 1)
        self.next_btn = button("", on_click=self._do_next)
        nl.addWidget(self.next_btn, 0, Qt.AlignVCenter)
        self.next_action = ""
        self.h1.setWordWrap(True)
        self.stages = StageLine()
        self.titles.addSpacing(10)
        self.titles.addWidget(self.stages)
        self.titles.addSpacing(8)
        self.titles.addWidget(self.next)
        self.titles.addStretch(1)
        self.sketch = PlotSketch()
        theme.sized(self.sketch, lambda w: w.setFixedSize(theme.wide(400), theme.px(236)))
        self.head.setStretch(0, 1)
        self.head.setStretch(1, 0)
        self.head.setSpacing(28)
        self.head.addWidget(self.sketch, 0, Qt.AlignTop)
        self.band.lay.setContentsMargins(40, 16, 28, 14)

        parts = QVBoxLayout()
        parts.setSpacing(0)
        self.folds: dict[str, Fold] = {}
        for key, title in [("case", "Case details"), ("property", "Property details"), ("photos", "Photos"),
                           ("checks", "Checks before sending"), ("report", "Report"), ("docs", "Documents"),
                           ("history", "History")]:
            f = Fold(title)
            self.folds[key] = f
            parts.addWidget(f)
        self.folds["case"].setProperty("first", True)
        self.outer.addLayout(parts)

        # case details
        self.form = QGridLayout()
        self.form.setHorizontalSpacing(14)
        self.form.setVerticalSpacing(6)
        self.status, self.purpose, self.allotted_by = QComboBox(), QComboBox(), QLineEdit()
        for k, v in STATUSES:
            self.status.addItem(status_text(k, v), k)
        self.purpose.addItems(PURPOSES)
        self.branch = QComboBox()
        self.allotted, self.visit, self.report = DateBox(), DateBox(), DateBox()
        self.fee = QLineEdit()
        self.fee.setAlignment(Qt.AlignRight)
        for i, (text, w) in enumerate([("Bank and branch", self.branch), ("Purpose", self.purpose),
                                       ("Allotted by", self.allotted_by), ("Status", self.status),
                                       ("Allotted", self.allotted), ("Site visit", self.visit),
                                       ("Report date", self.report), ("Fee (₹)", self.fee)]):
            self.form.addWidget(label(text, "flabel"), (i // 4) * 2, i % 4)
            self.form.addWidget(w, (i // 4) * 2 + 1, i % 4)
        for c in range(4):
            self.form.setColumnStretch(c, 1)
        fc = self.folds["case"]
        fc.add(self.form)
        self.clients = ClientRows()
        fc.add(self.clients)
        fc.add(label("Notes", "flabel"))
        self.notes = QPlainTextEdit()
        theme.sized(self.notes, lambda w: w.setFixedHeight(theme.px(64)))
        fc.add(self.notes)
        save_row = QHBoxLayout()
        save_row.addStretch(1)
        save_row.addWidget(button("Save case details", on_click=self.save))
        fc.add(save_row)

        # property
        fp = self.folds["property"]
        fp.add_action(button("Open the form  →", "link", lambda: win.go("property", case_id=self.case_id)))
        self.summary_text = label("", wrap=True)
        fp.add(self.summary_text)
        self.ledger = Ledger()
        theme.sized(self.ledger, lambda w: w.setMaximumWidth(theme.px(560)))
        fp.add(self.ledger)
        self.file_name = label("", "mono", wrap=True)
        self.file_name.setTextInteractionFlags(Qt.TextSelectableByMouse)
        fp.add(self.file_name)

        from .photos_panel import PhotosPanel
        self.photos = PhotosPanel(win, on_change=self.load)
        self.folds["photos"].add(self.photos)

        from .property_form import ChecksPanel
        self.checks = ChecksPanel()
        self.folds["checks"].add(self.checks)
        self.fix_btn = self.folds["checks"].add_action(button("Fix in the form  →", "link",
                                                              lambda: win.go("property", case_id=self.case_id)))

        from .report_panel import ReportPanel
        self.report_panel = ReportPanel(win, on_made=self.load)
        theme.sized(self.report_panel, lambda w: w.setMaximumWidth(theme.px(720)))
        self.folds["report"].add(self.report_panel)

        fd = self.folds["docs"]
        from .documents_panel import DocumentsPanel
        self.docs = DocumentsPanel(win)
        self.docs.changed.connect(self.load)
        fd.add(self.docs)

        self.history_table = register(["When", "What"])
        self.folds["history"].add(self.history_table)

        end = QHBoxLayout()
        end.addStretch(1)
        end.addWidget(button("Delete case…", "danger", self.delete))
        self.outer.addSpacing(8)
        self.outer.addLayout(end)
        self.outer.addStretch(1)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.sketch.setVisible(self.viewport().width() >= theme.px(800))

    def _do_next(self):
        a = self.next_action
        if a == "property":
            self.win.go("property", case_id=self.case_id)
        elif a.startswith("open:"):
            self.open_part(a[5:])
        elif a == "add:photos":
            self.open_part("photos")
            self.photos.pick("Photo")
        elif a == "make:report":
            self.open_part("report")
            if self.report_panel.make.isVisible() and self.report_panel.make.isEnabled():
                self.report_panel.start()
        elif a.startswith("status:"):
            with SessionLocal() as db:
                services.set_status(db, db.get(Case, self.case_id), a[7:])
            self.win.flash("Marked " + dict(STATUSES)[a[7:]].lower() + ".")
            self.load()

    def open_part(self, key: str):
        f = self.folds.get(key)
        if f is None:
            return
        f.set_open(True)
        QTimer.singleShot(0, lambda: self.ensureWidgetVisible(f, 0, 40))

    def load(self, case_id: int | None = None, doc_kind: str = "", **kw):
        if case_id is not None:
            self.case_id = case_id
        with SessionLocal() as db:
            case = db.get(Case, self.case_id)
            if case is None:
                self.win.go("cases")
                return
            self.h1.setText(f"{case.ref_no}  {case.client_names}")
            self.set_crumb(f"Cases  ·  {status_text(case.status, case.status_label)}")
            self.status.setCurrentIndex(max(self.status.findData(case.status), 0))
            self.branch.clear()
            self.branch.addItem("None", None)
            for b in services.branches(db):
                self.branch.addItem(b.label, b.id)
            self.branch.setCurrentIndex(max(self.branch.findData(case.branch_id), 0))
            self.purpose.setCurrentText(case.purpose)
            self.allotted_by.setText(case.allotted_by)
            self.allotted.set_value(case.allotment_date)
            self.visit.set_value(case.inspection_date)
            self.report.set_value(case.report_date)
            self.fee.setText(fields._num(case.fee) if case.fee else "")
            self.notes.setPlainText(case.notes)
            self.clients.set(case.clients)
            data = case.property.data if case.property else {}
            result = fields.compute(data, get_settings(db), case.report_date)
            self.stages.set_status(case.status)
            self.sketch.set_property(data, result)
            kinds = {d.kind for d in case.documents}
            view = services.view_for(db, data.get("report_format"))
            found = fields.checks(data, result, kinds, view) if data else []
            pictures = services.case_photos(db, case, self.win.key)
            found += services.photo_checks(pictures, case, result)
            errors = sum(1 for level, _ in found if level == "error")
            self.photos.load(db, case, pictures, result.get("coords"))
            self.checks.show_checks(found, result.get("notes", []))
            self.report_panel.load(db, case, data, errors)
            reports_made = [d for d in case.documents if d.kind == "Valuation report"]
            listed = [d for d in case.documents if not services.is_photo(d)]
            draft = self.report_panel.state

            # what comes next, and each part's mark and one-line summary
            step, text, btn, action = services.next_step(case, data, errors, sum(1 for d in pictures if d.kind == "Photo"),
                                                         len(reports_made),
                                                         draft is not None and self.report_panel.has_word and draft.to_finish)
            self.next_text.setText(text)
            self.next_btn.setText(btn)
            self.next_btn.setVisible(bool(btn))
            self.next_action = action
            bank = f"{case.branch.bank.short or case.branch.bank.name}, {case.branch.name}" if case.branch else ""
            self.folds["case"].set_state(
                "✓" if case.branch_id and case.clients else ("●" if step == "case" else "!"),
                " · ".join(x for x in (bank, case.purpose,
                                       f"allotted {case.allotment_date:%d-%m-%Y}" if case.allotment_date else "",
                                       status_text(case.status, case.status_label)) if x))
            if data:
                where = ", ".join(x for x in (data.get("address2"), data.get("address3"), data.get("locality"),
                                              data.get("city")) if x)
                unit = str(data.get("unit_no", "") or "")
                ptype = data.get("property_type", "")
                what = unit if unit.lower().startswith(ptype.lower()) else f"{ptype} {unit}".strip()
                self.summary_text.setText(f"<b>{what}{', ' + result['floor'] if result.get('floor') else ''}"
                                          f"{', ' + data['address1'] if data.get('address1') else ''}</b><br>{where}")
                self.ledger.set_rows([("Method", result["method"]),
                                      ("Market value", fields.inr(result.get("market_value")),
                                       fields.in_words(result.get("market_value"))),
                                      ("Realisable", fields.inr(result.get("realisable_value"))),
                                      ("Distress", fields.inr(result.get("distress_value"))),
                                      ("Jantri", fields.inr(result.get("jantri_value"))),
                                      ("Insurance", fields.inr(result.get("insurance_value")))])
                self.file_name.setText(services.file_name(case, data))
                missing = any(m.startswith("Missing") for lvl, m in found if lvl == "error")
                self.folds["property"].set_state(
                    "!" if missing else "✓",
                    " · ".join(x for x in (what, fields.inr(result.get("market_value")) or "",
                                           "some details still missing" if missing else "") if x))
            else:
                self.summary_text.setText("No property details yet.")
                self.ledger.set_rows([])
                self.file_name.setText("")
                self.folds["property"].set_state("●" if step == "property" else "○", "Not started")
            n_photos = sum(1 for d in pictures if d.kind == "Photo")
            others = len(pictures) - n_photos
            self.folds["photos"].set_state(
                "✓" if n_photos else ("●" if step == "photos" else "○"),
                f"{n_photos} photo{'s' if n_photos != 1 else ''}" + (f" · {others} map{'s' if others > 1 else ''} or screenshot{'s' if others > 1 else ''}" if others else "")
                if pictures else "None yet")
            warns = len(found) - errors
            self.fix_btn.setVisible(bool(errors) and bool(data))
            self.folds["checks"].set_state(
                "!" if errors else "✓",
                (f"{errors} to put right" if errors else "Nothing to put right")
                + (f" · {warns} to look at" if warns else ""))
            last = max(reports_made, key=lambda d: d.uploaded_at, default=None)
            self.folds["report"].set_state(
                "●" if step == "report" else ("✓" if last else "○"),
                "Not made yet" if last is None else f"Made {last.uploaded_at:%d-%m-%Y %H:%M}" if draft is None
                else f"Word file made {draft.made_at:%d-%m-%Y %H:%M}, no final PDF yet" if draft.final_at is None
                else "Word file changed since the final PDF" if draft.changed_since_final
                else f"Final PDF made {draft.final_at:%d-%m-%Y %H:%M}")
            self.folds["docs"].set_state("✓" if listed else "○",
                                         f"{len(listed)} file{'s' if len(listed) != 1 else ''}" if listed else "None yet")
            self.docs.load(case.id)
            from ..db import AuditLog
            hist = db.scalars(select(AuditLog).where(AuditLog.case_id == case.id).order_by(AuditLog.at.desc()).limit(20)).all()
            fill(self.history_table, [[f"{h.at:%d-%m-%Y %H:%M}", h.action.replace("_", " ")] for h in hist])
            self.folds["history"].set_state("", f"last change {hist[0].at:%d-%m-%Y}" if hist else "")
        self.history_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        if self.opened_for != self.case_id:          # a case opened afresh: only the next part is open
            self.opened_for = self.case_id
            for key, f in self.folds.items():
                f.set_open(key == action.split(":")[-1] if ":" in action and not action.startswith("status")
                           else False)
            if step == "case" or not data:
                self.folds["case"].set_open(step == "case")
        if doc_kind in PHOTO_KINDS:
            self.open_part("photos")
        elif doc_kind in DOCUMENT_KINDS:
            self.docs.kind.setCurrentIndex(max(self.docs.kind.findData(doc_kind), 0))
            self.open_part("docs")

    def save(self):
        with SessionLocal() as db:
            case = db.get(Case, self.case_id)
            services.update_case(db, case, status=self.status.currentData(), branch_id=self.branch.currentData(),
                                 purpose=self.purpose.currentText(), allotted_by=self.allotted_by.text(),
                                 allotment_date=self.allotted.as_date(), inspection_date=self.visit.as_date(),
                                 report_date=self.report.as_date(), fee=self.fee.text(), notes=self.notes.toPlainText(),
                                 clients=self.clients.values())
        self.win.flash("Saved.")
        self.load()

    def delete(self):
        with SessionLocal() as db:
            case = db.get(Case, self.case_id)
            text, ok = QInputDialog.getText(self, "Delete case", f"Type the reference number {case.ref_no} to delete "
                                            "this case and its documents:")
            if not ok:
                return
            try:
                ref = case.ref_no
                services.delete_case(db, case, text)
            except services.Problem as p:
                self.win.flash(str(p), error=True)
                return
        self.win.flash(f"Case {ref} deleted. It is still in backups made before today.")
        self.win.go("cases")


# ---------------------------------------------------------------- banks, activity, settings

class BanksScreen(Page):
    def __init__(self, win):
        super().__init__(win, "Banks and branches", "banks")
        two = QHBoxLayout()
        two.setSpacing(20)
        self.list_box = QVBoxLayout()
        self.list_box.setSpacing(16)
        two.addLayout(self.list_box, 1)
        add = Panel("Add a bank")
        self.name, self.short = QLineEdit(), QLineEdit()
        self.name.setPlaceholderText("State Bank of India")
        self.short.setPlaceholderText("SBI")
        add.add(label("Full name", "flabel"))
        add.add(self.name)
        add.add(label("Short name", "flabel"))
        add.add(self.short)
        add.add(button("Add bank", on_click=self.add_bank))
        two.addWidget(add, 1, Qt.AlignTop)
        self.outer.addLayout(two)
        self.outer.addStretch(1)

    def load(self, **kw):
        _clear(self.list_box)
        with SessionLocal() as db:
            home = services.home_city(db)
            for b in services.banks(db):
                p = Panel(b.name, b.short)
                p.add(label(" · ".join(br.name for br in b.branches) or "No branches yet.", wrap=True))
                row = QHBoxLayout()
                name, city = QLineEdit(), QLineEdit(home)
                city.setPlaceholderText("City")
                name.setPlaceholderText("Branch name")
                row.addWidget(name, 2)
                row.addWidget(city, 1)
                row.addWidget(button("Add branch", "secondary", lambda _c=False, i=b.id, n=name, c=city: self.add_branch(i, n, c)))
                p.add(row)
                self.list_box.addWidget(p)
            if not services.banks(db):
                self.list_box.addWidget(label("No banks yet.", "sub"))
        self.list_box.addStretch(1)

    def add_bank(self):
        with SessionLocal() as db:
            try:
                services.add_bank(db, self.name.text(), self.short.text())
            except services.Problem as p:
                self.win.flash(str(p), error=True)
                return
        self.win.flash(f"Added {self.name.text().strip()}.")
        self.name.clear()
        self.short.clear()
        self.load()

    def add_branch(self, bank_id, name, city):
        with SessionLocal() as db:
            try:
                services.add_branch(db, db.get(Bank, bank_id), name.text(), city.text())
            except services.Problem as p:
                self.win.flash(str(p), error=True)
                return
        self.win.flash(f"Added branch {name.text().strip()}.")
        self.load()


class ActivityScreen(Page):
    def __init__(self, win):
        super().__init__(win, "Activity", "activity")
        self.set_crumb("Everything done in the app, newest first")
        self.table = register(["When", "What", "Case", "Details"])
        self.outer.addWidget(self.table)
        self.outer.addStretch(1)

    def load(self, **kw):
        with SessionLocal() as db:
            rows, refs = services.activity(db)
            fill(self.table, [[f"{r.at:%d-%m-%Y %H:%M}", r.action.replace("_", " "),
                               (f"#{refs[r.case_id]}" if refs.get(r.case_id) else "deleted") if r.case_id else "",
                               r.detail[:160]] for r in rows])
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)


class SettingsScreen(Page):
    PRACTICE = [("practice_name", "Practice name"), ("valuer_name", "Valuer's name"),
                ("registration_no", "Registration no. (section 514, for Form 170)"), ("valuer_pan", "Valuer's PAN"),
                ("practice_address", "Address"), ("phone", "Phone (with STD code)"), ("valuer_mobile", "Mobile"),
                ("email", "Email"), ("valuer_capacity", "Signs Form 170 as"), ("valuer_place", "Place")]
    DEFAULTS = [("realisable_pct", "Realisable %"), ("distress_pct", "Distress %"), ("total_life_years", "Total life (years)"),
                ("jantri_dep_rate", "Jantri depreciation (% per year)"),
                ("firm_codes", "Valuation firm codes (comma separated; each picks a letterhead)"),
                ("first_ref_no", "First reference number")]

    def __init__(self, win):
        super().__init__(win, "Settings", "settings")
        self.previews: dict = {}
        size = Panel("Text size")
        size.add(label("Makes the words in the whole program larger or smaller.", "sub", wrap=True))
        self.text_size = Segmented([name for _, name in theme.TEXT_SIZES])
        self.text_size.changed.connect(self._text_size)
        size.add(self.text_size)
        self.outer.addWidget(size)
        two = self.two = QHBoxLayout()
        two.setSpacing(20)
        left = Panel("Practice")
        self.inputs: dict[str, QLineEdit] = {}
        form = QFormLayout()
        form.setVerticalSpacing(8)
        for k, text in self.PRACTICE:
            self.inputs[k] = QLineEdit()
            form.addRow(label(text, "flabel", wrap=True), self.inputs[k])
        left.add(form)
        left.add(label("Defaults", "h2"))
        form2 = QFormLayout()
        form2.setVerticalSpacing(8)
        for k, text in self.DEFAULTS:
            self.inputs[k] = QLineEdit()
            form2.addRow(label(text, "flabel", wrap=True), self.inputs[k])
        left.add(form2)
        left.add(button("Save settings", on_click=self.save))
        left_col = QVBoxLayout()
        left_col.addWidget(left)
        left_col.addStretch(1)
        two.addLayout(left_col, 1)
        right = QVBoxLayout()
        right.setSpacing(16)
        self.backups = Panel("Backups")
        self.backups.add(label("A backup runs automatically once a day while the app is open, to every folder below "
                               "that's connected. Backups are encrypted: they open only with your password or "
                               "recovery key.", "sub", wrap=True))
        self.dest_table = register(["Folder", "State"])
        self.backups.add(self.dest_table)
        do = QHBoxLayout()
        do.addWidget(button("Back up now", "secondary", self.backup_now))
        do.addWidget(button("Restore from a backup…", "secondary", self.restore_backup))
        do.addStretch(1)
        self.backups.add(do)
        self.backups.add(label("Extra backup folders, one per line (pen drive, external disk, Google Drive or "
                               "OneDrive folder)", "flabel", wrap=True))
        self.extra = QPlainTextEdit()
        self.extra.setPlaceholderText("E:\\ValuationBackups")
        theme.sized(self.extra, lambda w: w.setFixedHeight(theme.px(70)))
        self.backups.add(self.extra)
        row = QHBoxLayout()
        row.addWidget(button("Add folder…", "secondary", self.pick_folder))
        row.addWidget(button("Save backup folders", "secondary", self.save))
        row.addStretch(1)
        self.backups.add(row)
        right.addWidget(self.backups)

        self.paper = Panel("Reports, letterheads and stamps")
        self.paper.add(label("Reports are saved in this folder: the Word file and its final PDF.", "flabel", wrap=True))
        folder_row = QHBoxLayout()
        self.reports_folder = QLineEdit()
        folder_row.addWidget(self.reports_folder, 1)
        folder_row.addWidget(button("Choose…", "secondary", self.pick_reports_folder))
        self.paper.add(folder_row)
        self.paper.add(label("Each firm code prints its own letterhead at the top of the report, and its own stamp "
                             "wherever the report has the stamp. Use PNG or JPEG pictures: the letterhead strip, and "
                             "the round stamp cut out square (a PNG with a clear background looks best). Importing "
                             "one of your reports on the Formats screen keeps its letterhead here when its code has "
                             "none yet.", "sub", wrap=True))
        self.lh_box = QVBoxLayout()
        self.lh_box.setSpacing(10)
        self.paper.add(self.lh_box)
        self.paper.add(button("Save folder", "secondary", self.save))
        right.addWidget(self.paper)
        from ..version import VERSION
        self.updates_panel = Panel("Updates")
        self.updates_panel.add(label(f"This is version {VERSION}.", "flabel"))
        self.updates_panel.add(label(
            "Updates come as one file, \"Valuation Records <version>.vrupdate\", on a pen drive, in a shared "
            "folder or by WhatsApp. Nothing is downloaded. The program notices one on a pen drive, in "
            "Downloads, on the desktop, in Documents or in a backup folder, and offers to install it; "
            "double-clicking the file works too. Only updates made for this program are accepted, and a "
            "backup is made before each one.", "sub", wrap=True))
        up_row = QHBoxLayout()
        up_row.addWidget(button("Look for an update now", "secondary", self.look_for_update))
        up_row.addWidget(button("Install from a file…", "secondary", self.pick_update))
        up_row.addStretch(1)
        self.updates_panel.add(up_row)
        right.addWidget(self.updates_panel)
        about = Panel("About")
        about.add(label(f"Valuation Records {VERSION}", "h3"))
        about.add(label("Cases, valuations and reports for a property valuation practice. Designed and built by "
                        "Joy Patel. © 2026 Joy Patel.", "sub", wrap=True))
        about.add(label("Ctrl+N new case  ·  Ctrl+F search  ·  Ctrl+S save  ·  Ctrl+PgUp and PgDn turn the form's "
                        "pages  ·  Ctrl+L lock", "sub", wrap=True))
        pw = Panel("Change password")
        self.current_pw, self.new_pw = QLineEdit(), QLineEdit()
        for w in (self.current_pw, self.new_pw):
            w.setEchoMode(QLineEdit.Password)
        pw.add(label("Current password", "flabel"))
        pw.add(self.current_pw)
        pw.add(label("New password (10+ characters)", "flabel"))
        pw.add(self.new_pw)
        pw.add(button("Change password", on_click=self.change_password))
        right.addWidget(pw)
        right.addWidget(about)
        right.addStretch(1)
        two.addLayout(right, 1)
        self.outer.addLayout(two)
        self.outer.addStretch(1)

    def load(self, **kw):
        with SessionLocal() as db:
            s = get_settings(db)
        self.text_size.set_value(dict(theme.TEXT_SIZES)[self.win.text_size()])
        for k, w in self.inputs.items():
            w.setText(s.get(k, ""))
        self.extra.setPlainText(s.get("extra_backup_dirs", ""))
        self.reports_folder.setText(s.get("reports_folder", ""))
        self.reports_folder.setPlaceholderText(str(services.reports_folder({})))
        self._letterheads(s)
        rows = []
        for d in services.backup_destinations(s):
            connected = d == BACKUP_DIR or d.exists()
            latest = backup.list_backups(d)[:1] if connected else []
            rows.append([str(d), "not connected" if not connected else f"last {latest[0].name[7:15]}" if latest else "none yet"])
        fill(self.dest_table, rows)
        self.dest_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)

    def save(self):
        with SessionLocal() as db:
            services.save_settings(db, {**{k: w.text() for k, w in self.inputs.items()},
                                        "extra_backup_dirs": self.extra.toPlainText(),
                                        "reports_folder": self.reports_folder.text()})
        self.win.flash("Settings saved.")
        self.win._refresh_brand()
        self.load()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.restyled()

    def restyled(self):
        """Two columns where there is room, one under the other where there isn't."""
        self.two.setDirection(QHBoxLayout.LeftToRight if self.width() >= theme.px(1150) else QHBoxLayout.TopToBottom)

    def _text_size(self):
        name = self.text_size.value()             # empty when he clicks the one already chosen
        self.win.set_text_size(next((k for k, n in theme.TEXT_SIZES if n == name), self.win.text_size()))
        self.text_size.set_value(dict(theme.TEXT_SIZES)[self.win.text_size()])

    def _letterheads(self, s: dict):
        from PySide6.QtGui import QPixmap
        from PySide6.QtWidgets import QLabel
        _clear(self.lh_box)
        with SessionLocal() as db:
            heads = {code: (lh.content, lh.filename) for code, lh in services.letterheads(db).items()}
            stamps = {code: (st.content, st.filename) for code, st in services.stamps(db).items()}
        codes = list(dict.fromkeys(services.firm_codes(s) + sorted(heads) + sorted(stamps)))

        def picture(have, width: int, none: str) -> QLabel:
            pic = QLabel()
            if have:
                key = (hashlib.sha1(have[0]).digest(), width)       # full-size scans take a while to open
                if key not in self.previews:
                    pm = QPixmap()
                    pm.loadFromData(have[0])
                    self.previews[key] = pm.scaled(width, 70, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                pic.setPixmap(self.previews[key])
                pic.setToolTip(have[1])
            else:
                pic.setText(none)
                pic.setObjectName("sub")
            return pic

        for code in codes:
            row = QHBoxLayout()
            row.setSpacing(10)
            name = label(code, "h2")
            name.setFixedWidth(theme.px(44))
            row.addWidget(name)
            row.addWidget(picture(heads.get(code), 300, "No letterhead"), 3)
            row.addWidget(button("Letterhead…", "secondary", lambda _=False, c=code: self.pick_letterhead(c)))
            if code in heads:
                row.addWidget(button("✕", "secondary", lambda _=False, c=code: self.remove_letterhead(c)))
            row.addSpacing(24)
            row.addWidget(picture(stamps.get(code), 70, "No stamp"), 1)
            row.addWidget(button("Stamp…", "secondary", lambda _=False, c=code: self.pick_letterhead(c, True)))
            if code in stamps:
                row.addWidget(button("✕", "secondary", lambda _=False, c=code: self.remove_letterhead(c, True)))
            self.lh_box.addLayout(row)
            self.lh_box.addWidget(hrule())

    def pick_letterhead(self, code: str, stamp: bool = False):
        what = "stamp" if stamp else "letterhead"
        path, _ = QFileDialog.getOpenFileName(self, f"The {what} for {code}", "", "Pictures (*.png *.jpg *.jpeg)")
        if not path:
            return
        try:
            with SessionLocal() as db:
                services.set_letterhead(db, code, path, stamp)
        except services.Problem as p:
            self.win.flash(str(p), error=True)
            return
        self.win.flash(f"The {what} for {code} is saved.")
        self.load()

    def remove_letterhead(self, code: str, stamp: bool = False):
        what = "stamp" if stamp else "letterhead"
        if QMessageBox.question(self, f"Remove the {what}", f"Remove the {what} for {code}?") != QMessageBox.Yes:
            return
        with SessionLocal() as db:
            services.remove_letterhead(db, code, stamp)
        self.load()

    def look_for_update(self):
        from .. import updates
        from PySide6.QtWidgets import QApplication
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            found = updates.find(self.win.updater._extra_places())
        finally:
            QApplication.restoreOverrideCursor()
        if found is None:
            self.win.flash("No newer update found. Put the update file on a pen drive, in Downloads or on "
                           "the desktop, or use Install from a file.")
            return
        self.win.updater.dismissed.discard(str(found.path))
        self.win.updater.bar.offer(found)

    def pick_update(self):
        path, _ = QFileDialog.getOpenFileName(self, "Update file", str(Path.home() / "Downloads"),
                                              "Update files (*.vrupdate)")
        if path:
            self.win.updater.open_file(Path(path))

    def pick_reports_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Folder for reports")
        if d:
            self.reports_folder.setText(d)

    def pick_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Choose a backup folder")
        if d:
            self.extra.setPlainText((self.extra.toPlainText().rstrip() + "\n" + d).strip())

    def backup_now(self):
        for dest, result in services.run_backup(self.win.key):
            self.win.flash(f"Backup to {dest or 'all'}: {result}", error=not result.startswith("ok"))
        self.load()

    def restore_backup(self):
        from .restore_dialog import RestoreDialog
        if self.win.screens["case"].report_panel.worker is not None:
            self.win.flash("A report is being made. Restore when it has finished.", error=True)
            return
        d = RestoreDialog(self, self.win.key)
        if d.exec() == RestoreDialog.Accepted:
            self.win.restored(d.key, d.said())

    def change_password(self):
        try:
            services.change_password(self.win.key, self.current_pw.text(), self.new_pw.text())
        except services.Problem as p:
            self.win.flash(str(p), error=True)
            return
        self.current_pw.clear()
        self.new_pw.clear()
        self.win.flash("Password changed. Backups made from now on open with the new password; older ones still "
                       "open with the old password or the recovery key.")
