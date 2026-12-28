"""The valuer's own formulas: reading them, working them out, and what they may and may not change."""

import json
import os
from datetime import date

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

from app import fields, formulas, reports, services  # noqa: E402
from app.db import Case, ReportFormat, SessionLocal, get_settings  # noqa: E402

from .conftest import FLAT, PASSWORD, _reset  # noqa: E402
from .test_app import INDUSTRIAL, WORKBOOK_CASE, shed_items  # noqa: E402
from .test_desktop import _case, key, no_background_backup, qapp  # noqa: E402,F401

COMPOSITE = {**WORKBOOK_CASE, "report_type": "Composite", "const_rate": 26000.0, "jantri_flat_rate": 12000.0,
             "comp_furniture": 125000.0}


def run(text, **values):
    return formulas.evaluate(formulas.parse(text), values.get)


def using(*items):
    return {"formulas": json.dumps([{"id": str(i), "from": "", **f} for i, f in enumerate(items)])}


@pytest.mark.parametrize("text, answer", [
    ("1 + 2 * 3", 7), ("(1 + 2) * 3", 9), ("-2 ^ 2", -4), ("2 ^ -1", 0.5), ("10 - 4 - 3", 3), ("200 * 5%", 10),
    ("=ROUND(2.5, 0)", 3), ("ROUND(71741600, -5)", 71_700_000), ("ROUNDDOWN(199, -2)", 100), ("ROUNDUP(101, -2)", 200),
    ("IF({a} > 5, 1, 2)", 1), ("if({a} >= 11, 1, 2)", 2), ("IFBLANK({none}, 4)", 4), ("MIN({a}, 3) + MAX(1, 2)", 5),
    ('IF({kind} = "shop", 1, 0)', 1), ('IF({none} = "", 7, 0)', 7), ("IF(AND({a} > 1, NOT({a} > 20)), 1, 0)", 1),
    ("₹100 × 2 ÷ 4", 50), ("YEAR({day})", 2026), ("SUM(1, 2, 3)", 6)])
def test_formulas_are_worked_out_like_a_spreadsheet(text, answer):
    assert run(text, a=10, kind="Shop", day="2026-06-06") == answer


@pytest.mark.parametrize("text, says", [
    ("", "Write the formula"), ("1 +", "stops too soon"), ("(1 + 2", "isn't closed"), ("1 + 2)", "too many"),
    ("1,00,000 * 2", "without commas"), ("land * 2", "curly brackets"), ("{a", "not closed"), ("ROUND(1, 2, 3)", "needs"),
    ("IF(1, 2)", "needs 3"), ("{a} {b}", "missing"), ("__import__('os')", "can't be used"), ("{a}.real", "can't be used"),
    ("(" * 60 + "1" + ")" * 60, "too many brackets")])
def test_a_formula_that_cannot_be_read_says_why(text, says):
    with pytest.raises(formulas.FormulaError, match=says):
        formulas.parse(text)


def test_a_formula_that_cannot_be_worked_out_says_why():
    with pytest.raises(formulas.FormulaError, match="divides by zero"):
        run("1 / {a}", a=0)
    with pytest.raises(formulas.FormulaError, match="is words"):
        run("{a} * 2", a="corner plot")
    with pytest.raises(formulas.FormulaError, match="too large"):
        run("9 ^ 400")
    with pytest.raises(formulas.Blank):
        run("{a} * 2")


@pytest.mark.parametrize("case", [WORKBOOK_CASE, {**WORKBOOK_CASE, "insurance_rate": 21000.0}, COMPOSITE,
                                  {**INDUSTRIAL, "shed_items": shed_items()}])
def test_the_standard_steps_written_as_formulas_give_the_same_figures(case):
    items = [{"target": t, "method": m, "text": x} for (t, m), x in formulas.DEFAULTS.items()]
    assert formulas.problem_with(items, services_names()) == ""
    a, b = fields.compute(case, {}), fields.compute(case, using(*items))
    assert {k: a.get(k) for k in formulas.STEPS} == {k: b.get(k) for k in formulas.STEPS}
    assert not b["own_problems"] and len(b["own_steps"]) >= 7


def services_names():
    return {n: f.label for n, f in fields.ALL_FIELDS.items()}


