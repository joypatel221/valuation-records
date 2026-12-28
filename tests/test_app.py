import re
from datetime import date
from pathlib import Path

from sqlalchemy import func, select

from app import backup, fields, main, storage, vault
from app.config import BACKUP_DIR, FILES_DIR, VAULT_PATH
from app.db import Bank, Branch, Case, Document, Property, SessionLocal

from .conftest import FLAT, PASSWORD, Client, new_case

PDF = b"%PDF-1.4\n% fake test pdf\n"


# ---------------------------------------------------------------- setup, lock, recovery

def test_first_run_goes_to_setup_and_everything_is_locked(client):
    assert client.get("/", follow_redirects=False).headers["location"] == "/setup"
    assert client.get("/cases", follow_redirects=False).headers["location"] == "/setup"


def test_setup_shows_recovery_key_once_and_unlocks(ready):
    assert re.fullmatch(r"[A-F0-9]{4}(-[A-F0-9]{4}){5}", ready.recovery)
    assert "Test Practice" in ready.get("/").text
    assert ready.get("/setup", follow_redirects=False).headers["location"] == "/login"   # can't set up twice


def test_lock_and_unlock(ready):
    ready.post("/logout")
    assert ready.get("/cases", follow_redirects=False).headers["location"] == "/login"
    assert "Wrong password" in ready.post("/login", data={"password": "nope nope nope"}).text
    assert "Test Practice" in ready.post("/login", data={"password": PASSWORD}).text


def test_restart_locks_the_app(ready):
    vault.sessions.end_all()   # what an app restart does: the key was only in memory
    assert ready.get("/", follow_redirects=False).headers["location"] == "/login"


def test_unlock_is_rate_limited(ready):
    ready.post("/logout")
    for _ in range(8):
        ready.post("/login", data={"password": "wrong password!"})
    r = ready.post("/login", data={"password": PASSWORD})
    assert "Too many wrong passwords" in r.text


def test_recovery_key_resets_password(ready):
    ready.post("/logout")
    r = ready.post("/recover", data={"recovery_key": ready.recovery.lower().replace("-", " "),
                                     "new_password": "brand-new-password"})
    assert "New password set" in r.text
    ready.post("/logout")
    assert "Test Practice" in ready.post("/login", data={"password": "brand-new-password"}).text


def test_vault_never_stores_the_key_in_the_clear(ready):
    raw = VAULT_PATH.read_text()
    assert PASSWORD not in raw and ready.recovery not in raw
    assert set(vault._load(VAULT_PATH)) == {"version", "password", "recovery"}


# ---------------------------------------------------------------- CSRF and host checks

def test_post_without_csrf_token_is_refused(ready):
    r = ready.post("/banks", data={"name": "Evil Bank"}, csrf=False)
    assert r.status_code == 403


def test_cross_site_post_is_refused(ready):
    r = ready.post("/banks", data={"name": "Evil Bank"}, headers={"Origin": "http://evil.example"})
    assert r.status_code == 403


def test_other_host_names_are_refused():
    # DNS rebinding: a web page pointing its own domain at 127.0.0.1
    with Client(main.app, base_url="http://evil.example") as c:
        assert c.get("/login").status_code == 400


def test_security_headers(ready):
    h = ready.get("/").headers
    assert "script-src 'self'" in h["content-security-policy"]
    assert h["x-content-type-options"] == "nosniff" and h["cache-control"] == "no-store"
    assert ready.get("/docs").status_code == 404


# ---------------------------------------------------------------- cases

def test_reference_numbers_continue_from_record_book(ready):
    new_case(ready, "A One")
    new_case(ready, "B Two")
    with SessionLocal() as db:
        assert sorted(c.ref_no for c in db.scalars(select(Case))) == [904, 905]


def test_case_needs_a_client(ready):
    r = new_case(ready, name="  ")
    assert "at least one client" in r.text


def test_status_change_fills_dates_and_is_logged(ready):
    new_case(ready)
    r = ready.post("/cases/1", data={"status": "site_visit", "branch_id": "1", "purpose": "Housing loan",
                                     "allotment_date": "2026-12-01", "client_name": ["Hetal Shah"],
                                     "client_phone": [""], "client_role": ["Owner"], "fee": "3,500"})
    assert "Saved" in r.text
    with SessionLocal() as db:
        c = db.get(Case, 1)
        assert c.inspection_date == date.today() and c.fee == 3500
    assert "case updated" in ready.get("/activity").text


def test_search_by_client_building_and_tp(ready):
    new_case(ready, "Kinjal Mehta")
    ready.post("/cases/1/property", data=FLAT)
    new_case(ready, "Dhruv Joshi")
    for q, expect in [("kinjal", "Kinjal"), ("sun orchid", "Kinjal"), ("904", "Kinjal"), ("Joshi", "Dhruv")]:
        html = ready.get(f"/cases?q={q}").text
        assert expect in html, q
    assert "Dhruv" not in ready.get("/cases?q=sun orchid").text


