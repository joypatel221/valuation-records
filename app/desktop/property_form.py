"""The property details form, built from the field list in fields.py: each section, its fields, the
switches and button rows, the tables Form 170 repeats, and the values worked out as he types.

The form is paged: one section at a time, with Back and Next. Moving to another page saves what was
typed, so nothing is lost and nothing has to be remembered. The list of pages on the left marks each one:
✓ filled in, ! something the checks ask for is still empty, ○ not started."""

from __future__ import annotations

import json
import webbrowser

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QHeaderView, QLineEdit, QListWidget, QListWidgetItem,
                               QMessageBox, QScrollArea, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import fields, maps, services
from ..db import Case, Property, SessionLocal, get_settings
from . import theme
from .documents_panel import DocumentsPanel
from .drawings import Band, PlotSketch
from .map_panel import MapPanel
from .widgets import Field, Grid, Ledger, Panel, RowTable, button, hrule, label


def _conds(cond) -> list[tuple[str, list[str]]]:
    if not cond:
        return []
    conds = [cond] if isinstance(cond[0], str) else cond
    return [(a, b.split("|")) for a, b in conds]


def _shed_cost(row: dict) -> float:
    area, rate, lump = (fields.to_number(row.get(k)) for k in ("area", "rate", "lump"))
    return (area * rate) if area and rate else (lump or 0)


def _mark_icon(mark: str) -> QIcon:
    """A page's mark drawn in a fixed box, so the page names line up whatever the mark."""
    pix = QPixmap(28, 28)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setPen(QColor(theme.colors()["ink" if mark != "○" else "ink3"]))
    f = QFont(theme.SANS)
    f.setPixelSize(20)
    f.setBold(mark == "!")
    p.setFont(f)
    p.drawText(pix.rect(), Qt.AlignCenter, mark)
    p.end()
    pix.setDevicePixelRatio(2)
    return QIcon(pix)


class ChecksPanel(Panel):
    def __init__(self):
        super().__init__("Checks before sending")
        self.list = label("", wrap=True)
        self.list.setTextFormat(Qt.RichText)
        self.add(self.list)
        self.notes = label("", "sub", wrap=True)
        self.add(self.notes)

    def show_checks(self, checks: list[tuple[str, str]], notes: list[str] | None = None):
        errors = sum(1 for lvl, _ in checks if lvl == "error")
        self.sub.setText(f"{errors} to fix · {len(checks) - errors} to look at" if checks else "")
        if checks:
            rows = "".join(f"<tr><td style='padding:3px 10px 3px 0;font-weight:700'>{'✕' if lvl == 'error' else '!'}</td>"
                           f"<td style='padding:3px 0'>{msg}</td></tr>" for lvl, msg in checks)
            self.list.setText(f"<table>{rows}</table>")
        else:
            self.list.setText("<b>✓</b>&nbsp;&nbsp;No problems found.")
        self.notes.setText(("Filled in for you: " + "; ".join(notes)) if notes else "")
        self.notes.setVisible(bool(notes))


