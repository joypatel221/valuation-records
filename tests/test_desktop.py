"""The Windows program: the shared rules in services.py, and its windows driven without a screen."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app import fields, services, vault  # noqa: E402
from app.db import Bank, Branch, Case, Document, SessionLocal  # noqa: E402

from .conftest import FLAT, PASSWORD, _reset  # noqa: E402



@pytest.fixture(autouse=True)
def no_background_backup(monkeypatch):
    monkeypatch.setattr(services, "maybe_backup", lambda key: None)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def key():
    _reset()
    services._failures.clear()
    k, _ = services.setup("Test Practice", "Tester", 904, PASSWORD, PASSWORD)
    with SessionLocal() as db:
        bank = Bank(name="State Bank of India", short="SBI")
        db.add(bank)
        db.flush()
        db.add(Branch(bank_id=bank.id, name="Bopal", city="Ahmedabad"))
        db.commit()
        for name in fields.STANDARD_FORMATS:
            services.add_format(db, name, name)
    return k


def _case(data=None) -> int:
    with SessionLocal() as db:
        branch = db.query(Branch).first()
        case = services.create_case(db, branch_id=branch.id, clients=[("Ramesh Shah", "98250", "Owner")])
        if data:
            services.save_property(db, case, services.collect(dict(data), {}, {}))
        return case.id


# ---------------------------------------------------------------- services

def test_setup_unlock_and_recover():
    _reset()
    services._failures.clear()
    key, recovery = services.setup("P", "V", 904, PASSWORD, PASSWORD)
    with pytest.raises(services.Problem):
        services.setup("P", "V", 1, PASSWORD, PASSWORD)          # only once
    assert services.unlock(PASSWORD) == key
    with pytest.raises(services.Problem, match="Wrong password"):
        services.unlock("not the password")
    assert services.recover(recovery, "a-brand-new-password") == key
    assert vault.unlock("a-brand-new-password") == key


def test_unlock_is_rate_limited(key):
    for _ in range(8):
        with pytest.raises(services.Problem):
            services.unlock("wrong password!")
    with pytest.raises(services.Problem, match="Too many"):
        services.unlock(PASSWORD)


def test_create_case_adds_a_new_branch_and_needs_a_client(key):
    with SessionLocal() as db:
        with pytest.raises(services.Problem, match="client"):
            services.create_case(db, branch_id=None, clients=[("", "", "Owner")])
        case = services.create_case(db, branch_id=None, new_bank="sbi", new_branch="Gota",
                                    clients=[("Asha Patel", "", "Owner")])
        assert case.ref_no == 904 and case.branch.bank.short == "SBI" and case.branch.name == "Gota"
        assert case.property.data["area_unit"] == "sq. m."


def test_save_property_search_and_document(key, tmp_path):
    case_id = _case(FLAT)
    with SessionLocal() as db:
        case = db.get(Case, case_id)
        assert case.property.market_value == 6500000
        assert [c.id for c in services.search(db, "Sun Orchid")] == [case_id]
        assert [c.id for c in services.search(db, "98250")] == [case_id]
        f = tmp_path / "deed.pdf"
        f.write_bytes(b"%PDF-1.4\n% test\n")
        doc = services.add_document(db, case, f, "Sale deed", key)
        bad = tmp_path / "virus.exe"
        bad.write_bytes(b"MZ....")
        with pytest.raises(services.Problem):
            services.add_document(db, case, bad, "Other", key)
        from app import storage
        assert storage.load(doc.stored_name, key).startswith(b"%PDF")
        with pytest.raises(services.Problem, match="reference number"):
            services.delete_case(db, case, "1")
        services.delete_case(db, case, str(case.ref_no))
        assert db.get(Case, case_id) is None


def test_collect_reads_tables_and_tech():
    data = services.collect({"report_format": fields.F170, "f170_mp": "Yes"},
                            {"machines__desc": ["Boiler", ""], "machines__value": ["450000", ""],
                             "shed_desc": ["Main shed"], "shed_area": ["100"], "shed_rate": ["5000"], "shed_lump": [""]},
                            {"tech__floors__main": "G+1"})
    assert [(m["desc"], m["value"]) for m in data["machines"]] == [("Boiler", 450000)]
    assert data["shed_items"][0]["area"] == 100
    assert data["tech"] == {"floors": {"main": "G+1"}}


# ---------------------------------------------------------------- controls

def test_controls_give_the_saved_values(qapp):
    from app.desktop.widgets import Field
    toggle = Field(fields.ALL_FIELDS["ip_covenant"])
    assert toggle.value() == "No"
    toggle.input.click()
    assert toggle.value() == "Yes"
    seg = Field(fields.ALL_FIELDS["report_type"])
    seg.set_value("L&B")
    assert seg.value() == "L&B" and seg.input.buttons["L&B"].text() == "L&&B"
    seg.input.buttons["L&B"].click()                    # clicking the chosen one again clears it
    assert seg.value() == ""
    date = Field(fields.ALL_FIELDS["valuation_date"])
    assert date.value() == ""
    date.set_value("2026-04-01")
    assert date.value() == "2026-04-01"


# ---------------------------------------------------------------- windows

def test_property_screen_saves_and_hides_sections(qapp, key):
    from app.desktop.window import MainWindow
    case_id = _case({**FLAT, "report_format": fields.F170})
    win = MainWindow()
    win.unlocked(key)
    win.go("property", case_id=case_id)
    p = win.screens["property"]
    shown = lambda: [p.nav.item(i).data(0x0100) for i in range(p.nav.count()) if not p.nav.item(i).isHidden()]
    assert "f170_ip" in shown() and "f170_mp" not in shown()
    p.fields["f170_mp"].input.click()
    p.fields["ip_covenant"].input.click()
    assert p.dirty and "f170_mp" in shown()
    p.go_page("f170_ip")                               # another page: what was typed is saved first
    assert not p.dirty and p.docs_notes["ip_covenant"][0].isVisibleTo(p)
    with SessionLocal() as db:
        d = db.get(Case, case_id).property.data
        assert d["f170_mp"] == "Yes" and d["ip_covenant"] == "Yes"
    p.fields["report_format"].input.buttons["SBI"].click()
    qapp.processEvents()                               # the form is laid out again for the new format
    assert "f170" not in shown()
    # locking saves what was typed
    win.lock()
    with SessionLocal() as db:
        assert db.get(Case, case_id).property.data["report_format"] == "SBI"
    assert win.key is None and not win.topbar.isVisibleTo(win)


def test_every_screen_opens(qapp, key):
    from app.desktop.window import NAV, MainWindow
    case_id = _case(FLAT)
    win = MainWindow()
    win.unlocked(key)
    for name, _ in NAV:
        win.go(name)
        assert win.current == name
    win.go("case", case_id=case_id)
    assert "Ramesh Shah" in win.screens["case"].h1.text()
    win.go("cases", q="Sun Orchid")
    assert win.screens["cases"].table.rowCount() == 1


# ---------------------------------------------------------------- report formats

def test_formats_can_be_added_and_copies_follow_their_base(key):
    with SessionLocal() as db:
        names = [f.name for f in services.formats(db)]
        assert names == list(fields.STANDARD_FORMATS)
        f170 = next(f for f in services.formats(db) if f.name == fields.F170)
        copy = services.copy_format(db, f170, "Form 170 (2027)")
        with pytest.raises(services.Problem, match="already"):
            services.copy_format(db, f170, "form 170 (2027)")
        assert copy.base == fields.F170
        view = services.view_for(db, "Form 170 (2027)")
    data = services.collect({**FLAT, "report_format": "Form 170 (2027)", "f170_ip": "Yes"}, {}, {}, view)
    assert data["report_base"] == fields.F170
    result = fields.compute(data, {}, None)
    assert result.get("f170") and "IP" in result["f170_schedules"]      # the Form 170 rules still apply
    assert any("Form 170" in m for _, m in fields.checks(data, result, set(), view))


def test_layout_renames_hides_adds_and_survives_new_fields():
    v = fields.FormatView("SBI", "SBI")
    x = v.add_field("report", "Loan account no.", "text")
    y = v.add_field("report", "Inspected with", "select", ["Owner", "Bank officer"])
    sec = v.add_section("Bank's extra questions")
    v.move_to(y, sec)
    v.entry("owner_name")[1]["label"] = "Name of the owner"
    v.entry("village")[1]["hidden"] = True
    v.section("boundaries")["hidden"] = True
    v.move("location", -1)
    layout = v.to_layout()
    # a field the program adds later, missing from the saved layout, still appears in its place
    layout["sections"][0]["fields"] = [e for e in layout["sections"][0]["fields"] if e["name"] != "valuation_date"]
    w = fields.FormatView("SBI", "SBI", layout)
    keys = [k for k, _, _ in w.visible_sections()]
    assert "boundaries" not in keys and keys[-1] == sec and keys.index("location") < keys.index("f170")
    report = dict((k, fs) for k, _, fs in w.visible_sections())["report"]
    names = [f.name for f in report]
    assert "valuation_date" in names and names.index("valuation_date") == names.index("firm") + 1
    assert x in names and w.label("owner_name") == "Name of the owner"
    assert {"village", "north_doc"} <= w.hidden
    assert w.known[y].options == ["Owner", "Bank officer"]
    # standard fields can only be hidden; the format field is always shown
    with pytest.raises(ValueError):
        w.remove("boundaries")
    w.entry("report_format")[1]["hidden"] = True
    assert "report_format" not in fields.FormatView("SBI", "SBI", w.to_layout()).hidden


def test_hidden_fields_are_not_asked_for_and_checks_use_the_new_names():
    data = services.collect({**FLAT, "village": "", "owner_name": ""}, {}, {})
    result = fields.compute(data, {}, None)
    plain = " ".join(m for _, m in fields.checks(data, result))
    assert "Village" in plain or "Mouje" in plain
    v = fields.FormatView("SBI", "SBI")
    v.entry("village")[1]["hidden"] = True
    v.entry("owner_name")[1]["label"] = "Name of the owner"
    shown = " ".join(m for _, m in fields.checks(data, result, None, v))
    assert fields.ALL_FIELDS["village"].label not in shown and "Name of the owner" in shown


def test_every_part_of_a_screen_follows_a_change_of_colours(qapp, key):
    from PySide6.QtWidgets import QWidget
    from app.desktop import theme
    from app.desktop.window import MainWindow
    theme.apply(qapp, "light")
    win = MainWindow()
    win.show()
    win.unlocked(key)
    theme.apply(qapp, "dark")
    win.go("cases")                                 # not opened before the change
    screen = win.screens["cases"]
    assert screen.styleSheet() and not [w for w in screen.findChildren(QWidget) if w.styleSheet()]
    win.close()


def test_rename_moves_cases_and_delete_needs_none(key):
    case_id = _case({**FLAT, "report_format": "SBI"})
    with SessionLocal() as db:
        sbi = next(f for f in services.formats(db) if f.name == "SBI")
        with pytest.raises(services.Problem, match="1 case uses"):
            services.delete_format(db, sbi)
        copy = services.copy_format(db, sbi, "SBI 2027")
        case = db.get(Case, case_id)
        services.save_property(db, case, {**case.property.data, "report_format": "SBI 2027"})
        assert services.rename_format(db, copy, "SBI (2027)") == 1
        assert db.get(Case, case_id).property.data["report_format"] == "SBI (2027)"
        with pytest.raises(services.Problem, match="1 case uses"):
            services.delete_format(db, copy)


def test_property_form_follows_the_format_and_keeps_hidden_answers(qapp, key):
    from app.desktop.window import MainWindow
    case_id = _case({**FLAT, "report_format": "SBI", "account_name": "M/s. Bhatt Traders"})
    with SessionLocal() as db:
        sbi = next(f for f in services.formats(db) if f.name == "SBI")
        copy = services.copy_format(db, sbi, "SBI 2027")
        v = services.view_of(db, copy)
        x = v.add_field("report", "Loan account no.", "text")
        v.entry("account_name")[1]["hidden"] = True
        v.entry("owner_name")[1]["label"] = "Name of the owner"
        services.save_format(db, copy, v)
    win = MainWindow()
    win.unlocked(key)
    win.go("property", case_id=case_id)
    p = win.screens["property"]
    assert x not in p.fields and "account_name" in p.fields
    p.fields["report_format"].set_value("SBI 2027")
    p._changed("report_format")
    qapp.processEvents()
    assert x in p.fields and "account_name" not in p.fields
    assert p.fields["owner_name"].f.label == "Name of the owner"
    assert p.fields["owner_name"].value() == FLAT["owner_name"]          # typed answers carried over
    p.fields[x].set_value("SBIN00012345")
    p.save(quiet=True)
    with SessionLocal() as db:
        d = db.get(Case, case_id).property.data
    assert d[x] == "SBIN00012345" and d["report_base"] == "SBI"
    assert d["account_name"] == "M/s. Bhatt Traders"                    # hidden, not deleted


def test_formats_screen_edits_and_saves(qapp, key):
    from app.desktop.window import MainWindow
    win = MainWindow()
    win.unlocked(key)
    win.go("formats")
    f = win.screens["formats"]
    assert f.list.count() == 4 and f.view.name == "CBI,UBI"
    sec = f.view.add_section("Bank's extra questions")
    f.view.add_field(sec, "Branch code", "number")
    f._fill_tree(keep=sec)
    f.set_dirty(True)
    f.save(quiet=True)
    with SessionLocal() as db:
        view = services.view_for(db, "CBI,UBI")
    titles = [t for _, t, _ in view.visible_sections()]
    assert titles[-1] == "Bank's extra questions"
    assert [fd.label for k, _, fds in view.visible_sections() if k == sec for fd in fds] == ["Branch code"]


# ---------------------------------------------------------------- the paged form and the case page

def test_property_form_is_paged_and_marks_its_pages(qapp, key):
    from app.desktop.window import MainWindow
    case_id = _case({"report_format": "SBI", "owner_name": "Mr. A"})
    win = MainWindow()
    win.unlocked(key)
    win.go("property", case_id=case_id)
    p = win.screens["property"]
    keys = p._page_keys()
    assert p.page_key == keys[0] and p.progress.text() == f"Page 1 of {len(keys)}"
    visible = [k for k, sec in p.sections.items() if sec.isVisibleTo(p)]
    assert visible == [keys[0]]                                   # one page at a time
    assert p.next_btn.text() == "Next: Property && location  →"
    p.step(1)
    assert p.page_key == keys[1]
    p.fields["address1"].set_value("Sun Orchid")
    assert p.dirty
    p.step(1)                                                     # moving on saves
    assert not p.dirty
    with SessionLocal() as db:
        assert db.get(Case, case_id).property.data["address1"] == "Sun Orchid"
    marks = {p.nav.item(i).data(0x0100): p.nav.item(i).toolTip() for i in range(p.nav.count())}
    assert marks["location"].startswith("Still needed") and marks["documents"] == "Not started"
    win.go("cases")
    win.go("property", case_id=case_id)
    assert p.page_key == keys[2]                                  # back where he left off
    for _ in keys:
        p.step(1)
    assert win.current == "case"                                  # past the last page: back to the case


def test_case_page_says_what_comes_next(qapp, key, tmp_path):
    from app.desktop.window import MainWindow
    from .photo_helpers import jpeg
    case_id = _case(FLAT)
    win = MainWindow()
    win.unlocked(key)
    win.go("case", case_id=case_id)
    c = win.screens["case"]
    assert c.next_text.text() == "Add the site photos." and c.next_action == "add:photos"
    assert c.folds["photos"].is_open() and not c.folds["report"].is_open()
    photo = tmp_path / "front.jpg"
    photo.write_bytes(jpeg(800, 600))
    with SessionLocal() as db:
        services.add_photos(db, db.get(Case, case_id), [photo], key)
        db.get(Case, case_id).status = "draft"
        db.add(Document(case_id=case_id, kind="Valuation report", filename="r.docx", content_type="x", size=1,
                        sha256="0", stored_name="none-r"))
        db.commit()
    c.load()
    assert c.next_action == "status:sent" and c.next_btn.text() == "Mark as sent"
    c._do_next()
    with SessionLocal() as db:
        case = db.get(Case, case_id)
        assert case.status == "sent" and case.report_date is not None
    assert c.next_action == "status:invoiced"
    win.close()


def test_next_step_follows_the_work():
    from types import SimpleNamespace
    case = SimpleNamespace(status="allotted", branch_id=None, clients=[])
    assert services.next_step(case, {}, 0, 0, 0)[0] == "case"
    case.branch_id, case.clients = 1, ["x"]
    assert services.next_step(case, {}, 0, 0, 0)[0] == "property"
    data = {"owner_name": "A"}
    assert services.next_step(case, data, 0, 0, 0)[0] == "photos"
    assert services.next_step(case, data, 2, 3, 0)[1].startswith("Put right 2 things")
    assert services.next_step(case, data, 0, 3, 0)[0] == "report"
    assert services.next_step(case, data, 0, 3, 1, True)[0] == "report"      # the Word file isn't final yet
    assert services.next_step(case, data, 0, 3, 1)[0] == "send"
    case.status = "paid"
    assert services.next_step(case, data, 0, 3, 1)[0] == "done"


def test_top_bar_has_an_icon_for_every_screen(qapp, key):
    from app.desktop import icons
    from app.desktop.window import NAV, MainWindow
    win = MainWindow()
    win.unlocked(key)
    for name, _ in NAV:
        assert not win.nav[name].icon().isNull()
    for name in icons.DRAW:
        assert not icons.pixmap(name).isNull()
    before = win.prefs.value("theme", "auto")
    win.cycle_theme()                                  # icons are redrawn in the new colours
    assert not win.theme_btn.icon().isNull()
    win.prefs.setValue("theme", before)


@pytest.fixture
def look(qapp):
    """Put the colours and the text size back afterwards: they are the real program's own preferences."""
    from PySide6.QtCore import QSettings
    from app.desktop import theme
    prefs = QSettings("Valuation Records", "Valuation Records")
    before = {k: prefs.value(k) for k in ("theme", "text_size")}
    theme.apply(qapp, "light", "100")
    prefs.setValue("theme", "light")
    prefs.setValue("text_size", "100")
    prefs.sync()
    yield theme
    for k, v in before.items():
        prefs.remove(k) if v is None else prefs.setValue(k, v)
    theme.apply(qapp, "light", "100")