def test_delete_case_needs_ref_number(ready):
    new_case(ready)
    assert "to confirm" in ready.post("/cases/1/delete", data={"confirm": "yes"}).text
    ready.post("/cases/1/delete", data={"confirm": "904"})
    with SessionLocal() as db:
        assert db.get(Case, 1) is None


# ---------------------------------------------------------------- property form and calculations

def test_property_save_computes_values(ready):
    new_case(ready)
    ready.post("/cases/1/property", data=FLAT)
    with SessionLocal() as db:
        p = db.scalar(select(Property))
        assert p.data["const_rate"] == 65000 and p.data["latitude"] == 23.0336
        assert p.market_value == 6_500_000 and p.rate_sqm == 65000 and p.method == "Composite"
        assert p.tp_scheme == "TPS no.- 1 (Bopal)" and p.building == "Sun Orchid"
    html = ready.get("/cases/1/property").text
    assert "₹65,00,000" in html and "Sixty Five Lakh" in html and "Fourth floor" in html
    assert "₹58,50,000" in html       # realisable at the default 90%


def test_unknown_fields_and_bad_values_are_dropped(ready):
    new_case(ready)
    ready.post("/cases/1/property", data={**FLAT, "evil": "<script>", "area_doc": "abc",
                                          "property_type": "Castle", "valuation_date": "not a date"})
    with SessionLocal() as db:
        d = db.scalar(select(Property)).data
    assert "evil" not in d and "area_doc" not in d and "property_type" not in d and "valuation_date" not in d


def test_html_in_data_is_escaped(ready):
    new_case(ready, "<script>alert(1)</script>")
    html = ready.get("/cases").text
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html


def test_checks_catch_common_mistakes():
    data = fields.clean({**FLAT, "area_site": "130", "floor_differs": "yes", "bu_no": "",
                         "cons_illegal": "There are __ flats instead of __", "occupied_by": "Tenant Occupied"})
    result = fields.compute(data, {})
    msgs = " ".join(m for _, m in fields.checks(data, result))
    assert "differs from the document area by 30%" in msgs
    assert "floor as per plan is empty" in msgs
    assert "No B.U. permission" in msgs
    assert "blanks (__)" in msgs and "no tenant name" in msgs


def test_checks_pass_for_a_clean_case():
    data = fields.clean(FLAT)
    result = fields.compute(data, {})
    assert [m for lvl, m in fields.checks(data, result) if lvl == "error"] == []


# An invented bungalow, worked out by hand the way the valuer's workbook does it.
WORKBOOK_CASE = {"report_type": "L&B", "area_unit": "sq. m.", "area_doc": 640.5, "replacement_rate": 24000.0,
                 "land_area_doc": 600.25, "land_rate": 90000.0, "part_c_amount": 3500000.0, "year_built": 2021,
                 "valuation_date": "2026-06-06", "total_life": 60, "insurance_rate": 24000.0, "realisable_pct": 90,
                 "distress_pct": 70, "jantri_land_rate": 30000.0, "jantri_const_rate": 19800.0,
                 "structure": "R.C.C. Frame Structure",
                 "classification": "Urban"}


def test_land_and_building_matches_the_workbook():
    r = fields.compute(WORKBOOK_CASE, {})
    assert (r["land_value"], r["building_value"], r["total_value"]) == (54_022_500, 14_219_100, 71_741_600)
    assert (r["market_value"], r["realisable_value"], r["distress_value"]) == (71_700_000, 64_530_000, 50_190_000)
    assert (r["insurance_value"], r["jantri_value"]) == (15_400_000, 29_928_486)
    assert (r["rate_from"], r["rate_to"], r["land_rate_from"], r["land_rate_to"]) == (23_000, 26_000, 86_000, 108_000)
    assert "Depreciation rate-1.5% per year i.e. 1.5 X 5 =7.5%" in r["dep_text"]
    assert fields.in_words(r["market_value"]) == "Rupees Seven Crore Seventeen Lakh Only"


def test_composite_matches_the_workbook():
    r = fields.compute({**WORKBOOK_CASE, "report_type": "Composite", "const_rate": 26000.0,
                        "jantri_flat_rate": 12000.0, "distress_pct": 80}, {})
    assert (r["market_value"], r["realisable_value"], r["distress_value"]) == (16_650_000, 14_985_000, 13_320_000)
    assert (r["insurance_value"], r["jantri_value"]) == (15_400_000, 6_925_086)


def test_age_is_fixed_by_the_valuation_date():
    # the workbook used TODAY(), so reopening an old file changed its values; the app must not
    later = fields.compute(WORKBOOK_CASE, {}, valuation_date=date(2031, 1, 1))
    assert later["age"] == 5 and later["jantri_value"] == 29_928_486