def test_a_new_parameter_changes_the_value_and_everything_after_it():
    own = {"target": "calc_parking", "label": "Parking", "kind": "money", "text": "{x_spaces} * 250000"}
    total = {"target": "total_value", "method": "lb",
             "text": "{land_value} + {building_value} + {part_c} + IFBLANK({calc_parking}, 0)"}
    r = fields.compute({**WORKBOOK_CASE, "x_spaces": 2.0}, using(own, total))
    assert r["calc_parking"] == 500_000 and r["total_value"] == 72_241_600
    assert (r["market_value"], r["distress_value"]) == (72_200_000, 50_540_000)
    assert fields.compute(WORKBOOK_CASE, using(own, total))["market_value"] == 71_700_000      # no parking entered


def test_formulas_start_on_their_date_and_fit_the_kind_of_case():
    f = {"target": "distress_value", "text": "{market_value} * 60%"}
    before = fields.compute(WORKBOOK_CASE, using({**f, "from": "2026-06-07"}))
    assert before["distress_value"] == 50_190_000                                  # valued the day before
    assert fields.compute(WORKBOOK_CASE, using({**f, "from": "2026-06-06"}))["distress_value"] == 43_020_000
    assert fields.compute(WORKBOOK_CASE, using({**f, "method": "comp"}))["distress_value"] == 50_190_000
    general, special = {**f}, {**f, "method": "lb", "text": "{market_value} / 2"}
    assert fields.compute(WORKBOOK_CASE, using(special, general))["distress_value"] == 35_850_000


def test_a_figure_that_fails_is_left_empty_and_never_skipped_over():
    f = {"target": "building_value", "method": "lb", "text": "{area_doc} * {x_quality}"}
    r = fields.compute(WORKBOOK_CASE, using(f))
    assert "building_value" not in r and "total_value" not in r and "market_value" not in r
    said = [m for lvl, m in fields.own_formula_checks(r)]
    assert len(said) == 1 and "Building value (your formula) is left empty" in said[0]
    skipping = {"target": "total_value", "method": "lb", "text": "{land_value} + IFBLANK({building_value}, 0)"}
    assert "market_value" not in fields.compute(WORKBOOK_CASE, using(f, skipping))
    assert "market_value" not in fields.compute(WORKBOOK_CASE, using({"target": "market_value", "text": "0 - 5"}))


def test_industrial_total_still_waits_for_the_discount():
    data = {**INDUSTRIAL, "shed_items": shed_items(), "shed_discount_pct": None}
    r = fields.compute(data, using({"target": "total_value", "text": formulas.DEFAULTS[("total_value", "ind")]}))
    assert "total_value" not in r and "market_value" not in r


def test_circles_unknown_names_and_later_figures_are_refused():
    def said(*items):
        return formulas.problem_with([{"id": "1", **f} for f in items], services_names())
    a = {"target": "calc_a", "label": "A", "text": "{calc_b} + 1"}
    b = {"target": "calc_b", "label": "B", "text": "{calc_a} + 1"}
    assert "depend on itself" in said(a, b)
    assert "no value called {land_vale}" in said({"target": "total_value", "text": "{land_vale}"})
    assert "worked out before" in said({"target": "land_value", "text": "{market_value} / 2"})
    assert "own result" in said({"target": "market_value", "text": "{market_value} * 2"})
    via = {"target": "calc_a", "label": "A", "text": "{market_value} * 2"}
    assert "worked out before" in said(via, {"target": "land_value", "text": "{calc_a}"})


def test_saving_lists_the_cases_it_changes_and_keeps_names_in_step(key):      # noqa: F811
    case_id = _case({**FLAT, "report_format": "SBI", "valuation_date": "2026-06-06"})
    with SessionLocal() as db:
        items = services.formula_items(db, {"target": "distress_value", "text": "{market_value} * 0.6", "format": "SBI"})
        effects = services.formula_effects(db, items)
        assert [e["id"] for e in effects] == [case_id] and effects[0]["changes"][0][0] == "distress_value"
        services.store_formulas(db, items)
        sbi = next(f for f in services.formats(db) if f.name == "SBI")
        services.copy_format(db, sbi, "SBI 2027")
        services.rename_format(db, sbi, "State Bank")
        assert {f["format"] for f in formulas.stored(get_settings(db))} == {"State Bank", "SBI 2027"}
        services.delete_format(db, next(f for f in services.formats(db) if f.name == "SBI 2027"))
        assert len(formulas.stored(get_settings(db))) == 1
        with pytest.raises(services.Problem, match="already has a formula"):
            services.formula_items(db, {"target": "distress_value", "text": "1", "format": "State Bank"})
        services.store_formulas(db, services.without_formula(db, items[0]["id"]))
        assert services.formula_effects(db, []) == []