def test_colours_change_only_what_is_on_screen(qapp, key, look):
    from app.desktop.window import MainWindow
    win = MainWindow()
    win.unlocked(key)
    win.go("cases")
    win.go("dashboard")
    old = win.screens["cases"].styleSheet()
    assert old and win.screens["dashboard"].styleSheet() == old and not qapp.styleSheet()
    win.cycle_theme()                                  # light to dark
    assert look.colors() is look.DARK
    assert win.screens["dashboard"].styleSheet() != old and win.topbar.styleSheet() != old
    assert win.screens["cases"].styleSheet() == old    # not on screen, so left until it is opened
    win.go("cases")
    assert win.screens["cases"].styleSheet() == win.screens["dashboard"].styleSheet()
    win.lock()
    assert win.lock_screen.styleSheet() == win.topbar.styleSheet()


def test_text_size_is_chosen_in_settings_and_remembered(qapp, key, look):
    from app.desktop.window import MainWindow
    win = MainWindow()
    win.unlocked(key)
    win.go("settings")
    s = win.screens["settings"]
    assert s.text_size.value() == "Normal"
    bar, font = win.topbar.height(), qapp.font().pointSizeF()
    s.text_size.buttons["Extra large"].click()
    assert win.text_size() == "150" and s.text_size.value() == "Extra large"
    assert qapp.font().pointSizeF() == pytest.approx(font * 1.5)
    assert win.topbar.maximumHeight() == 90 and bar != 90
    s.text_size.buttons["Extra large"].click()         # clicking the chosen one again changes nothing
    assert win.text_size() == "150" and s.text_size.value() == "Extra large"
    assert MainWindow().text_size() == "150"
    win.prefs.setValue("text_size", "nonsense")
    assert win.text_size() == look.DEFAULT_TEXT