# An invented factory: areas, rates and lump sums.
SHEDS = [(1200, 6500, None), (900, 5500, None), (240, 8000, None), (160, 5000, None), (600, 3500, None),
         (800, 2000, None), (90, 1500, None), (110, 9000, None), (None, None, 1200000), (None, None, 2500000),
         (None, None, 800000), (None, None, 900000)]
INDUSTRIAL = {"report_type": "L&B", "property_type": "Property", "area_unit": "sq. m.", "shed_discount_pct": 45,
              "land_area_doc": 8000.0, "land_rate": 4500.0, "year_built": 2015, "valuation_date": "2026-06-06",
              "jantri_land_rate": 3000.0, "jantri_const_rate": 17000.0,
              "structure": "Industrial R.C.C. frame Str. with Sheet Roof Shed",
              "classification": "Urban"}


def shed_items():
    return [{"desc": f"Building {i}", **({"area": a, "rate": r} if r else {"lump": l})}
            for i, (a, r, l) in enumerate(SHEDS, 1)]


def test_industrial_buildings_match_the_workbook():
    r = fields.compute({**INDUSTRIAL, "shed_items": shed_items()}, {})
    assert (r["shed_area"], r["shed_cost"], r["building_value"]) == (4100, 25_695_000, 14_132_250)
    assert r["insurance_value"] == 25_695_000                # the depreciated replacement cost
    assert r["market_value"] == fields.xround(36_000_000 + 14_132_250, -5) == 50_100_000
    assert r["area_sqm"] == 4100                             # used as the construction area for Jantri
    assert r["jantri_value"] == fields.xround(8000 * 3000 + 4100 * 17000 * (1 - 0.132))
    assert "apply 45% Discounting factor" in r["shed_method_text"]


# An industrial case: four buildings and a lump sum valued, five more listed but not valued, 30% discount.
UNIT_VALUED = [{"desc": "Production shed", "area": 650, "rate": 13000}, {"desc": "Godown", "area": 300, "rate": 7500},
                {"desc": "Open shed", "area": 50, "rate": 2400}, {"desc": "Store", "area": 110, "rate": 2800},
                {"desc": "Pump room", "lump": 60000}]
UNIT_EXCLUDED = [{"desc": "Canteen", "area": 25}, {"desc": "Workers' rooms", "area": 160},
                  {"desc": "Boiler shed", "area": 90}, {"desc": "Water plant", "area": 130},
                  {"desc": "New building, under construction", "area": 2900}]


def test_buildings_listed_but_not_valued_match_the_workbook():
    data = {**INDUSTRIAL, "shed_discount_pct": 30, "shed_items": UNIT_VALUED, "shed_excluded": UNIT_EXCLUDED}
    r = fields.compute(data, {})
    assert (r["shed_area"], r["shed_cost"], r["building_value"]) == (1110, 11_188_000, 7_831_600)
    assert r["insurance_value"] == 11_188_000 and r["area_sqm"] == 1110     # excluded areas left out
    assert len(r["shed_excluded"]) == 5 and "Not approved" in r["shed_excluded_reason"]


def test_discount_factor_has_no_default():
    data = {**INDUSTRIAL, "property_class": "Industrial", "shed_items": UNIT_VALUED}
    del data["shed_discount_pct"]
    r = fields.compute(data, {})
    assert "building_value" not in r and "market_value" not in r
    assert "Enter the discounting factor" in " ".join(m for _, m in fields.checks(data, r))


def test_excluded_rows_are_saved(ready):
    new_case(ready)
    form = {**{k: str(v) for k, v in INDUSTRIAL.items()}, "property_class": "Industrial",
            "shed_desc": ["Shed", ""], "shed_area": ["100", ""], "shed_rate": ["5000", ""], "shed_lump": ["", ""],
            "shedx_desc": ["Boiler shed", "Under construction block", ""], "shedx_area": ["95", "", ""]}
    ready.post("/cases/1/property", data=form)
    with SessionLocal() as db:
        p = db.scalar(select(Property))
        assert p.data["shed_excluded"] == [{"desc": "Boiler shed", "area": 95}, {"desc": "Under construction block"}]
        assert p.area_sqm == 100
    assert "Boiler shed" in ready.get("/cases/1/property").text


def test_shed_rows_are_cleaned():
    items = fields.clean_items(["Shed A", "", "Wall", "Tank", "  "], ["100", "50", "", "", "9"],
                               ["2,000", "10", "", "", "9"], ["", "", "5,00,000", "", ""])
    assert items == [{"desc": "Shed A", "area": 100, "rate": 2000}, {"desc": "Wall", "lump": 500000}]