class PropertyScreen(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.case_id = None
        self.dirty = False
        self.method_chosen = True
        self.setObjectName("page")
        whole = QVBoxLayout(self)
        whole.setContentsMargins(0, 0, 0, 0)
        whole.setSpacing(0)
        self.band = Band("cases")
        self.band.lay.setContentsMargins(40, 12, 40, 14)
        whole.addWidget(self.band)
        outer = QVBoxLayout()
        outer.setContentsMargins(40, 14, 40, 0)
        outer.setSpacing(10)
        whole.addLayout(outer, 1)
        head = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(2)
        self.crumb = button("", "link", lambda: self.win.go("case", case_id=self.case_id))
        titles.addWidget(self.crumb, 0, Qt.AlignLeft)
        titles.addWidget(label("Property details", "h1"))
        head.addLayout(titles)
        head.addStretch(1)
        self.progress = label("", "nexttext")
        head.addWidget(self.progress, 0, Qt.AlignBottom)
        self.band.lay.addLayout(head)

        body = QHBoxLayout()
        body.setSpacing(22)
        self.nav = QListWidget()
        self.nav.setObjectName("sections")
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        theme.sized(self.nav, lambda w: (w.setFixedWidth(theme.wide(220)), w.setIconSize(QSize(theme.px(14), theme.px(14)))))
        self.nav.setWordWrap(True)
        self.nav.itemClicked.connect(lambda item: self.go_page(item.data(Qt.UserRole)))
        body.addWidget(self.nav)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        form = QWidget()
        form.setObjectName("scrollBody")
        self.form_lay = QVBoxLayout(form)
        self.form_lay.setContentsMargins(0, 8, 14, 30)
        self.form_lay.setSpacing(28)
        self.scroll.setWidget(form)
        body.addWidget(self.scroll, 3)

        side_scroll = QScrollArea()
        side_scroll.setWidgetResizable(True)
        side_scroll.setFrameShape(QFrame.NoFrame)
        theme.sized(side_scroll, lambda w: w.setFixedWidth(theme.wide(360)))
        side = QWidget()
        side.setObjectName("scrollBody")
        self.side = QVBoxLayout(side)
        self.side.setContentsMargins(0, 8, 8, 30)
        self.side.setSpacing(16)
        side_scroll.setWidget(side)
        body.addWidget(side_scroll)
        outer.addLayout(body, 1)

        bar = QFrame()
        bar.setObjectName("savebar")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(0, 10, 0, 12)
        bl.setSpacing(10)
        self.back_btn = button("", "secondary", lambda: self.step(-1))
        bl.addWidget(self.back_btn)
        bl.addStretch(1)
        self.unsaved = label("●  Not saved yet")
        self.unsaved.hide()
        bl.addWidget(self.unsaved)
        bl.addWidget(button("Save  (Ctrl+S)", "secondary", self.save))
        self.next_btn = button("", on_click=lambda: self.step(1))
        self.next_btn.setMinimumWidth(220)
        bl.addWidget(self.next_btn)
        outer.addWidget(bar)
        self.page_key = ""
        self.pages_seen: dict[int, str] = {}       # case id -> the page he was last on

        self._build_sidebar()
        self.view: fields.FormatView | None = None
        self._signature = None
        self.stored: dict = {}
        self.fields: dict[str, Field] = {}
        self._firms_hint: list[str] = []
        self.recalc_timer = QTimer(self, singleShot=True, interval=350, timeout=self.recalc)
        from PySide6.QtGui import QKeySequence, QShortcut
        QShortcut(QKeySequence("Ctrl+S"), self, activated=self.save)
        for keys, d in (("Ctrl+PgDown", 1), ("Alt+Right", 1), ("Ctrl+PgUp", -1), ("Alt+Left", -1)):
            QShortcut(QKeySequence(keys), self, activated=lambda d=d: self.step(d))

    # ---------------------------------------------------------------- building the form for a format
    def _build_form(self, view: fields.FormatView):
        """Lay the form out as the report format says: its sections, their order and names, its fields."""
        while self.form_lay.count():
            item = self.form_lay.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.nav.clear()
        self.view = view
        self._signature = (view.name, json.dumps(view.layout, sort_keys=True, default=str), tuple(view.format_names))
        self.sheds = self.shedx = self.tech = self.maps_btn = self.links = self.sketch = self.map = None
        self.shed_value = None
        self.fields: dict[str, Field] = {}
        self.sections: dict[str, QWidget] = {}
        self.tables: dict[str, RowTable] = {}
        self.docs_notes: dict[str, tuple] = {}
        self.show_rules: list[tuple[QWidget, list]] = []
        self.grids: list[Grid] = []
        firms_hint = self._firms_hint
        if getattr(self, "docs", None) is not None and self.docs.parent() is self:
            self.docs.deleteLater()
        self.docs = DocumentsPanel(self.win)
        self.docs.setParent(self)
        self.docs.hide()                    # until its page takes it in; some formats have no Documents page
        self.docs.changed.connect(self.recalc)
        for no, (key, title, fs) in enumerate(view.visible_sections(), 1):
            sec = QWidget()
            lay = QVBoxLayout(sec)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(12)
            head = QHBoxLayout()
            num = label(f"{no:02d}", "secno")
            head.addWidget(num)
            sec.num = num
            head.addWidget(label(title, "h2"))
            head.addStretch(1)
            lay.addLayout(head)
            lay.addWidget(hrule(ink=True))
            if key == "boundaries":
                self.sketch = PlotSketch(ground=True)       # drawn again as he types the four sides
                theme.sized(self.sketch, lambda w: w.setFixedHeight(theme.px(205)))
                lay.addWidget(self.sketch)
            if key == "documents":
                lay.addWidget(self.docs)
                self.docs.show()
                lay.addWidget(label("For the report", "h3"))
            grid = Grid()
            for f in fs:
                w = Field(f, firms_hint)
                w.changed.connect(lambda name=f.name: self._changed(name))
                self.fields[f.name] = w
                grid.add(w, f.size)
                if f.show_if:
                    self.show_rules.append((w, _conds(f.show_if)))
                if f.needs_doc:
                    note = label("", "needsdoc", wrap=True)
                    note.setTextFormat(Qt.RichText)
                    note.linkActivated.connect(lambda _l, kind=f.needs_doc: self._upload(kind))
                    w.extra.addWidget(note)
                    self.docs_notes[f.name] = (note, f)
            lay.addWidget(grid)
            self.grids.append(grid)
            if key == "sheds":
                lay.addWidget(label("Rates are depreciated replacement rates per unit of area. Use a lump sum for "
                                    "items without an area (flooring, compound wall, tanks).", "sub", wrap=True))
                self.sheds = RowTable([("desc", "Description and specifications", "text"), ("area", "Area", "number"),
                                       ("rate", "Rate ₹", "money"), ("lump", "Lump sum ₹", "money")],
                                      computed=_shed_cost, computed_label="Cost ₹", blank=3)
                self.sheds.changed.connect(lambda: self._changed(""))
                lay.addWidget(self.sheds)
                self.shed_value = label("", "sub", wrap=True)
                lay.addWidget(self.shed_value)
                lay.addWidget(label("Buildings listed but not valued", "h3"))
                lay.addWidget(label("Shown in the report with their area, but not counted in the value, the built-up "
                                    "area or the Jantri.", "sub", wrap=True))
                self.shedx = RowTable([("desc", "Description and specifications", "text"), ("area", "Area", "number")])
                self.shedx.changed.connect(lambda: self._changed(""))
                lay.addWidget(self.shedx)
            for tname, t in fields.TABLES.items():
                if t.section != key:
                    continue
                lay.addWidget(label(t.title, "h3"))
                if t.help:
                    lay.addWidget(label(t.help, "sub", wrap=True))
                rt = RowTable([(c.name, c.label, c.kind, c.options) for c in t.cols], total=t.total, blank=t.blank)
                rt.changed.connect(lambda: self._changed(""))
                self.tables[tname] = rt
                lay.addWidget(rt)
            if key == "f170_ip":
                lay.addWidget(self._tech_grid())
            if key == "location":
                self.map = MapPanel()                       # drawn again when the location changes
                self.map.found.connect(self._place_found)
                lay.addWidget(self.map)
                links = self.links = QHBoxLayout()
                self.maps_btn = button("Open in Google Maps ↗", "link", self._open_maps)
                links.addWidget(self.maps_btn)
                links.addWidget(button("GARVI, Jantri rates ↗", "link", lambda: webbrowser.open("https://garvi.gujarat.gov.in/")))
                links.addWidget(button("AnyROR, village forms 7/12 and 8-A ↗", "link",
                                       lambda: webbrowser.open("https://anyror.gujarat.gov.in/")))
                links.addStretch(1)
                lay.addLayout(links)
            self.form_lay.addWidget(sec)
            self.sections[key] = sec
            sec.title = title
            sec.names = [f.name for f in fs]
            item = QListWidgetItem(_mark_icon("○"), title)
            item.setData(Qt.UserRole, key)
            self.nav.addItem(item)
            if key in fields.SECTION_SHOW_IF:
                self.show_rules.append((sec, [(a, b.split("|")) for a, b in fields.SECTION_SHOW_IF[key]]))
        self.form_lay.addStretch(1)
        # options of one list that depend on another (type of property → property)
        self.options_by = [(name, w.f.options_by) for name, w in self.fields.items() if w.f.options_by]

    def _tech_grid(self) -> QWidget:
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        toggle = button("Technical details of the buildings  ▸   annexure to item 8(C)(ii)", "secondary")
        toggle.setCheckable(True)
        lay.addWidget(toggle, 0, Qt.AlignLeft)
        inner = QWidget()
        il = QVBoxLayout(inner)
        il.setContentsMargins(0, 6, 0, 0)
        il.addWidget(label("Fill in what applies. Grey entries for the main building come from the Building section "
                           "and are used unless you type over them.", "sub", wrap=True))
        t = QTableWidget(len(fields.TECH_ROWS), len(fields.TECH_COLS) + 1)
        t.setObjectName("rows")
        t.setHorizontalHeaderLabels(["Item"] + [c[1] for c in fields.TECH_COLS])
        t.setVerticalHeaderLabels([no for _, no, _ in fields.TECH_ROWS])
        t.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for r, (_, _, text) in enumerate(fields.TECH_ROWS):
            item = QTableWidgetItem(text)
            item.setFlags(Qt.ItemIsEnabled)
            t.setItem(r, 0, item)
            for c in range(len(fields.TECH_COLS)):
                t.setItem(r, c + 1, QTableWidgetItem(""))
        theme.sized(t, lambda t: (t.verticalHeader().setDefaultSectionSize(theme.px(30)),
                                  t.setFixedHeight(theme.px(30 * len(fields.TECH_ROWS) + 40))))
        t.itemChanged.connect(lambda *_: self._changed(""))
        self.tech = t
        il.addWidget(t)
        inner.hide()
        toggle.toggled.connect(inner.setVisible)
        lay.addWidget(inner)
        return box

    def _build_sidebar(self):
        self.values = Panel("Values")
        self.values.setObjectName("titleblock")         # dark, like a drawing's title block
        self.mv_label = label("Market value", "flabel")
        self.values.add(self.mv_label)
        self.mv = label("—", "big")
        self.values.add(self.mv)
        self.mv_words = label("", "sub", wrap=True)
        self.values.add(self.mv_words)
        self.ledger = Ledger()
        self.values.add(self.ledger)
        self.file_name = label("", "mono", wrap=True)
        self.file_name.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.values.add(self.file_name)
        self.side.addWidget(self.values)
        self.f170 = Panel("Form 170")
        self.f170_ledger = Ledger()
        self.f170.add(self.f170_ledger)
        self.side.addWidget(self.f170)
        self.checks = ChecksPanel()
        self.side.addWidget(self.checks)
        self.comps = Panel("Past valuations nearby")
        self.comps_text = label("", wrap=True)
        self.comps_text.setTextFormat(Qt.RichText)
        self.comps_text.linkActivated.connect(lambda href: self.win.go("case", case_id=int(href)))
        self.comps.add(self.comps_text)
        self.side.addWidget(self.comps)
        self.side.addStretch(1)

    # ---------------------------------------------------------------- loading a case
    def load(self, case_id: int | None = None, **kw):
        if case_id is not None:
            self.case_id = case_id
        self._loading = True
        self.location_typed = False
        self._coords = None
        with SessionLocal() as db:
            case = db.get(Case, self.case_id)
            if case is None:
                self._loading = False
                self.win.go("cases")
                return
            if case.property is None:
                case.property = Property(data={})
                db.commit()
            settings = get_settings(db)
            self.crumb.setText(f"Case {case.ref_no} · {case.client_names}")
            data = dict(case.property.data)
            self.stored = dict(data)
            self._firms_hint[:] = services.firm_codes(settings)
            view = services.view_for(db, data.get("report_format"))
            if self._sig(view) != self._signature:
                self._build_form(view)
            self.method_chosen = "report_type" in data
            result = fields.compute(data, settings, case.report_date)
            data.setdefault("report_type", result["method"])
            if data.get("tp_scheme"):
                data.setdefault("ip_tp_scheme", "Yes")
            self._fill(data)
        self._loading = False
        keys = self._page_keys()
        remembered = self.pages_seen.get(self.case_id)
        self.page_key = remembered if remembered in keys else (keys[0] if keys else "")
        self.docs.load(self.case_id)
        self._apply_rules()
        self.recalc()
        self.set_dirty(False)
        self.scroll.verticalScrollBar().setValue(0)

    @staticmethod
    def _sig(view: fields.FormatView):
        return (view.name, json.dumps(view.layout, sort_keys=True, default=str), tuple(view.format_names))

    def _fill(self, data: dict):
        for name, w in self.fields.items():
            w.set_value(data.get(name))
        if self.sheds:
            self.sheds.set_rows(data.get("shed_items") or [])
            self.shedx.set_rows(data.get("shed_excluded") or [])
        for tname, rt in self.tables.items():
            rt.set_rows(data.get(tname) or [])
        if self.tech:
            tech = data.get("tech") or {}
            for r, (key, _, _) in enumerate(fields.TECH_ROWS):
                for c, (col, _) in enumerate(fields.TECH_COLS):
                    self.tech.item(r, c + 1).setText((tech.get(key) or {}).get(col, ""))

    def _switch_format(self):
        """Another report format was chosen: lay the form out its way, keeping everything typed."""
        data = self.collect()
        with SessionLocal() as db:
            view = services.view_for(db, data.get("report_format"))
        if self._sig(view) == self._signature:
            return
        self._loading = True
        self.stored = {**self.stored, **data}
        self._build_form(view)
        self.docs.load(self.case_id)
        self._fill(data)
        self._loading = False
        self._apply_rules()
        self.recalc()

    # ---------------------------------------------------------------- reacting to edits
    def _changed(self, name: str):
        if getattr(self, "_loading", False):
            return
        self.set_dirty(True)
        if name == "report_format":
            QTimer.singleShot(0, self._switch_format)     # after this click: the button is about to be rebuilt
            return
        if name == "property_type" and not self.method_chosen and "report_type" in self.fields:
            want = fields.COMP if self.fields["property_type"].value() in fields.COMPOSITE_TYPES else fields.LB
            if self.fields["property_type"].value():
                self.fields["report_type"].set_value(want)
        elif name == "report_type":
            self.method_chosen = True
        if name in ("maps_url", "latitude", "longitude"):
            self.location_typed = name == "maps_url"
        if name == "maps_url" and {"latitude", "longitude"} <= set(self.fields):
            coords = fields.coords_from_maps(self.fields["maps_url"].value())
            if coords:
                self.fields["latitude"].set_value(str(coords[0]))
                self.fields["longitude"].set_value(str(coords[1]))
        self._apply_rules()
        self.recalc_timer.start()

    def _rule_values(self) -> dict:
        values = {**self.stored, **{n: w.value() for n, w in self.fields.items()}}
        if self.view and values.get("report_format") == self.view.name:
            values["report_format"] = self.view.base     # a copied format follows its standard format's rules
        return values

    def _apply_rules(self):
        values = self._rule_values()
        for name, (src, mapping) in self.options_by:
            self.fields[name].set_options(mapping.get(values.get(src)))
        moved = False
        for w, conds in self.show_rules:      # what a widget's rule says, not isHidden(): new widgets count as
            show = all(values.get(a, "") in wanted for a, wanted in conds)   # hidden until first drawn
            if getattr(w, "rule_hidden", None) != (not show):
                w.rule_hidden = not show
                w.setVisible(show)
                moved = True
        for name, (note, f) in self.docs_notes.items():
            note.setVisible(values.get(name) == f.options[0])
        if moved:
            for g in self.grids:
                g.reflow()
        for i in range(self.nav.count()):
            item = self.nav.item(i)
            item.setHidden(getattr(self.sections[item.data(Qt.UserRole)], "rule_hidden", False))
        n = 0
        for sec in self.sections.values():                # number only the sections shown
            if not getattr(sec, "rule_hidden", False):
                n += 1
                sec.num.setText(f"{n:02d}")
        self._show_page()

    # ---------------------------------------------------------------- pages
    def _page_keys(self) -> list[str]:
        return [k for k, sec in self.sections.items() if not getattr(sec, "rule_hidden", False)]

    def _show_page(self):
        """Show only the current page's section. A page hidden by the format or method moves him on to the
        nearest one still shown."""
        keys = self._page_keys()
        if not keys:
            return
        if self.page_key not in keys:
            order = list(self.sections)
            here = order.index(self.page_key) if self.page_key in order else 0
            later = [k for k in keys if order.index(k) >= here]
            self.page_key = later[0] if later else keys[-1]
        if theme.dressed(self.nav):
            if theme.dress(self.sections[self.page_key]):
                QTimer.singleShot(0, self._fit_grids)      # its buttons have their true widths only now
        for key, sec in self.sections.items():
            sec.setVisible(key == self.page_key and not getattr(sec, "rule_hidden", False))
        i = keys.index(self.page_key)
        self.progress.setText(f"Page {i + 1} of {len(keys)}")
        titles = {k: self.sections[k].title for k in keys}
        amp = lambda t: t.replace("&", "&&")         # noqa: E731 - a lone & would underline the next letter
        self.back_btn.setText(f"←  {amp(titles[keys[i - 1]])}" if i else "←  Back to the case")
        self.next_btn.setText(f"Next: {amp(titles[keys[i + 1]])}  →" if i + 1 < len(keys)
                              else "Done: back to the case  →")
        self.nav.blockSignals(True)
        for r in range(self.nav.count()):
            if self.nav.item(r).data(Qt.UserRole) == self.page_key:
                self.nav.setCurrentRow(r)
        self.nav.blockSignals(False)
        if self.case_id is not None:
            self.pages_seen[self.case_id] = self.page_key

    def go_page(self, key: str):
        """Another page: what was typed on this one is saved first."""
        if key == self.page_key:
            return
        if self.dirty:
            self.save(quiet=True)
        self.page_key = key
        self._show_page()
        self._show_map()
        if key == "boundaries" and self.sketch is not None:
            self.sketch.play()
        self.scroll.verticalScrollBar().setValue(0)
        first = next((w for n, w in self.fields.items() if n in self.sections[key].names and w.isVisibleTo(self)),
                     None)
        if first is not None:
            first.focus_input()

    def step(self, d: int):
        keys = self._page_keys()
        i = keys.index(self.page_key) if self.page_key in keys else 0
        if 0 <= i + d < len(keys):
            self.go_page(keys[i + d])
        elif self.can_leave():
            self.win.go("case", case_id=self.case_id)

    def play(self):
        self.band.play()

    def dress_parts(self) -> list[QWidget]:
        """Everything but the pages of the form he isn't on: those are dressed when he turns to them."""
        parts = [w for w in self.findChildren(QWidget, options=Qt.FindDirectChildrenOnly)
                 if w is not self.scroll and not w.isWindow()]
        return [*parts, self.scroll.verticalScrollBar(), self.scroll.horizontalScrollBar(),
                *(s for k, s in getattr(self, "sections", {}).items() if k == self.page_key)]

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit_grids()

    def _fit_grids(self):
        self.layout().activate()
        room = self.scroll.viewport().width() - 14
        if getattr(self, "sketch", None) is not None:
            self.sketch.setVisible(self.height() >= theme.px(560))      # on a short screen the boxes come first
        for g in getattr(self, "grids", []):
            g.set_room(room)
        if getattr(self, "links", None) is not None:
            self.links.setDirection(QHBoxLayout.LeftToRight if room >= theme.px(640) else QHBoxLayout.TopToBottom)

    def restyled(self):
        """The colours or the text size changed while the form is open: redraw the marks and the figures."""
        self._fit_grids()
        self.recalc()

    def _mark_pages(self, data: dict, result: dict):
        """✓ filled in, ! a field the checks ask for is empty, ○ nothing typed yet."""
        need = fields.required_names(data, result)
        for r in range(self.nav.count()):
            item = self.nav.item(r)
            sec = self.sections[item.data(Qt.UserRole)]
            shown = [n for n in sec.names if not getattr(self.fields[n], "rule_hidden", False)]
            filled = any(data.get(n) not in (None, "", []) and not self.fields[n].is_default() for n in shown)
            missing = [n for n in shown if n in need and data.get(n) in (None, "")]
            if not filled:
                mark, tip = "○", "Not started"
            elif missing:
                mark, tip = "!", "Still needed: " + ", ".join(self.view.label(n) for n in missing)
            else:
                mark, tip = "✓", "Filled in"
            item.setText(sec.title)
            item.setIcon(_mark_icon(mark))
            item.setToolTip(tip)

    def set_dirty(self, dirty: bool):
        self.dirty = dirty
        self.unsaved.setVisible(dirty)

    def collect(self) -> dict:
        """The record as the form now stands. Answers in fields this format hides are kept as saved."""
        values = {n: w.value() for n, w in self.fields.items()}
        lists, shown = {}, set(self.fields) | {"report_base"}
        if self.sheds:
            lists.update({**self.sheds.columns("shed_"), **self.shedx.columns("shedx_")})
            shown |= {"shed_items", "shed_excluded"}
        for tname, rt in self.tables.items():
            lists.update(rt.columns(tname + "__"))
            shown.add(tname)
        tech = {}
        if self.tech:
            shown.add("tech")
            for r, (key, _, _) in enumerate(fields.TECH_ROWS):
                for c, (col, _) in enumerate(fields.TECH_COLS):
                    text = self.tech.item(r, c + 1).text()
                    if text.strip():
                        tech[f"tech__{key}__{col}"] = text
        data = services.collect(values, lists, tech, self.view)
        kept = {k: v for k, v in self.stored.items() if k not in shown and k not in data}
        return {**kept, **data}

    def recalc(self):
        """Work the values out from what is on the form now, without saving."""
        data = self.collect()
        with SessionLocal() as db:
            case = db.get(Case, self.case_id)
            if case is None:
                return
            result = fields.compute(data, get_settings(db), case.report_date)
            kinds = {d.kind for d in case.documents}
            self.file_name.setText(services.file_name(case, data))
            comps = services.comparables(db, case.property)
            comp_html = "".join(
                f"<p><a href='{p.case.id}'>#{p.case.ref_no}</a> {p.property_type}{', ' + p.building if p.building else ''}"
                f"{' · %.0f sq. m.' % p.area_sqm if p.area_sqm else ''}<br><span style='font-size:{9.5 * theme.px(100) / 100:.1f}pt'>"
                f"{(p.case.report_date or p.case.allotment_date).strftime('%d-%m-%Y') if (p.case.report_date or p.case.allotment_date) else ''}"
                f"{' · %.1f km' % km if km is not None and km < 99 else ''}</span>"
                f" &nbsp;<b>{fields.inr(p.rate_sqm)}/sq. m.{' land' if p.method == fields.LB else ''}</b></p>"
                for p, km in comps)
        self.comps_text.setText(comp_html or "None yet. Past cases by the same method within 1 km (or in the same area "
                                             "or TP scheme) appear here once they have values.")
        if self.sketch is not None:
            self.sketch.set_property(data, result)
        for name, w in self.fields.items():
            w.set_placeholder(result["placeholders"].get(name, ""))
            if w.f.control == "segmented":
                w.set_placeholder(result["suggested"].get(name, ""))
        for name, (note, f) in self.docs_notes.items():
            note.setText(f"✓ {f.needs_doc} attached" if f.needs_doc in kinds else
                         f"Form 170 asks for this document: <b>{f.needs_doc}</b>. <a href='upload'>Upload it</a>")
        tech_defaults = result.get("tech_defaults") or {}
        if self.tech:
            self.tech.blockSignals(True)          # tooltips are not edits
        for r, (key, _, _) in enumerate(fields.TECH_ROWS if self.tech else []):
            item = self.tech.item(r, 1)
            item.setToolTip(f"From the Building section: {tech_defaults[key]}" if key in tech_defaults else "")
            if not item.text() and key in tech_defaults:
                item.setData(Qt.ToolTipRole, f"Used unless typed over: {tech_defaults[key]}")
        if self.tech:
            self.tech.blockSignals(False)
        if self.maps_btn:
            self.maps_btn.setVisible(bool(result.get("coords")))
        self._coords = result.get("coords")
        self._show_map()
        self._show_values(result)
        self.checks.show_checks(fields.checks(data, result, kinds, self.view), result.get("notes", []))
        self._mark_pages(data, result)

    def _show_values(self, r: dict):
        inr = fields.inr
        self.values.sub.setText(r["method"])
        self.mv.setText(inr(r.get("market_value")) or "—")
        self.mv_words.setText(fields.in_words(r.get("market_value")) if r.get("market_value") else "")
        rows = []
        if r.get("floor"):
            rows.append(("Floor", r["floor"]))
        if "age" in r:
            rows.append(("Age / balance life", f"{r['age']} / {r['balance_life']} of {r['total_life']} yrs"))
        if r.get("area_sqm"):
            rows.append(("Construction area", f"{r['area_sqm']:.2f} sq. m."))
        if r["method"] == fields.LB:
            rows += [("A · Land", inr(r.get("land_value"))),
                     ("B · Building", inr(r.get("building_value")),
                      f"{inr(r.get('replacement_cost'))} less {r['dep_pct']:g}%" if "dep_pct" in r else ""),
                     ("C · Interiors", inr(r.get("part_c"))), ("Total", inr(r.get("total_value")))]
        else:
            rows.append(("Composite value", inr(r.get("composite_value"))))
            if r.get("furniture"):
                rows.append(("Furniture etc.", inr(r["furniture"])))
            if "total_value" in (r.get("own_steps") or []):
                rows.append(("Total", inr(r.get("total_value"))))
        rows += [(f"Realisable {r['realisable_pct']:g}%" if r.get("realisable_pct") else "Realisable", inr(r.get("realisable_value"))),
                 (f"Distress {r['distress_pct']:g}%" if r.get("distress_pct") else "Distress", inr(r.get("distress_value"))),
                 ("Insurance", inr(r.get("insurance_value"))), ("Jantri", inr(r.get("jantri_value")))]
        if r.get("rate_from"):
            rows.append(("Rate range", f"{inr(r['rate_from'])} – {inr(r['rate_to'])}"))
        yours = set(r.get("own_steps") or [])
        names = {"A · Land": "land_value", "B · Building": "building_value", "Total": "total_value",
                 "Composite value": "composite_value", "Insurance": "insurance_value", "Jantri": "jantri_value"}
        rows = [(n, v, "your formula") if names.get(n, "") in yours or (n.split()[0] == "Realisable" and "realisable_value" in yours)
                or (n.split()[0] == "Distress" and "distress_value" in yours) else (n, v, *more) for n, v, *more in rows]
        for _, title, v, kind in r.get("own_values") or []:
            rows.append((title, (inr(v) if kind == "money" else fields.plain_value(v)) if v is not None else "—"))
        self.ledger.set_rows(rows)
        if self.shed_value is None:
            pass
        elif r.get("shed_building_value") is not None:
            self.shed_value.setText(f"Market value of buildings after {fields._num(r['shed_discount_pct'])}% discounting "
                                    f"factor: {inr(r['shed_building_value'])}")
        else:
            self.shed_value.setText("Enter the discounting factor above to get the market value of the buildings."
                                    if r.get("shed_items") else "")
        self.f170.setVisible(bool(r.get("f170")))
        if r.get("f170"):
            sch = r.get("f170_schedules") or []
            self.f170.sub.setText(" · ".join(sch) or "no schedule chosen")
            f = [("Assessee", r.get("assessee_name") or "—")]
            if r.get("co_owner_share_total") is not None:
                f.append(("Co-owners' shares", f"{fields._num(r['co_owner_share_total'])}%"))
            if "IP" in sch:
                f += [("IP · type, area, class", ", ".join(r.get(k) or "—" for k in ("ip_asset_type", "ip_area_kind",
                                                                                     "ip_locality_class"))),
                      ("IP · land area", f"{r['ip_land_area_sqm']:.2f} sq. m." if r.get("ip_land_area_sqm") else "—"),
                      ("IP · rate adopted", inr(r.get("ip_land_rate"))), ("IP · market value", inr(r.get("market_value")))]
            if "AL" in sch:
                f += [("AL · area", f"{fields._num(r['al_area_acre'])} acres" if r.get("al_area_acre") else "—"),
                      ("AL · value", inr(r.get("al_value")))]
            if "MP" in sch:
                f.append(("MP · value", inr(r.get("mp_value"))))
            self.f170_ledger.set_rows(f)

    # ---------------------------------------------------------------- saving and leaving
    def save(self, quiet: bool = False):
        if self.case_id is None:
            return
        data = self.collect()
        with SessionLocal() as db:
            case = db.get(Case, self.case_id)
            services.save_property(db, case, data)
        self.stored = dict(data)
        self.set_dirty(False)
        if not quiet:
            self.win.flash("Property details saved.")
        self.recalc()

    def can_leave(self) -> bool:
        if not self.dirty:
            return True
        answer = QMessageBox.question(self, "Unsaved changes", "Save the property details before leaving?",
                                      QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if answer == QMessageBox.Cancel:
            return False
        if answer == QMessageBox.Save:
            self.save(quiet=True)
        self.set_dirty(False)
        return True

    def _upload(self, kind: str):
        """A document the form asks for: chosen here, without leaving the form."""
        self.docs.load(self.case_id)
        self.docs.add(kind)

    def _show_map(self):
        """The map under Google location, only while its page is open: nothing is sent to Google otherwise."""
        if self.map is None or self.page_key != "location":
            return
        text = self.fields["maps_url"].value() if "maps_url" in self.fields else ""
        coords = self._coords
        if self.location_typed and maps.is_short(text):
            coords = None                       # a new short link: the coordinates are still the old place's
        self.map.ask(text, coords)

    def _place_found(self, text: str, lat: float, lng: float):
        """A short link was followed. Fill the coordinates in if he has just typed it, not on merely opening a case."""
        if self.location_typed and {"maps_url", "latitude", "longitude"} <= set(self.fields) \
                and self.fields["maps_url"].value().strip() == text:
            self.location_typed = False
            self.fields["latitude"].set_value(lat)
            self.fields["longitude"].set_value(lng)

    def _open_maps(self):
        if self._coords:
            webbrowser.open(f"https://www.google.com/maps?q={self._coords[0]},{self._coords[1]}")