def test_text_is_large_until_he_chooses(qapp, look):
    assert look.DEFAULT_TEXT == "130" and dict(look.TEXT_SIZES)["130"] == "Large"


def test_dialogs_get_the_look_as_they_open(qapp, look):
    from PySide6.QtWidgets import QMessageBox
    box = QMessageBox(QMessageBox.Information, "t", "words")
    box.show()
    qapp.processEvents()
    first = box.styleSheet()
    box.close()
    assert first
    look.apply(qapp, "dark")
    box.show()
    qapp.processEvents()
    assert box.styleSheet() and box.styleSheet() != first
    box.close()


def test_form_uses_two_columns_where_there_is_little_room(qapp, look):
    from app.desktop.widgets import Field, Grid
    g = Grid()
    ws = [Field(fields.F(f"x{i}", f"X{i}")) for i in range(4)]
    for w in ws:
        g.add(w, "s")
    g.set_room(400)
    assert [g.grid.getItemPosition(g.grid.indexOf(w))[:2] for w in ws] == [(0, 0), (0, 1), (1, 0), (1, 1)]
    g.set_room(900)
    assert [g.grid.getItemPosition(g.grid.indexOf(w))[:2] for w in ws] == [(0, 0), (0, 1), (0, 2), (0, 3)]


# ---------------------------------------------------------------- the lock screen