def test_industrial_case_saves_its_table(ready):
    new_case(ready)
    rows = shed_items()[:2] + [{"desc": "Compound wall", "lump": 1000000}]
    form = {**{k: str(v) for k, v in INDUSTRIAL.items()}, "property_class": "Industrial",
            "shed_desc": [r["desc"] for r in rows] + [""], "shed_area": [str(r.get("area", "")) for r in rows] + [""],
            "shed_rate": [str(r.get("rate", "")) for r in rows] + [""],
            "shed_lump": [str(r.get("lump", "")) for r in rows] + [""]}
    ready.post("/cases/1/property", data=form)
    with SessionLocal() as db:
        p = db.scalar(select(Property))
        assert len(p.data["shed_items"]) == 3 and p.area_sqm == 2100
    html = ready.get("/cases/1/property").text
    assert "1,37,50,000" in html                          # 1200×6500 + 900×5500 + 10,00,000
    assert "Compound wall" in html and 'id="shed-table"' in html


def test_industrial_case_without_buildings_is_flagged():
    data = {**INDUSTRIAL, "property_class": "Industrial"}
    msgs = " ".join(m for _, m in fields.checks(data, fields.compute(data, {})))
    assert "industrial buildings table" in msgs and "Construction area as per document" not in msgs


def test_jantri_construction_rate_is_entered_on_the_case():
    # Jantri differs by TP, F.P. and survey number, so there is no lookup table: the valuer checks GARVI
    data = {k: v for k, v in WORKBOOK_CASE.items() if k != "jantri_const_rate"}
    r = fields.compute(data, {})
    assert "jantri_value" not in r and r["market_value"] == 71_700_000
    assert any("Jantri construction rate" in m for _, m in fields.checks(data, r))


def test_no_jantri_table_in_settings(ready):
    html = ready.get("/settings").text
    assert "Jantri construction rates" not in html and ready.post("/settings/jantri").status_code in (404, 405)


def test_calculations():
    assert fields.floor_from_unit("Flat no.- A-404") == "Fourth floor"
    assert fields.floor_from_unit("88") == "Eighth floor" and fields.floor_from_unit("3") == "Ground floor"
    assert fields.coords_from_maps("https://www.google.com/maps?q=23.05,72.55") == (23.05, 72.55)
    assert fields.coords_from_maps("2HCC+2H, Ahmedabad or 23.022500, 72.571400") == (23.0225, 72.5714)
    assert fields.coords_from_maps("https://maps.app.goo.gl/abc") is None
    assert fields.inr(12345678) == "₹1,23,45,678"
    assert fields.in_words(12500000) == "Rupees One Crore Twenty Five Lakh Only"
    assert fields.in_words(1900000) == "Rupees Nineteen Lakh Only"     # the old macro gave "NineteenLakh"
    assert fields.in_words(100001) == "Rupees One Lakh One Only"
    assert fields.xround(2.5) == 3 and fields.xround(71_650_000, -5) == 71_700_000
    assert all(fields.xround(n * 100_000 + 7, -5) == n * 100_000 for n in range(2000))      # never a paisa short


def test_other_units_convert_like_the_workbook():
    r = fields.compute({"report_type": "Composite", "area_unit": "sq. ft.", "area_doc": 1076.391042,
                        "const_rate": 6000.0}, {})
    assert r["area_sqm"] == 100.0 and r["market_value"] == 6_460_000 and round(r["adopted_rate_sqm"]) == 64_583
    assert fields.compute({"area_unit": "sq. yd.", "area_doc": 100.0}, {})["area_sqm"] == 83.61


def test_file_name_follows_the_workbook():
    data = {"firm": "N", "account_name": "M/s. ABC Traders", "owner_name": "Mr. Raj Shah and Mrs. Riya Shah",
            "property_class": "Residential", "property_type": "Bungalow"}
    assert fields.file_name(data, "UBI", "Drive in road", date(2026, 6, 6)) == \
        "2026-06-06_N_ABC Traders-Raj Shah and Riya Shah_R_Bungalow_UBI, Drive in road"
    # the account holders are the owners, written without Mr./Mrs.: named once, as in a flat report
    data = {"firm": "N", "account_name": "Kiran Mehta and Meena Mehta",
            "owner_name": "Mr. Kiran Mehta and Mrs. Meena Mehta", "property_class": "Residential",
            "property_type": "Flat"}
    assert fields.file_name(data, "UBI", "Drive in road", date(2025, 1, 15)) == \
        "2025-01-15_N_Kiran Mehta and Meena Mehta_R_Flat_UBI, Drive in road"


def test_comparables_show_nearby_past_cases(ready):
    for name in ("A Shah", "B Shah", "C Shah"):
        new_case(ready, name)
    ready.post("/cases/1/property", data={**FLAT, "const_rate": "60000"})
    ready.post("/cases/2/property", data={**FLAT, "const_rate": "64000", "address1": "Gala Haven"})
    far = {**FLAT, "locality": "Nikol", "tp_scheme": "TPS no.- 102",
           "maps_url": "https://www.google.com/maps/place/x/@23.047,72.665,17z"}
    ready.post("/cases/3/property", data={**far, "const_rate": "48000"})
    html = ready.get("/cases/1/property").text
    assert "#905" in html and "₹64,000/sq. m." in html and "#906" not in html.split('id="comparables"')[1]