def test_a_field_on_one_format_only_cannot_decide_every_format(key):      # noqa: F811
    with SessionLocal() as db:
        sbi = next(f for f in services.formats(db) if f.name == "SBI")
        v = services.view_of(db, sbi)
        x = v.add_field("report", "Parking spaces", "number")
        services.save_format(db, sbi, v)
        new = {"target": "total_value", "method": "comp", "text": f"{{composite_value}} + {{{x}}} * 100000"}
        with pytest.raises(services.Problem, match="only on the form for SBI"):
            services.formula_items(db, new)
        services.store_formulas(db, services.formula_items(db, {**new, "format": "SBI"}))
        assert services.formula_using(db, x, sbi)
        with pytest.raises(services.Problem, match="A formula uses Parking spaces"):
            services.reset_format(db, sbi)


def test_own_values_fill_the_word_template(key):      # noqa: F811
    case_id = _case({**FLAT, "report_format": "SBI"})
    with SessionLocal() as db:
        items = services.formula_items(db, {"label": "Booking amount", "kind": "money", "text": "100000 + 50000"})
        services.store_formulas(db, items)
        case, settings = db.get(Case, case_id), get_settings(db)
        data = case.property.data
        v = reports.values_for(case, data, fields.compute(data, settings, None), settings)
        assert v.app["calc_booking_amount"] == "1,50,000" and "Fifty Thousand" in v.app["calc_booking_amount_words"]
        assert "calc_booking_amount" in services.known_names(settings)


def test_the_formula_window_tries_saves_and_keeps_the_earlier_version(qapp, key, monkeypatch):      # noqa: F811
    from PySide6.QtWidgets import QMessageBox
    from app.desktop.formulas_screen import FormulaDialog
    from app.desktop.window import MainWindow
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    _case({**FLAT, "report_format": "SBI", "valuation_date": "2026-06-06"})
    win = MainWindow()
    win.unlocked(key)
    win.go("formulas")
    screen = win.screens["formulas"]
    d = FormulaDialog(screen, {"target": "", "kind": "money", "from": "2026-01-01"})
    d.name.setText("Parking")
    d.text.setPlainText("{nothing_like_this} * 2")
    assert d.check() is None and "no value called" in d.problem.text() and not d.ok.isEnabled()
    d.text.setPlainText("2 * 250000")
    d.save()
    screen.load()
    assert screen.table.rowCount() == 1 and screen.table.item(0, 0).text() == "Parking"
    e = FormulaDialog(screen, screen.items[0])
    e.text.setPlainText("3 * 250000")
    e.start.set_value(date(2027, 1, 1))
    e.save()
    screen.load()
    assert [f["from"] for f in screen.items] == ["2026-01-01", "2027-01-01"]
    win.go("dashboard")
    win.close()


# ---------------------------------------------------------------- a new account

def test_a_new_account_starts_empty(qapp):      # noqa: F811
    from app.desktop.window import MainWindow
    _reset()
    k, _ = services.setup("My Practice", "", 1, PASSWORD, PASSWORD)
    with SessionLocal() as db:
        s = get_settings(db)
        assert services.formats(db) == [] and services.templates(db) == [] and services.banks(db) == []
        assert s["firm_codes"] == "" and s["valuer_place"] == "" and formulas.stored(s) == []
        assert not any(done for _, _, done, _ in services.getting_started(db))
        case = services.create_case(db, branch_id=None, clients=[("A B", "", "Owner")])
        assert "city" not in case.property.data
        case_id = case.id
    win = MainWindow()
    win.unlocked(k)
    for name, kw in [("dashboard", {}), ("cases", {}), ("new_case", {}), ("banks", {}), ("formats", {}), ("formulas", {}),
                     ("settings", {}), ("case", {"case_id": case_id}), ("property", {"case_id": case_id})]:
        win.go(name, **kw)
        assert win.current == name
    with SessionLocal() as db:
        services.add_format(db, "SBI", "SBI")
        assert db.query(ReportFormat).count() == 1
    win.go("formats")
    assert win.screens["formats"].list.count() == 1 and not win.screens["formats"].main.isHidden()
    win.close()