def test_lock_screen_shows_the_practice_and_leaves_no_password_behind(qapp, key):
    from PySide6.QtWidgets import QLineEdit
    from app.desktop.window import MainWindow
    win = MainWindow()
    win.resize(1400, 850)
    win.show()
    win.lock()
    lock = win.lock_screen
    assert lock.sheet.practice == "Test Practice" and not lock.sheet.isHidden()
    lock.password.setText("not the password")
    lock.unlock()
    assert lock.error.text() and not lock.error.isHidden() and win.key is None
    lock.show_btn.click()
    assert lock.password.echoMode() == QLineEdit.Normal
    lock.password.setText(PASSWORD)
    lock.unlock()
    assert win.key == key and not lock.password.text()
    assert not lock.sheet.clock.isActive()                 # nothing keeps running behind the records
    win.lock()
    assert lock.password.echoMode() == QLineEdit.Password and lock.error.isHidden()
    win.close()


def test_lock_screen_draws_at_any_size_and_gives_way_when_narrow(qapp, key):
    from app.desktop.lock import LockScreen
    lock = LockScreen(None)
    lock.load()
    lock.resize(1500, 900)
    lock.show()
    for done in (0.0, 0.3, 0.7, 1.0):                      # every stage of drawing itself
        lock.sheet.done = done
        assert not lock.sheet.grab().isNull()
    lock.resize(lock.side.width() + 40, 700)
    qapp.processEvents()
    assert lock.sheet.isHidden() and not lock.password.isHidden()
    lock.close()