def test_comparables_only_within_1_km(ready):
    for name in ("A Shah", "B Shah", "C Shah"):
        new_case(ready, name)
    here = {**FLAT, "maps_url": "23.0400, 72.5300"}
    ready.post("/cases/1/property", data={**here, "const_rate": "60000"})
    ready.post("/cases/2/property", data={**FLAT, "maps_url": "23.0460, 72.5300", "const_rate": "61000"})  # ~0.7 km
    ready.post("/cases/3/property", data={**FLAT, "maps_url": "23.0535, 72.5300", "const_rate": "62000"})  # ~1.5 km
    nearby = ready.get("/cases/1/property").text.split('id="comparables"')[1]
    assert "₹61,000/sq. m." in nearby and "₹62,000/sq. m." not in nearby    # same area, but too far


def test_pick_lists_and_linked_dropdowns_render(ready):
    new_case(ready)
    html = ready.get("/cases/1/property").text
    assert 'data-pick-for="docs_provided"' in html and "Index-2" in html
    assert "data-options-by=" in html and "&#34;Residential&#34;" in html


# ---------------------------------------------------------------- documents

def test_new_case_adds_bank_and_branch_inline(ready):
    def make(**extra):
        return ready.post("/cases/new", data={"client_name": "Test Client", "purpose": "Housing Loan", **extra})
    make(new_bank="HDFC", new_branch="Navrangpura")
    make(new_bank="hdfc", new_branch="navrangpura")          # same bank and branch, any case: no duplicates
    with SessionLocal() as db:
        assert db.scalar(select(func.count(Bank.id)).where(Bank.short == "HDFC")) == 1
        assert db.scalar(select(func.count(Branch.id)).where(Branch.name == "Navrangpura")) == 1
        cases = db.scalars(select(Case).order_by(Case.id)).all()
        assert len(cases) == 2 and cases[0].branch_id == cases[1].branch_id is not None
    assert "Navrangpura" in ready.get("/banks").text
    r = make(new_bank="HDFC")                                  # bank without a branch is refused
    assert "fill in both" in r.text


def test_firm_name_and_nav_buttons(ready):
    from app.db import DEFAULT_SETTINGS
    assert DEFAULT_SETTINGS["practice_name"] == ""
    page = ready.get("/cases").text
    assert "Test Practice" in page and 'class="navbtn active" href="/cases"' in page
    header = page.split("</header>")[0]
    assert "logo-black.png" in header and "logo-white.png" in header   # logo beside the firm name
    assert ready.get("/static/logo-black.png").status_code == 200
    assert ready.post("/settings/logo").status_code in (404, 405)       # no logo upload anymore
    assert "logo" not in ready.get("/settings").text.split("</header>")[1].lower()   # nothing in Settings

def test_documents_are_encrypted_on_disk(ready):
    new_case(ready)
    secret = b"%PDF-1.4 Survey no 123 owned by Hetal Shah"
    r = ready.post("/cases/1/documents", data={"kind": "Village form 7/12 (VF-7&12)"},
                   files={"file": ("712.pdf", secret, "application/pdf")})
    assert "Added 712.pdf" in r.text
    stored = list(FILES_DIR.glob("*.bin"))
    assert len(stored) == 1 and b"Hetal" not in stored[0].read_bytes()
    with SessionLocal() as db:
        doc = db.scalar(select(Document))
    got = ready.get(f"/documents/{doc.id}")
    assert got.content == secret and got.headers["content-type"] == "application/pdf"


def test_fake_files_are_refused(ready):
    new_case(ready)
    r = ready.post("/cases/1/documents", data={"kind": "Sale deed"},
                   files={"file": ("deed.pdf", b"<html>not a pdf</html>", "application/pdf")})
    assert "Upload a PDF" in r.text
    r = ready.post("/cases/1/documents", data={"kind": "Other"},
                   files={"file": ("run.exe", b"MZ\x90\x00", "application/octet-stream")})
    assert "Upload a PDF" in r.text
    assert not list(FILES_DIR.glob("*.bin"))


def test_documents_need_unlock(ready):
    new_case(ready)
    ready.post("/cases/1/documents", data={"kind": "Photo"}, files={"file": ("a.pdf", PDF, "application/pdf")})
    ready.post("/logout")
    assert ready.get("/documents/1", follow_redirects=False).headers["location"] == "/login"


def test_deleting_document_removes_file(ready):
    new_case(ready)
    ready.post("/cases/1/documents", data={"kind": "Photo"}, files={"file": ("a.pdf", PDF, "application/pdf")})
    ready.post("/documents/1/delete")
    assert not list(FILES_DIR.glob("*.bin"))


# ---------------------------------------------------------------- backups

def test_backup_is_encrypted_verified_and_restorable(ready, tmp_path):
    new_case(ready, "Riddhi Desai")
    ready.post("/cases/1/property", data=FLAT)
    ready.post("/cases/1/documents", data={"kind": "Sale deed"}, files={"file": ("deed.pdf", PDF, "application/pdf")})
    r = ready.post("/backup-now")
    assert "ok, checked" in r.text
    folder = backup.list_backups(BACKUP_DIR)[0]
    assert b"Riddhi" not in (folder / "database.enc").read_bytes()

    key = vault.unlock(PASSWORD, folder / "vault.json")
    info = backup.verify(folder, key)
    assert info["ok"] and info["cases"] == 1 and info["documents"] == 1

    target = tmp_path / "restored"
    backup.restore(folder, vault.unlock_with_recovery(ready.recovery, folder / "vault.json"), target)
    import sqlite3
    con = sqlite3.connect(target / "valuation.db")
    assert con.execute("SELECT name FROM clients").fetchone()[0] == "Riddhi Desai"
    con.close()
    restored_doc = next((target / "files").glob("*.bin"))
    assert storage.load(restored_doc.name, key, target / "files") == PDF


def test_restore_refuses_to_overwrite(ready, tmp_path):
    ready.post("/backup-now")
    folder = backup.list_backups(BACKUP_DIR)[0]
    key = vault.unlock(PASSWORD, folder / "vault.json")
    (tmp_path / "valuation.db").write_text("existing")
    try:
        backup.restore(folder, key, tmp_path)
        raise AssertionError("should have refused")
    except FileExistsError:
        pass


def test_damaged_backup_is_detected(ready):
    ready.post("/backup-now")
    folder = backup.list_backups(BACKUP_DIR)[0]
    p = folder / "database.enc"
    p.write_bytes(p.read_bytes()[:-10] + b"0123456789")
    try:
        backup.verify(folder, vault.unlock(PASSWORD))
        raise AssertionError("should have failed")
    except ValueError as e:
        assert "damaged" in str(e)


def test_extra_backup_folder_and_disconnected_drive(ready, tmp_path):
    drive = tmp_path / "pendrive"
    drive.mkdir()
    ready.post("/settings", data={"extra_backup_dirs": f"{drive}\n{tmp_path / 'not-plugged-in'}"})
    r = ready.post("/backup-now")
    assert "not connected" in r.text
    assert backup.list_backups(drive)


def test_old_backups_are_thinned(tmp_path, ready):
    from datetime import datetime, timedelta
    key = vault.unlock(PASSWORD)
    start = datetime(2026, 1, 1)
    for i in range(60):   # 1 Jan to 1 Mar
        backup.make_backup(key, tmp_path / "b", when=start + timedelta(days=i))
    names = [b.name for b in backup.list_backups(tmp_path / "b")]
    assert len(names) == 14 + 1   # the last 14 days, plus January's newest kept as its monthly
    assert names[-1] == "backup-20260131-000000"


def test_backup_runs_automatically_when_due(ready):
    import time
    with SessionLocal() as db:
        from app.db import set_setting
        set_setting(db, "last_backup_at", "2000-01-01T00:00:00")
        db.commit()
    before = len(backup.list_backups(BACKUP_DIR))
    ready.get("/")
    for _ in range(50):
        if len(backup.list_backups(BACKUP_DIR)) > before and not main.backup_status["running"]:
            break
        time.sleep(0.1)
    assert len(backup.list_backups(BACKUP_DIR)) > before


# ---------------------------------------------------------------- Form 170 (income-tax valuation, section 514)

F170_FLAT = {**FLAT, "report_format": "Form 170", "f170_ip": "Yes", "f170_al": "No", "f170_mp": "No",
             "valuation_reference": "Notice u/s 514 no. ITBA/2026/123 dated 01/12/2026", "assessee_pan": "ABCPM1234K",
             "asset_description": "Residential flat on the fourth floor of a high rise building",
             "ip_covenant": "No", "ip_easement": "No", "ip_contribution": "No", "ip_acquisition": "No",
             "ip_rate_basis": "Recent sales in the same scheme", "const_start_year": "2013",
             "const_method": "By contract", "locality_type": "Residential cum Commercial",
             "locality_class": "Middle-higher", "property_class": "Residential"}
VALUER = {"valuer_name": "V", "registration_no": "IBBI/RV/1", "valuer_pan": "ABCDE1234F", "practice_address": "Ahd"}


def test_form170_sections_show_only_for_form_170(ready):
    new_case(ready)
    html = ready.get("/cases/1/property").text
    assert 'id="f170" data-show-if="report_format=Form 170"' in html
    assert 'id="f170_ip" data-show-if="report_format=Form 170;f170_ip=Yes"' in html
    assert 'id="f170_al"' in html and 'id="f170_mp"' in html
    assert 'name="ip_sales__reg_no"' in html and 'name="machines__new_price"' in html
    assert 'name="tech__flooring_1__garages"' in html and "IS: 3861-1966" in html
    assert 'data-show-if="report_type=L&amp;B"' in html                 # single conditions still work