# ---------------------------------------------------------------- the drawings on the other screens

@pytest.fixture
def still(monkeypatch):
    """No movement: each drawing is finished at once."""
    monkeypatch.setattr("app.desktop.drawings.moving", lambda: False)
    monkeypatch.setattr("app.desktop.window.moving", lambda: False)


def test_the_dashboards_plan_has_a_plot_for_each_case_and_opens_it(qapp, key, still):
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from app.desktop.window import MainWindow
    first, second = _case(FLAT), _case()
    with SessionLocal() as db:
        services.set_status(db, db.get(Case, first), "paid")
    win = MainWindow()
    win.resize(1900, 1000)
    win.show()
    win.unlocked(key)
    d = win.screens["dashboard"]
    kinds = {c["id"]: c["kind"] for _, c in d.plan.given}
    assert kinds == {first: "done", second: "open"}
    assert d.need.text() == "1 case to work on." and d.carry_id == second
    plot = next(r for r, c in d.plan.given if c["id"] == second)
    at = d.plan._at(plot.center())
    d.plan.mouseMoveEvent(QMouseEvent(QEvent.MouseMove, at, at, Qt.NoButton, Qt.NoButton, Qt.NoModifier))
    assert d.plan.over["id"] == second and any("Ramesh Shah" in line for line in d.plan.over["lines"])
    assert not d.plan.grab().isNull()                       # with the note beside the plot
    d.plan.mousePressEvent(QMouseEvent(QEvent.MouseButtonPress, at, at, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
    assert win.current == "case" and win.screens["case"].case_id == second
    d.plan.mouseMoveEvent(QMouseEvent(QEvent.MouseMove, QPointF(1, 1), QPointF(1, 1), Qt.NoButton, Qt.NoButton,
                                      Qt.NoModifier))
    assert d.plan.over is None
    win.close()


def test_an_empty_plan_says_so(qapp, key, still):
    from app.desktop.window import MainWindow
    win = MainWindow()
    win.show()
    win.unlocked(key)
    d = win.screens["dashboard"]
    assert "empty" in d.need.text() and d.carry.isHidden() and d.key.isHidden() and not d.plan.given
    win.close()


def test_the_sketch_follows_the_form(qapp, key, still):
    from app.desktop.window import MainWindow
    win = MainWindow()
    win.resize(1500, 950)
    win.show()
    win.unlocked(key)
    win.go("property", case_id=_case(FLAT))
    p = win.screens["property"]
    p.go_page("boundaries")
    p.fields["north_doc"].set_value("18 mt. T.P. road")
    p.recalc()
    assert p.sketch.sides["north"] == "18 mt. T.P. road" and p.sketch.kind == "unit"
    assert "not to scale" in p.sketch.caption
    p.save(quiet=True)
    win.go("case", case_id=p.case_id)
    assert win.screens["case"].sketch.sides["north"] == "18 mt. T.P. road"
    win.close()


@pytest.mark.parametrize("data, result, kind, name", [
    ({}, {}, "none", ""),
    ({"unit_no": "Flat no.- D-604", "area_doc": 115.6}, {"method": "Composite"}, "unit", "D-604"),
    ({"fp_no": "F.P. no.- 27", "land_area_doc": 420.0}, {"method": "L&B"}, "plot", "F.P. 27"),
    ({"property_type": "Factory", "north_site": "Road"}, {"method": "L&B", "industrial": True}, "sheds", "Factory"),
])
def test_what_the_sketch_draws(qapp, data, result, kind, name):
    from app.desktop.drawings import PlotSketch
    s = PlotSketch(ground=True)
    s.set_property(data, result)
    assert (s.kind, s.name) == (kind, name)
    for size in ((400, 236), (120, 90)):
        s.resize(*size)
        for done in (0.0, 0.5, 1.0):
            s.done = done
            assert not s.grab().isNull()


def test_the_stage_line_draws_every_status(qapp):
    from app.db import STATUSES
    from app.desktop.drawings import StageLine
    s = StageLine()
    for width in (900, 260):
        s.resize(width, 60)
        for at, (status, _) in enumerate(STATUSES):
            s.set_status(status)
            assert s.cancelled == (status == "cancelled") and (s.cancelled or s.at == at)
            assert not s.grab().isNull()


def test_drawings_play_once_and_come_to_rest(qapp, key):
    from PySide6.QtTest import QTest
    from app.desktop import drawings
    from app.desktop.window import MainWindow
    win = MainWindow()
    win.show()
    win.lock_screen.password.setText(PASSWORD)
    win.lock_screen.unlock()
    QTest.qWait(1500)
    d = win.screens["dashboard"]
    assert d.plan.done == 1.0 and not win.centralWidget().findChildren(drawings.Slide)
    win.go("cases")
    win.go("dashboard")                                     # left half drawn: finished, and nothing still running
    band = win.screens["cases"].band
    assert band.done == 1.0 and band.anim.state() == band.anim.State.Stopped
    win.close()