def test_form170_tables_and_technical_details_are_saved(ready):
    new_case(ready)
    form = {**F170_FLAT, "f170_mp": "Yes",
            "co_owners__name": ["Kinjal Mehta", "Riya Mehta", ""], "co_owners__share": ["60", "40", ""],
            "ip_sales__name": ["Flat B-302, Sun Orchid", ""], "ip_sales__address": ["Bopal", ""],
            "ip_sales__reg_no": ["4512/2026", ""], "ip_sales__price": ["62,00,000", ""], "ip_sales__area": ["98 sq. m.", ""],
            "build_rates__item": ["Cement", ""], "build_rates__kind": ["Material", "Bogus"],
            "build_rates__unit": ["bag", ""], "build_rates__rate": ["380", ""],
            "machines__desc": ["CNC lathe", "Compressor", ""], "machines__make": ["ACE", "", ""],
            "machines__year": ["2019", "", ""], "machines__original": ["", "", ""],
            "machines__owner_price": ["", "", ""], "machines__new_price": ["", "", ""],
            "machines__value": ["12,00,000", "3,00,000", ""],
            "tech__flooring_g__main": "Vitrified tiles", "tech__wc__main": "3", "tech__bogus__main": "x",
            "tech__wc__nowhere": "x"}
    ready.post("/cases/1/property", data=form)
    with SessionLocal() as db:
        d = db.scalar(select(Property)).data
    assert d["co_owners"] == [{"name": "Kinjal Mehta", "share": 60}, {"name": "Riya Mehta", "share": 40}]
    assert d["ip_sales"] == [{"name": "Flat B-302, Sun Orchid", "address": "Bopal", "reg_no": "4512/2026",
                              "price": 6_200_000, "area": "98 sq. m."}]
    assert d["build_rates"] == [{"item": "Cement", "kind": "Material", "unit": "bag", "rate": 380}]
    assert [m["desc"] for m in d["machines"]] == ["CNC lathe", "Compressor"]
    assert d["tech"] == {"flooring_g": {"main": "Vitrified tiles"}, "wc": {"main": "3"}}
    html = ready.get("/cases/1/property").text
    assert "4512/2026" in html and "Vitrified tiles" in html and 'id="f170-values"' in html
    assert "₹15,00,000" in html                                   # machinery total = value of the asset


def test_form170_takes_answers_from_the_case():
    data = fields.clean(F170_FLAT)
    r = fields.compute(data, VALUER)
    assert r["f170_schedules"] == ["IP"] and r["assessee_name"] == "Mr. Kinjal Mehta"
    assert (r["ip_asset_type"], r["ip_area_kind"], r["ip_locality_class"]) == ("Residential", "Mixed area",
                                                                                "Middle class")
    assert r["ip_tp_scheme"] == "Yes" and r["ip_occupants"] == "Owner" and r["ip_land_rate"] == 65000
    assert r["other_identifier"] == "TPS no.- 1 (Bopal), F.P. no.- 77"
    assert r["tech"]["year"]["main"] == "2016" and r["tech"]["construction"]["main"] == "R.C.C. Frame Structure"
    r = fields.compute({**data, "ip_locality_class": "High class", "tech": {"year": {"main": "2015"}}}, VALUER)
    assert r["ip_locality_class"] == "High class" and r["tech"]["year"]["main"] == "2015"   # typed wins


def test_form170_agricultural_land_and_machinery_values():
    acre = fields.SQM_PER_ACRE
    data = {"report_format": "Form 170", "f170_ip": "No", "f170_al": "Yes", "f170_mp": "Yes",
            "report_type": "L&B", "area_unit": "sq. m.", "land_area_doc": 2 * acre, "al_unit_value": 4_000_000,
            "machines": [{"desc": "A", "value": 500000}, {"desc": "B"}]}
    r = fields.compute(data, {})
    assert r["al_area_acre"] == 2 and r["al_value"] == 8_000_000 and r["mp_value"] == 500000
    r = fields.compute({**data, "al_area_acre": 1.5, "mp_value": 650000}, {})
    assert r["al_value"] == 6_000_000 and r["mp_value"] == 650000


def test_form170_checks():
    data = fields.clean({**F170_FLAT, "assessee_pan": "ABC123", "ip_covenant": "Yes", "ip_rate_basis": "",
                         "ownership": "Co-Ownership", "const_method": "Both",
                         "asset_description": "word " * 501, "tp_scheme": ""})
    data["co_owners"] = [{"name": "A", "share": 60}, {"name": "B", "share": 30}]
    msgs = " ".join(m for _, m in fields.checks(data, fields.compute(data, {}), doc_kinds=set()))
    assert "isn't in the form ABCDE1234F" in msgs
    assert "Restrictive covenant" not in msgs          # a switch: it is always answered, "No" unless turned on
    assert "add up to 90%" in msgs
    assert "sale instances in the locality, or the basis" in msgs
    assert "basic rates of materials and labour" in msgs
    assert "501 words; Form 170 allows 500" in msgs
    assert "valuer's PAN" in msgs and "registration no." in msgs        # from Settings
    assert 'kind "Contract agreement"' in msgs and 'kind "Site plan (dimensioned)"' in msgs
    assert 'kind "Covenant / easement document"' in msgs and "TP scheme / development" not in msgs   # no TPS no.


def test_form170_clean_case_has_no_errors():
    data = fields.clean(F170_FLAT)
    errors = [m for lvl, m in fields.checks(data, fields.compute(data, VALUER),
                                            doc_kinds={"Site plan (dimensioned)", "Contract agreement",
                                                       "TP scheme / development plan document"}) if lvl == "error"]
    assert errors == []


def test_form170_without_property_schedule_skips_building_checks():
    data = {"report_format": "Form 170", "f170_ip": "No", "f170_mp": "Yes", "valuation_reference": "R",
            "owner_name": "M/s. ABC", "assessee_pan": "AAACA1234B", "asset_description": "Machinery",
            "mp_type": "Plant", "mp_description": "Dyeing plant", "mp_approach": "Depreciated cost",
            "mp_value": 1_000_000}
    checks = fields.checks(data, fields.compute(data, VALUER))
    assert [m for lvl, m in checks if lvl == "error"] == []
    assert "Missing:" not in " ".join(m for _, m in checks)            # no boundaries, areas, Jantri asked for


def test_valuer_details_for_form170_in_settings(ready):
    ready.post("/settings", data={"valuer_pan": "ABCDE1234F", "valuer_capacity": "Registered Valuer"})
    html = ready.get("/settings").text
    assert 'value="ABCDE1234F"' in html and "section 514" in html


# ---------------------------------------------------------------- the form's controls

def test_yes_no_questions_are_switches_and_short_choices_are_buttons(ready):
    new_case(ready)
    html = ready.get("/cases/1/property").text
    # a switch posts "No" from a hidden input, and "Yes" from the checkbox after it when switched on
    assert re.search(r'<input type="hidden" name="purchase" value="No">\s*<input type="checkbox" name="purchase" '
                     r'value="Yes"', html)
    assert 'type="checkbox" name="floor_differs" value="yes"' in html
    assert 'type="radio" name="report_type" value="L&amp;B"' in html            # two methods: buttons
    assert 'type="radio" name="tenure" value="Lease hold"' in html
    assert '<select name="property_type"' in html and '<select name="value_type"' in html   # long lists stay lists
    two_way_lists = [f.name for f in fields.ALL_FIELDS.values() if f.control == "select" and len(f.options) <= 2]
    assert two_way_lists == ["foundation"]                                   # its two choices are long sentences


def test_switch_values_are_saved(ready):
    new_case(ready)
    ready.post("/cases/1/property", data={**FLAT, "purchase": ["No", "Yes"], "purchaser_name": "Mr. A",
                                          "attaching_docs": "no", "floor_differs": "maybe"})
    with SessionLocal() as db:
        d = db.scalar(select(Property)).data
    assert d["purchase"] == "Yes" and d["attaching_docs"] == "no" and "floor_differs" not in d


def test_switch_that_needs_a_document_links_to_the_upload(ready):
    new_case(ready)
    ready.post("/cases/1/property", data={**F170_FLAT, "ip_covenant": "Yes"})
    html = ready.get("/cases/1/property").text
    assert 'data-show-if="ip_covenant=Yes"' in html and "asks for this document: <b>Covenant / easement document</b>" in html
    assert "doc_kind=Covenant%20/%20easement%20document" in html
    assert "<option selected>Covenant / easement document</option>" in \
        ready.get("/cases/1?doc_kind=Covenant / easement document").text
    ready.post("/cases/1/documents", data={"kind": "Covenant / easement document"},
               files={"file": ("c.pdf", PDF, "application/pdf")})
    assert "✓ Covenant / easement document attached" in ready.get("/cases/1/property").text


def test_blank_fields_show_what_will_be_used(ready):
    new_case(ready)
    ready.post("/cases/1/property", data=F170_FLAT)
    html = ready.get("/cases/1/property").text
    assert 'name="assessee_name" value="" placeholder="Mr. Kinjal Mehta"' in html
    assert 'name="floor" value="" placeholder="Fourth floor"' in html
    assert 'class="seg-opt suggested"' in html                               # e.g. Mixed area, from the locality
    assert 'type="checkbox" name="ip_tp_scheme" value="Yes" checked' in html  # a TPS no. is filled in
