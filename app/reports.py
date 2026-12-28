"""Report output: a Word template filled from the case, on the firm's letterhead, saved as Word and PDF.

Templates are ordinary Word files the valuer edits in Word. Two kinds of placeholder are filled:

- Word merge fields, as in his existing reports: those were mail merges reading the "AAMerge Sheet" of
  his workbook, so his own finished reports can be turned into templates and keep working. Merge field
  names are the workbook's column names the way Word spells them (Owner's_Name -> Owners_Name, the
  second North -> North1); the app's own field names work too. IF fields comparing merge fields
  ({ IF { MERGEFIELD Purchase } = "Yes" "..." "..." }) are worked out the way Word would.
- Tags typed in braces, {owner_name}, using the names the Formats screen shows. A table row holding
  {ip_sales.price}-style tags is repeated once for each row of that table.

Pictures go where a paragraph holds only {photos} (the site photos, two across, as on his photo pages),
{cover_photos} (those marked for the cover, then the first photos, two in all), {location_maps} or
{jantri_screenshots} (full width).

Nothing here talks to the network. The PDF is made by Word itself (through COM), so it looks exactly
like the Word file; without Word only the Word file is made.
"""

from __future__ import annotations

import copy
import fnmatch
import io
import re
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from lxml import etree

from . import fields, formulas
from .fields import COMP, LB

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
WP = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
XML_NS = "http://www.w3.org/XML/1998/namespace"
_w = lambda tag: f"{{{W}}}{tag}"   # noqa: E731

TABLE_TEXT = "As per Table of Valution of Building"     # his workbook's wording, spelling kept
PARTS = re.compile(r"word/(document|header\d*|footer\d*|footnotes|endnotes)\.xml$")
TAG = re.compile(r"\{\s*([A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)?)\s*\}")
MONEY_RESULTS = {"market_value", "realisable_value", "distress_value", "jantri_value", "insurance_value",
                 "land_value", "building_value", "total_value", "composite_value", "replacement_cost",
                 "depreciation", "part_c", "furniture", "jantri_land_amt", "jantri_const_amt", "jantri_flat_amt",
                 "jantri_dep_amt", "shed_cost", "shed_building_value", "al_value", "mp_value", "mp_items_total"}
HEADLINE = ["market_value", "realisable_value", "distress_value", "jantri_value", "insurance_value"]
# worked-out values a template can name; blank when a case doesn't have them (so they never count as unknown)
RESULT_NAMES = [*HEADLINE, *(f"{k}_words" for k in HEADLINE), "realisable_pct", "distress_pct", "method", "floor",
                "age", "balance_life", "total_life", "rate_from", "rate_to", "land_rate_from", "land_rate_to",
                "land_value", "building_value", "replacement_cost", "depreciation", "dep_rate", "dep_pct", "dep_text",
                "composite_value", "furniture", "total_value", "part_c", "area_sqm", "jantri_land_area",
                "jantri_const_area", "jantri_land_amt", "jantri_const_amt", "jantri_flat_amt", "jantri_dep_amt",
                "jantri_dep_pct", "jantri_const_rate", "shed_area", "shed_cost", "shed_discount_pct",
                "shed_building_value", "shed_dep_text", "shed_method_text", "shed_excluded_reason", "doc_note",
                "usage_restriction", "floor_note", "uds_note", "cbdt_rent_note", "annexure"]


# ---------------------------------------------------------------- how values are written

def plain(x) -> str:
    """A number as the workbook's merge gave it: 120.5, 1234560, no grouping, no trailing zeros."""
    if x is None or x == "":
        return ""
    if isinstance(x, bool):
        return "Yes" if x else "No"
    if isinstance(x, (int, float)):
        return fields._num(x)
    return str(x)


def grouped(x) -> str:
    """4,47,00,000: Indian grouping, no ₹ sign (the templates put their own)."""
    return fields.inr(x, symbol=False) if isinstance(x, (int, float)) else ""


def ddmmyyyy(x) -> str:
    d = as_date(x)
    return d.strftime("%d-%m-%Y") if d else ""


def as_date(x) -> date | None:
    if isinstance(x, datetime):
        return x.date()
    if isinstance(x, date):
        return x
    if isinstance(x, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", x.strip()):
        return date.fromisoformat(x.strip())
    return None


def words(x) -> str:
    return f"({fields.in_words(x)})" if isinstance(x, (int, float)) else ""


def word_names(headers: list[str]) -> list[str]:
    """Merge field names the way Word makes them from spreadsheet column headers: spaces become _, other
    punctuation is dropped, and a repeated name gets 1, 2 ... added (the second North is North1)."""
    out, seen = [], set()
    for h in headers:
        base = re.sub(r"[^A-Za-z0-9_]", "", str(h).replace(" ", "_")) or "Field"
        name, n = base, 0
        while name.lower() in seen:
            n += 1
            name = f"{base}{n}"
        seen.add(name.lower())
        out.append(name)
    return out


# ---------------------------------------------------------------- the values a report can use

@dataclass
class Values:
    """Everything a template can ask for. Lookups ignore case, as Word's do."""
    app: dict[str, str] = field(default_factory=dict)        # owner_name, market_value, x_loan_no ...
    workbook: dict[str, str] = field(default_factory=dict)   # Owners_Name, MV, North1 ...
    tables: dict[str, list[dict[str, str]]] = field(default_factory=dict)
    unknown: set[str] = field(default_factory=set)
    images: dict[str, list["Picture"]] = field(default_factory=dict)    # photos, cover_photos, location_maps

    def __post_init__(self):
        self._app = {k.lower(): v for k, v in self.app.items()}
        self._wb = {k.lower(): v for k, v in self.workbook.items()}

    def get(self, name: str, workbook_first: bool) -> str | None:
        key = name.lower()
        first, second = (self._wb, self._app) if workbook_first else (self._app, self._wb)
        if key in first:
            return first[key]
        return second.get(key)

    def lookup(self, name: str, workbook_first: bool) -> str:
        v = self.get(name, workbook_first)
        if v is None:
            self.unknown.add(name)
            return ""
        return v

    def knows(self, name: str) -> bool:
        return name.lower() in self._app or name.lower() in self._wb


def _field_text(f: fields.F, value) -> str:
    if value is None or value == "":
        if f.kind == "toggle":
            return f.options[1] if len(f.options) > 1 else "No"
        return ""
    if isinstance(value, list):
        return ", ".join(str(v) for v in value)
    if f.kind == "money":
        return grouped(value)
    if f.kind == "date":
        return ddmmyyyy(value)
    if f.kind == "number":
        return plain(value)
    return plain(value)


def values_for(case, data: dict, result: dict, settings: dict, view: fields.FormatView | None = None,
               file_name: str = "") -> Values:
    """The values of one case for its report."""
    branch = case.branch
    bank = branch.bank if branch else None
    app: dict[str, str] = {}

    # the case itself
    app.update({
        "ref_no": str(case.ref_no or ""), "purpose": case.purpose or "", "allotted_by": case.allotted_by or "",
        "allotment_date": ddmmyyyy(case.allotment_date), "inspection_date": ddmmyyyy(case.inspection_date),
        "report_date": ddmmyyyy(case.report_date), "today": ddmmyyyy(date.today()),
        "bank_name": bank.name if bank else "", "bank_short": bank.short if bank else "",
        "branch": branch.name if branch else "", "bank_city": branch.city if branch else "",
        "file_name": file_name,
        "clients": ", ".join(c.name for c in case.clients),
    })
    for k in ("practice_name", "valuer_name", "registration_no", "practice_address", "phone", "email",
              "valuer_pan", "valuer_mobile", "valuer_capacity", "valuer_place"):
        app[k] = settings.get(k, "")

    # every field of the form, the valuer's own included
    known = {f.name: f for _, _, fs in fields.SECTIONS for f in fs}
    if view is not None:
        known.update(view.known)
    for name, f in known.items():
        app[name] = _field_text(f, data.get(name))
    app["valuation_date"] = ddmmyyyy(data.get("valuation_date") or case.report_date)

    # what was worked out
    for k, v in result.items():
        if isinstance(v, bool) or k in app and app[k]:
            continue
        if isinstance(v, (int, float)):
            app[k] = grouped(v) if k in MONEY_RESULTS else plain(v)
        elif isinstance(v, str):
            app[k] = v
        elif isinstance(v, list) and all(isinstance(x, str) for x in v):
            app[k] = ", ".join(v)
    for name, f in formulas.own_names(settings).items():         # the valuer's own values, blank where not in use
        app.setdefault(name, "")
    for name, _, v, kind in result.get("own_values", []):
        app[name] = "" if v is None else grouped(v) if kind == "money" else plain(v)
        if kind == "money":
            app[f"{name}_words"] = fields.in_words(v) if v is not None and v >= 0 else ""
    for k in HEADLINE:
        app[f"{k}_words"] = fields.in_words(result[k]) if isinstance(result.get(k), (int, float)) else ""
    app["method"] = result.get("method", fields.method_of(data))
    if result.get("floor"):
        app["floor"] = result["floor"]
    for row, cols in (result.get("tech") or {}).items():
        for col, v in cols.items():
            app[f"tech_{row}_{col}"] = plain(v)
    for k in [*RESULT_NAMES, *PICTURE_TAGS]:
        app.setdefault(k, "")
    for row, _, _ in fields.TECH_ROWS:
        for col, _ in fields.TECH_COLS:
            app.setdefault(f"tech_{row}_{col}", "")

    # repeating tables
    tables: dict[str, list[dict[str, str]]] = {}
    for name, table in fields.TABLES.items():
        tables[name] = [{"n": str(i), **{c.name: (grouped(row.get(c.name)) if c.kind == "money"
                                                   else plain(row.get(c.name))) for c in table.cols}}
                        for i, row in enumerate(data.get(name) or [], 1)]
    tables["shed_items"] = [{"n": str(i), "desc": it.get("desc", ""), "area": plain(it.get("area")),
                             "rate": plain(it.get("rate")), "lump": plain(it.get("lump")),
                             "amount": plain(it.get("amount"))}
                            for i, it in enumerate(result.get("shed_items") or [], 1)]
    tables["shed_excluded"] = [{"n": str(i), "desc": it.get("desc", ""), "area": plain(it.get("area"))}
                               for i, it in enumerate(result.get("shed_excluded") or [], 1)]

    return Values(app=app, workbook=workbook_values(case, data, result, settings, file_name), tables=tables)


def workbook_values(case, data: dict, result: dict, settings: dict, file_name: str = "") -> dict[str, str]:
    """The workbook's "AAMerge Sheet" columns for this case, worked out the way its formulas did, under the
    names Word gave them, so his existing Word reports can be filled as they were."""
    d, r = data, result
    method = r.get("method") or fields.method_of(d)
    is_lb, is_comp = method == LB, method == COMP
    ptype = d.get("property_type", "")
    open_plot = ptype == "Open Plot"
    table_valued = bool(r.get("industrial"))          # valued building by building ("Property" in the workbook)
    branch = case.branch
    bank = branch.bank if branch else None

    def lb(v):
        return v if is_lb else ""

    def comp(v):
        return v if is_comp else ""

    def bld(v):
        return "" if open_plot else v

    def bldt(v):
        return "" if open_plot else (TABLE_TEXT if table_valued else v)

    def lease(v):
        return "" if d.get("tenure", "Free hold") == "Free hold" else v

    def tenant(v):
        return "" if open_plot or d.get("occupied_by", "Owner Occupied") == "Owner Occupied" else v

    def num(key, digits=2):
        v = d.get(key)
        return plain(fields.xround(v, digits)) if isinstance(v, (int, float)) else plain(v)

    def rnum(key, digits=2):
        v = r.get(key)
        return plain(fields.xround(v, digits)) if isinstance(v, (int, float)) else ""

    def t(key):
        v = d.get(key)
        return ", ".join(map(str, v)) if isinstance(v, list) else plain(v)

    life = r.get("total_life") or 60
    age = r.get("age")
    dep_rate = 90 / life if life else None
    jdep_rate = d.get("jantri_dep_rate") or fields.to_number(settings.get("jantri_dep_rate")) or 1.2
    jdep_pct = r.get("jantri_dep_pct")
    comp_jdep = (fields.xround(r["jantri_const_amt"] * (jdep_pct or 0) / 100)
                 if is_comp and isinstance(r.get("jantri_const_amt"), (int, float)) else None)
    rate = d.get("const_rate") if is_comp else d.get("replacement_rate")
    account = d.get("account_name", "")
    for title in ("Mr. ", "Mrs. ", "Ms. "):
        account = account.replace(title, "")
    maps = d.get("maps_url") or (f"{r['coords'][0]}, {r['coords'][1]}" if r.get("coords") else "")
    uds = d.get("uds_land") if (is_lb or d.get("uds_land")) else r.get("uds_note", "")
    replacement = r.get("shed_cost") if table_valued else r.get("replacement_cost")
    dep_amount = (r["shed_cost"] - r["shed_building_value"]) if table_valued and "shed_building_value" in r \
        else r.get("depreciation")

    cols: list[tuple[str, object]] = [
        ("Report Type", method), ("Valuation Firm", t("firm")), ("Letter head", ""), ("File Name", file_name),
        ("Account Name", account), ("Valuation Date", ddmmyyyy(d.get("valuation_date") or case.report_date)),
        ("Report Date", ddmmyyyy(case.report_date)), ("Visit Date", ddmmyyyy(case.inspection_date)),
        ("Appointment Date", ddmmyyyy(case.allotment_date)), ("Appointed_By", case.allotted_by or ""),
        ("Bank Branch", branch.name if branch else ""), ("Bank Name", bank.name if bank else ""),
        ("Short Bank", bank.short if bank else ""), ("Bank City", branch.city if branch else ""),
        ("Type of Value", t("value_type")), ("Purpose", case.purpose or ""),
        ("Purchase?", d.get("purchase") or "No"), ("Purchaser Name", t("purchaser_name")),
        ("Owner's_Name", t("owner_name")), ("Mob. Of Owner", t("owner_mobile")),
        ("Address of Owner", t("owner_address")), ("Property Identified by", t("identified_by")),
        ("Ownership Type", t("ownership")), ("Type of Property", t("property_class")), ("Property", ptype),
        ("Property type", t("property_subtype")), ("Property No.", t("unit_no")),
        ("Address-1", t("address1")), ("Address-2", t("address2")), ("Address-3", t("address3")),
        ("Area", t("locality")), ("City", t("city")), ("Pincode", t("pincode")), ("TPS No.", t("tp_scheme")),
        ("F.P. no.", t("fp_no")), ("Survey/Block no.", t("survey_no")), ("Mouje", t("village")),
        ("Taluka", t("taluka")), ("Dist.", t("district")), ("S.D.", t("sub_district")),
        ("Google Location", maps),
        ("North", t("north_doc")), ("South", t("south_doc")), ("East", t("east_doc")), ("West", t("west_doc")),
        ("North", t("north_site")), ("South", t("south_site")), ("East", t("east_site")), ("West", t("west_site")),
        ("Doc. Provided", t("docs_provided")), ("Doc. Not Provided", t("docs_not_provided")),
        ("Note for Doc.", r.get("doc_note", "")), ("Annexure", r.get("annexure", "")),
        ("Locality", t("locality_status")), ("Loc_type", t("locality_type")), ("Surrounded by", t("surrounded_by")),
        ("Class of Locality", t("locality_class")), ("Classification", t("classification")),
        ("Abutting on Road", t("abutting_road")), ("Floor", comp(r.get("floor", ""))),
        ("Floor of Building", bld(t("building_floors"))), ("Note for Floor diff.", comp(r.get("floor_note", ""))),
        ("Building type", bld(t("building_type"))), ("Type of Structure", bld(t("structure"))),
        ("Building ht.", comp(t("building_height"))), ("Roof Ht.", bldt(t("roof_height"))),
        ("Doc_BUA", t("area_doc_source")), ("Unit", d.get("area_unit") or "sq. m."),
        ("B. Area as per Document", bldt(num("area_doc"))), ("Area type", t("area_doc_type")),
        ("BUA-Site measurement", bldt(num("area_site"))), ("Unit of measured Const. Area", t("area_site_type")),
        ("BUA_Details", t("area_details")), ("BUA_Comment", t("area_comment")),
        ("BUA_Considered for Jantri", plain(d.get("jantri_const_area") or r.get("jantri_const_area"))),
        ("Comment for Jantri area", t("jantri_area_comment")),
        ("Const/ Unit Rate", bldt(plain(rate))),
        ("CR_Range from", "" if open_plot or table_valued else plain(r.get("rate_from"))),
        ("CR_Range to", "" if open_plot or table_valued else plain(r.get("rate_to"))),
        ("Doc_Plot area", lb(t("land_doc_source"))), ("Land Area_Documented", lb(num("land_area_doc"))),
        ("Land Area_Type_Doc.", lb(t("land_area_doc_type"))), ("Land Area_Detail", lb(t("land_area_details"))),
        ("Land_Comment", lb(t("land_comment"))), ("Land Area_Site measurement", lb(num("land_area_site"))),
        ("Land Area_Type_Site", lb(t("land_area_site_type"))), ("Land Rate", lb(plain(d.get("land_rate")))),
        ("LR_Range from", plain(r.get("land_rate_from"))), ("LR_Range to", plain(r.get("land_rate_to"))),
        ("Land area Type", lb(t("land_area_doc_type"))),
        ("Const. Year", bldt(t("year_built"))), ("Const. Year comment", bldt(t("year_comment"))),
        ("Age", bldt(plain(age))), ("Life of Buld.", bldt(plain(r.get("total_life")))),
        ("Balance life", bldt(plain(r.get("balance_life")))), ("Free hold/ Lease hold", t("tenure")),
        ("If LH-Lessor/Lessee", lease(t("lessor_lessee"))), ("If LH-Nature of Lease", lease(t("lease_nature"))),
        ("if LH-Commencement Date", lease(ddmmyyyy(d.get("lease_start")) or t("lease_start"))),
        ("if LH-Term of renewal", lease(t("lease_term"))), ("If LH-Initial Prem.", lease(t("lease_premium"))),
        ("If LH-Ground rent per Annum", lease(t("ground_rent"))),
        ("If LH-Unearned Increase", lease(t("unearned_increase"))),
        ("Usage Restriction", r.get("usage_restriction", "")), ("Appv. Plan no. with date", t("plan_no")),
        ("B.U. Per. No. with date", t("bu_no")), ("Approving Authority", t("approving_authority")),
        ("Under Limit of", t("under_limit_of")), ("Foundation type", bld(t("foundation"))),
        ("Occupied by", bld(t("occupied_by"))), ("Tenant Name", tenant(t("tenant_name"))),
        ("if tenanted_Since", tenant(ddmmyyyy(d.get("tenant_since")) or t("tenant_since"))),
        ("If tenanted_Rent", tenant(t("tenant_rent"))), ("CBDT-Rent", r.get("cbdt_rent_note", "")),
        ("UDS of Land", plain(uds)), ("Tax No.", bld(t("tax_no"))), ("ward", bld(t("ward"))),
        ("Tax in Name of", bld(t("tax_name"))), ("Tax Amt and Payment?", bld(t("tax_amount"))),
        ("Ele no.", t("electricity_no")), ("Meter in Name of", t("meter_name")),
        ("Maintenance of Prop.", bld(t("property_maintenance"))),
        ("No. of Unit", "" if fields.base_format(d) == "CBDT" or is_lb else t("no_of_units")),
        ("Quality of Const.", bld(t("quality"))), ("Appearance of the Build", bld(t("appearance"))),
        ("Main. Of Buld.", bld(t("building_maintenance"))), ("Interior", bld(t("interior"))),
        ("Corner or Intermittent_Plot", lb(t("plot_position"))), ("Water", t("water")),
        ("Drainage", t("drainage")), ("No. Of Lift", bld(t("lifts"))), ("Amenities", t("amenities")),
        ("Pros", t("pros")), ("Cons", t("cons")), ("Cons_Illegal", t("cons_illegal")),
        ("Cons_Special", t("cons_special")), ("Civic Amenities", t("civic_amenities")),
        ("Jantri_Const", plain(r.get("jantri_const_rate"))), ("Jantri_Land", lb(plain(d.get("jantri_land_rate")))),
        ("LB_Part-A", lb(t("part_a_label"))), ("LB_Part-B", lb(t("part_b_label"))),
        ("LB_Part-C", lb(t("part_c_label"))), ("LB_Part-C_Amt", lb(plain(d.get("part_c_amount")))),
        ("Jantri_Flat/Shop/Office", comp(plain(d.get("jantri_flat_rate")))),
        ("Jantri_Land/Flat/Shop/Office", plain(d.get("jantri_land_rate") if is_lb else d.get("jantri_flat_rate"))),
        ("Comp_Fixture, Furniture", comp(plain(d.get("comp_furniture")))),
        ("Insurance Const. Rate", bld(plain(d.get("insurance_rate")))),
        ("RV%", plain(r.get("realisable_pct"))), ("DSV%", plain(r.get("distress_pct"))),
        ("MV", grouped(r.get("market_value"))), ("RV", grouped(r.get("realisable_value"))),
        ("DSV", grouped(r.get("distress_value"))), ("Jantri Value", grouped(r.get("jantri_value"))),
        ("Insurance Value", grouped(r.get("insurance_value"))),
        ("MV in Word", words(r.get("market_value"))), ("RV in word", words(r.get("realisable_value"))),
        ("DSV in word", words(r.get("distress_value"))), ("Jantri Value in word", words(r.get("jantri_value"))),
        ("Insurance Value in word", words(r.get("insurance_value"))),
        ("Jantri Land_Area", lb(rnum("jantri_land_area"))), ("Jantri Const._Area", bld(rnum("jantri_const_area"))),
        ("Jantri_Total Dep.", bld(rnum("jantri_dep_pct"))), ("Jantri_Dep. Rate", bld(plain(jdep_rate))),
        ("Comp. Jantri_Dep._Calculation",
         comp(f"{plain(jdep_pct)}% x ₹ {plain(r['jantri_const_amt'])}\u00a0= ₹ {plain(comp_jdep)}"
              if comp_jdep is not None else "")),
        ("Comp_Jantri Const._Amt.", comp(plain(r.get("jantri_const_amt")))),
        ("Comp_Jantri_Amt.", comp(plain(r.get("jantri_flat_amt")))), ("Comp_Jantri_Dep.", comp(plain(comp_jdep))),
        ("Dep_Rate", bldt(plain(fields.xround(dep_rate, 2)) if dep_rate else "")),
        ("Dep_Total", bldt(plain(fields.xround(dep_rate * age, 2)) if dep_rate and age is not None else "")),
        ("LB_Jantri_Amt", lb(plain(r.get("jantri_land_amt")))),
        ("LB_Jantri_Build_Amt", lb(plain(r.get("jantri_const_amt")))),
        ("LB_Jantri_Dep.", lb(rnum("jantri_dep_amt", 0))), ("LB_Land_Value", lb(plain(r.get("land_value")))),
        ("LB_Replacement_Cost", lb(plain(fields.xround(replacement)) if replacement is not None else "")),
        ("LB_Dep.", lb(plain(fields.xround(dep_amount)) if dep_amount is not None else "")),
        ("LB_Build Value", lb(plain(r.get("building_value")))),
        ("LB_writeup", r.get("dep_text", "") if is_lb and not open_plot and not table_valued else ""),
        ("LB_Total Value", lb(rnum("total_value", 0))), ("LB_Total Value_Says", lb(plain(r.get("market_value")))),
        ("Comp_Value", comp(plain(r.get("composite_value")))), ("Comp_Total_Value", comp(plain(r.get("total_value")))),
        ("Comp_Total_Value_says", comp(plain(r.get("market_value")))),
    ]
    names = word_names([h for h, _ in cols])
    return {n: ("" if v is None else str(v)) for n, (_, v) in zip(names, cols)}


# ---------------------------------------------------------------- filling a template

def _quote_split(code: str) -> list[str]:
    """Tokens of a field code: quoted strings (straight or curly quotes) and bare words."""
    code = code.replace("\u201c", '"').replace("\u201d", '"')
    return [a if a else b for a, b in re.findall(r'"([^"]*)"|(\S+)', code)] if code else []


def _switches(code: str) -> dict[str, str]:
    out = {}
    for sw, arg in re.findall(r'\\([@#*])\s*("[^"]*"|\S+)', code.replace("\u201c", '"').replace("\u201d", '"')):
        out.setdefault(sw, arg.strip('"'))
    return out


def _format(value: str, sw: dict[str, str]) -> str:
    if "@" in sw:
        d = as_date(value) or _parse_ddmmyyyy(value)
        if d:
            value = _word_date(d, sw["@"])
    if "#" in sw:
        n = fields.to_number(value.replace(",", "")) if value else None
        if n is not None:
            pic = sw["#"]
            decimals = len(pic.split(".", 1)[1]) if "." in pic else 0
            value = grouped(n) if "," in pic and not decimals else f"{fields.xround(n, decimals):.{decimals}f}"
    case = sw.get("*", "").lower()
    if case == "upper":
        value = value.upper()
    elif case == "lower":
        value = value.lower()
    elif case == "caps":
        value = " ".join(w[:1].upper() + w[1:] for w in value.split(" "))
    elif case == "firstcap":
        value = value[:1].upper() + value[1:]
    return value


def _parse_ddmmyyyy(text: str) -> date | None:
    m = re.fullmatch(r"(\d{1,2})-(\d{1,2})-(\d{4})", text.strip())
    if m:
        try:
            return date(int(m[3]), int(m[2]), int(m[1]))
        except ValueError:
            return None
    return None


def _word_date(d: date, pattern: str) -> str:
    """A Word date picture: dd-MM-yyyy, d MMMM yyyy, dd/MM/yy ..."""
    parts = {"yyyy": f"{d.year:04d}", "yy": f"{d.year % 100:02d}", "MMMM": d.strftime("%B"),
             "MMM": d.strftime("%b"), "MM": f"{d.month:02d}", "M": str(d.month), "dddd": d.strftime("%A"),
             "ddd": d.strftime("%a"), "dd": f"{d.day:02d}", "d": str(d.day)}
    return re.sub(r"yyyy|yy|MMMM|MMM|MM|M|dddd|ddd|dd|d", lambda m: parts[m.group(0)], pattern)


class Filler:
    """Fills one document's merge fields, IF fields and {tags}."""

    def __init__(self, values: Values):
        self.values = values
        self.used: set[str] = set()

    # -- field codes
    def evaluate(self, code: str) -> str | None:
        """The text a field shows, or None for a field this program leaves to Word (PAGE, TOC ...)."""
        code = code.strip()
        word = code.split(None, 1)[0].upper() if code else ""
        if word == "MERGEFIELD":
            rest = code[len("MERGEFIELD"):].strip()
            tokens = _quote_split(rest.split("\\", 1)[0])
            name = (tokens[0] if tokens else "").strip("\u00ab\u00bb")
            if not name:
                return ""
            self.used.add(name)
            return _format(self.values.lookup(name, workbook_first=True), _switches(rest))
        if word == "IF":
            tokens = _quote_split(code[2:].split("\\*", 1)[0])
            if len(tokens) < 3:
                return ""
            a, op, b = tokens[0], tokens[1], tokens[2]
            yes = tokens[3] if len(tokens) > 3 else ""
            no = tokens[4] if len(tokens) > 4 else ""
            return yes if _compare(a, op, b) else no
        return None

    def fill_part(self, root) -> None:
        self._complex_fields(root)
        self._simple_fields(root)
        self._table_rows(root)
        self._tags(root)
        self._line_breaks(root)

    def _complex_fields(self, root) -> None:
        stack: list[dict] = []
        for run in list(root.iter(_w("r"))):
            fc = run.find(_w("fldChar"))
            if fc is not None:
                kind = fc.get(_w("fldCharType"))
                if kind == "begin":
                    stack.append({"members": [run], "code": [], "sep": False, "result": []})
                    continue
                if not stack:
                    continue
                top = stack[-1]
                top["members"].append(run)
                if kind == "separate":
                    top["sep"] = True
                elif kind == "end":
                    frame = stack.pop()
                    value = self.evaluate("".join(frame["code"]))
                    if stack:          # a field inside another: its text becomes part of the outer one
                        parent = stack[-1]
                        parent["members"].extend(frame["members"])
                        if not parent["sep"]:
                            parent["code"].append(value if value is not None else _text(frame["result"]))
                    elif value is not None:
                        _replace_runs(frame["members"], frame["result"], value)
                continue
            if not stack:
                continue
            top = stack[-1]
            top["members"].append(run)
            holder = run.getparent()
            nested = holder is not None and holder.tag == _w("fldSimple")
            if nested and holder not in top["members"]:
                # a simple field inside this one (his IF fields hold MERGEFIELDs like this): it belongs to
                # the outer field and goes with it; its saved text is the last merge's, so it is worked out
                top["members"].append(holder)
                if not top["sep"]:
                    value = self.evaluate(holder.get(_w("instr"), ""))
                    top["code"].append(value if value is not None else _text([run]))
                    continue
            if top["sep"]:
                top["result"].append(run)
            elif not nested:
                top["code"].extend(i.text or "" for i in run.iter(_w("instrText")))

    def _simple_fields(self, root) -> None:
        for fs in list(root.iter(_w("fldSimple"))):
            value = self.evaluate(fs.get(_w("instr"), ""))
            if value is None:
                continue
            runs = list(fs.iter(_w("r")))
            new = _new_run(runs[0] if runs else None, value)
            fs.getparent().replace(fs, new)

    def _table_rows(self, root) -> None:
        for tr in list(root.iter(_w("tr"))):
            text = "".join(x.text or "" for x in tr.iter(_w("t")))
            names = {m.group(1).split(".")[0] for m in TAG.finditer(text) if "." in m.group(1)}
            names &= set(self.values.tables)
            if not names:
                continue
            table = sorted(names)[0]
            rows = self.values.tables[table]
            parent = tr.getparent()
            at = parent.index(tr)
            for i, row in enumerate(rows):
                clone = copy.deepcopy(tr)
                self._tags(clone, {f"{table}.{k}": v for k, v in row.items()})
                parent.insert(at + 1 + i, clone)
            parent.remove(tr)
            self.used.add(table)

    def _tags(self, root, extra: dict[str, str] | None = None) -> None:
        for p in list(root.iter(_w("p"))):
            ts = [t for t in p.iter(_w("t"))]
            if not ts:
                continue
            text = "".join(t.text or "" for t in ts)
            if "{" not in text:
                continue
            matches = list(TAG.finditer(text))
            if not matches:
                continue
            # where each character came from
            owner = []
            for i, t in enumerate(ts):
                owner.extend((i, j) for j in range(len(t.text or "")))
            pieces = [list(t.text or "") for t in ts]
            for m in reversed(matches):
                name = m.group(1)
                if extra is not None and name in extra:
                    value = extra[name]
                elif extra is None and self.values.knows(name):
                    value = self.values.get(name, workbook_first=False)
                    self.used.add(name)
                elif extra is None and "." not in name:
                    self.values.unknown.add(name)
                    continue
                else:
                    continue
                (ti, tj), (li, lj) = owner[m.start()], owner[m.end() - 1]
                if ti == li:
                    pieces[ti][tj:lj + 1] = [value]
                else:
                    pieces[ti][tj:] = [value]
                    for k in range(ti + 1, li):
                        pieces[k] = []
                    pieces[li][:lj + 1] = []
            for t, piece in zip(ts, pieces):
                new = "".join(piece)
                if new != (t.text or ""):
                    t.text = new
                    t.set(f"{{{XML_NS}}}space", "preserve")

    def _line_breaks(self, root) -> None:
        for t in list(root.iter(_w("t"))):
            if t.text and "\n" in t.text:
                run = t.getparent()
                parts = t.text.split("\n")
                t.text = parts[0]
                at = run.index(t)
                for k, part in enumerate(parts[1:]):
                    br = etree.Element(_w("br"))
                    nt = etree.Element(_w("t"))
                    nt.text = part
                    nt.set(f"{{{XML_NS}}}space", "preserve")
                    run.insert(at + 1 + 2 * k, br)
                    run.insert(at + 2 + 2 * k, nt)


def _compare(a: str, op: str, b: str) -> bool:
    fa, fb = fields.to_number(a.replace(",", "")) if a else None, fields.to_number(b.replace(",", "")) if b else None
    if op in ("=", "<>"):
        if fa is not None and fb is not None:
            same = fa == fb
        elif any(c in b for c in "*?"):
            same = fnmatch.fnmatchcase(a.lower(), b.lower())
        else:
            same = a.strip().lower() == b.strip().lower()
        return same if op == "=" else not same
    if fa is not None and fb is not None:
        x, y = fa, fb
    else:
        x, y = a.lower(), b.lower()
    return {"<": x < y, ">": x > y, "<=": x <= y, ">=": x >= y}.get(op, False)


def _text(runs) -> str:
    return "".join(x.text or "" for r in runs for x in r.iter(_w("t"), _w("instrText")))


def _new_run(like, value: str):
    run = etree.Element(_w("r"))
    if like is not None:
        rpr = like.find(_w("rPr"))
        if rpr is not None:
            run.append(copy.deepcopy(rpr))
    t = etree.SubElement(run, _w("t"))
    t.text = value
    t.set(f"{{{XML_NS}}}space", "preserve")
    return run


def _replace_runs(members: list, result_runs: list, value: str) -> None:
    """Put the field's text where the field was: one run, formatted like its old result."""
    like = next((r for r in result_runs if r.find(_w("t")) is not None), members[0])
    first = members[0]
    parent = first.getparent()
    parent.insert(parent.index(first), _new_run(like, value))
    for run in members:
        p = run.getparent()
        if p is not None:
            p.remove(run)


def _clean_settings(z: dict[str, bytes]) -> None:
    """Drop the mail-merge link to his workbook, so Word opens the report without asking about it."""
    s = z.get("word/settings.xml")
    if s:
        root = etree.fromstring(s)
        for mm in root.findall(_w("mailMerge")):
            root.remove(mm)
        z["word/settings.xml"] = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    rels = z.get("word/_rels/settings.xml.rels")
    if rels:
        root = etree.fromstring(rels)
        for rel in list(root):
            if "mailMerge" in (rel.get("Type") or "") or "recipientData" in (rel.get("Type") or ""):
                root.remove(rel)
        z["word/_rels/settings.xml.rels"] = etree.tostring(root, xml_declaration=True, encoding="UTF-8",
                                                           standalone=True)


def _read(docx: bytes) -> tuple[dict[str, bytes], list[zipfile.ZipInfo]]:
    with zipfile.ZipFile(io.BytesIO(docx)) as z:
        infos = z.infolist()
        return {i.filename: z.read(i.filename) for i in infos}, infos


def _write(parts: dict[str, bytes], infos: list[zipfile.ZipInfo]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        names = [i.filename for i in infos] + [n for n in parts if n not in {i.filename for i in infos}]
        for name in names:
            if name in parts:
                z.writestr(name, parts[name])
    return out.getvalue()


@dataclass
class Filled:
    content: bytes
    unknown: list[str]          # names the template asks for that the program doesn't have
    used: set[str]


def fill(template: bytes, values: Values, letterhead: bytes | None | bool = False,
         stamp: bytes | None = None) -> Filled:
    """The template with this case's values put in. letterhead: the firm's picture to print it on; None
    to take the template's letterhead out (pre-printed paper); False to leave the template as it is.
    stamp: the firm's stamp, put in place of the template's own stamp wherever it appears."""
    if not zipfile.is_zipfile(io.BytesIO(template)):
        raise ValueError("The template isn't a Word (.docx) file.")
    parts, infos = _read(template)
    filler = Filler(values)
    values.unknown.clear()
    for name in list(parts):
        if PARTS.match(name):
            root = etree.fromstring(parts[name])
            _place_pictures(parts, name, root, values.images)
            filler.fill_part(root)
            parts[name] = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    _stamp_photo_pages(parts)
    _clean_settings(parts)
    content = _write(parts, infos)
    if letterhead is not False:
        content = apply_letterhead(content, letterhead or None)
    if stamp:
        content = apply_stamp(content, stamp)
    return Filled(content, sorted(values.unknown, key=str.lower), filler.used)


# ---------------------------------------------------------------- photos and maps

@dataclass
class Picture:
    data: bytes             # JPEG
    width: int
    height: int
    caption: str = ""


PICTURE_TAGS = {"photos": 2, "cover_photos": 2, "location_maps": 1, "jantri_screenshots": 1, "stamp": 1}
STAMP_W = int(2.5 * 360000)        # a {stamp} is printed 2.5 cm wide, about the size of his
STAMP_FOOT = int(0.5 * 360000)      # the photo pages' stamp ends this far above the foot of the paper
PHOTO_BOX = 0.75            # a photo's box is three quarters as tall as wide, like his 8.7 x 6.5 cm photos
MAP_MAX_H = 17 * 360000     # a map is at most 17 cm tall
GAP = int(0.3 * 360000)


def _text_width(root, p) -> int:
    """The width text has where the paragraph is: its table cell's width, else the page less margins."""
    tc = next(p.iterancestors(_w("tc")), None)
    if tc is not None:
        w = tc.find(f"{_w('tcPr')}/{_w('tcW')}")
        if w is not None and w.get(_w("type")) == "dxa" and int(w.get(_w("w"), "0")) > 1000:
            return int(w.get(_w("w"))) * 635
    following = p.xpath("following::w:sectPr", namespaces={"w": W})
    sect = following[0] if following else root.find(f".//{_w('sectPr')}")
    if sect is not None:
        size, mar = sect.find(_w("pgSz")), sect.find(_w("pgMar"))
        if size is not None and mar is not None:
            twips = int(size.get(_w("w"), "11906")) - int(mar.get(_w("left"), "1440")) - int(mar.get(_w("right"), "1440"))
            return max(twips, 2000) * 635
    return 17 * 360000


def _page_centre_shift(root, p) -> int:
    """How far the middle of the paper is from the middle of the text (his left margin is the wider)."""
    if next(p.iterancestors(_w("tc")), None) is not None:
        return 0
    following = p.xpath("following::w:sectPr", namespaces={"w": W})
    mar = following[0].find(_w("pgMar")) if following else None
    return (int(mar.get(_w("right"), "0")) - int(mar.get(_w("left"), "0"))) * 635 // 2 if mar is not None else 0


def _fit_rows(root, p, box_w: int, box_h: int, captions: bool) -> tuple[int, int]:
    """Photos a few millimetres too tall leave a page with one row fewer. Where trimming their size by up
    to 15% gets the extra row in (under the heading, above the stamp at the foot), that is done."""
    following = p.xpath("following::w:sectPr", namespaces={"w": W})
    sect = following[0] if following else root.find(f".//{_w('sectPr')}")
    size = sect.find(_w("pgSz")) if sect is not None else None
    mar = sect.find(_w("pgMar")) if sect is not None else None
    if size is None or mar is None or next(p.iterancestors(_w("tc")), None) is not None:
        return box_w, box_h
    twips = lambda el, name, d: abs(int(el.get(_w(name), d))) * 635  # noqa: E731
    foot = max(twips(mar, "bottom", "1440"), STAMP_FOOT + int(2.2 * 360000))
    room = twips(size, "h", "16838") - twips(mar, "top", "1440") - foot - int(0.9 * 360000)    # the heading
    extra = int((0.7 if captions else 0.17) * 360000)                    # the space, or caption, under a row
    rows = -(-room // (box_h + extra))
    fitted = room // rows - extra
    if fitted >= box_h or fitted < box_h * 0.85:
        return box_w, box_h
    return min(box_w, int(fitted / PHOTO_BOX)), fitted


def _fit(pic: Picture, box_w: int, box_h: int) -> tuple[int, int]:
    """The picture as large as fits the box, never cut and never stretched."""
    scale = min(box_w / pic.width, box_h / pic.height)
    return int(pic.width * scale), int(pic.height * scale)


def _drawing_xml(rid: str, n: int, cx: int, cy: int) -> str:
    return (f'<w:r xmlns:w="{W}"><w:drawing><wp:inline xmlns:wp="{WP}" distT="0" distB="0" distL="0" distR="0">'
            f'<wp:extent cx="{cx}" cy="{cy}"/><wp:docPr id="{n}" name="Photo {n}"/>'
            f'<wp:cNvGraphicFramePr><a:graphicFrameLocks xmlns:a="{A_NS}" noChangeAspect="1"/></wp:cNvGraphicFramePr>'
            f'<a:graphic xmlns:a="{A_NS}"><a:graphicData uri="{PIC}"><pic:pic xmlns:pic="{PIC}">'
            f'<pic:nvPicPr><pic:cNvPr id="{n}" name="photo{n}.jpeg"/><pic:cNvPicPr/></pic:nvPicPr>'
            f'<pic:blipFill><a:blip xmlns:r="{R_NS}" r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
            f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
            f'<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic></a:graphicData></a:graphic>'
            f'</wp:inline></w:drawing></w:r>')


def _para(inner: str, after: int = 60, keep_next: bool = False) -> str:
    keep = "<w:keepNext/>" if keep_next else ""
    return (f'<w:p xmlns:w="{W}"><w:pPr>{keep}<w:spacing w:before="0" w:after="{after}" w:line="240" w:lineRule="auto"/>'
            f'<w:ind w:left="0" w:right="0" w:firstLine="0"/><w:jc w:val="center"/>'
            f'</w:pPr>{inner}</w:p>')


def _caption(text: str) -> str:
    from xml.sax.saxutils import escape
    return (f'<w:r xmlns:w="{W}"><w:rPr><w:sz w:val="18"/></w:rPr><w:t xml:space="preserve">{escape(text)}</w:t></w:r>')


BOX_MARK = "_vrbox_"
AT_MARK = "_vrat_"


def _is_floater(el) -> bool:
    """A run holding only a floating picture: his stamp or a pen mark placed beside a photo."""
    return (el.tag == _w("r") and bool(el.xpath(".//*[local-name()='anchor']"))
            and not "".join(t.text or "" for t in el.iter(_w("t"))).strip()
            and not any(_is_photo(d) for d in el.iter(_w("drawing"))))


def _note_floater_places(root) -> None:
    """His photo pages hold the photos and a stamp per page in one paragraph. Before the photos go, a
    hidden bookmark before each stamp notes how many photos came before it, so each stamp can go back
    beside the same photo, and so on the same page."""
    n = 5000
    for p in root.iter(_w("p")):
        runs = p.findall(_w("r"))
        if not any(_is_photo(d) for r in runs for d in r.iter(_w("drawing"))):
            continue
        count = 0
        for r in runs:
            if any(_is_photo(d) and d.xpath(".//*[local-name()='pic']") for d in r.iter(_w("drawing"))):
                count += 1
            elif _is_floater(r):
                n += 1
                r.addprevious(etree.fromstring(f'<w:bookmarkStart xmlns:w="{W}" w:id="{n}" w:name="{AT_MARK}{count}"/>'))
                r.addprevious(etree.fromstring(f'<w:bookmarkEnd xmlns:w="{W}" w:id="{n}"/>'))
_MOVE_FLOATERS = "{urn:valuation}floaters"


PHOTO_TABLE = "Site photographs"


def _stamp_photo_pages(parts: dict[str, bytes]) -> None:
    """One stamp on every photo page, however many photos the case has. His photo pages (with the map page)
    are the last section of the report, stamped by hand near the foot of each page; here the stamp goes in
    that section's footer instead and the hand-placed ones there go. A template whose photos aren't in a
    section of their own, or aren't stamped, keeps its stamps where they are."""
    doc_name = "word/document.xml"
    old = stamp_picture(parts)
    root = etree.fromstring(parts[doc_name])
    body = root.find(_w("body"))
    table = next((t for t in root.iter(_w("tbl"))
                  if any(c.get(_w("val")) == PHOTO_TABLE for c in t.findall(f"{_w('tblPr')}/{_w('tblCaption')}"))), None)
    if old is None or body is None or table is None or table.getparent() is not body:
        return
    blocks = list(body)
    ends = [i for i, b in enumerate(blocks) if b.tag == _w("sectPr") or b.find(f"{_w('pPr')}/{_w('sectPr')}") is not None]
    at = blocks.index(table)
    before, after = [i for i in ends if i < at], [i for i in ends if i > at]
    if not before or not after:
        return
    sect_of = lambda i: blocks[i] if blocks[i].tag == _w("sectPr") else blocks[i].find(f"{_w('pPr')}/{_w('sectPr')}")  # noqa: E731
    sect = sect_of(after[0])
    if sect.find(_w("titlePg")) is not None:
        return
    stamps = [d for b in blocks[before[-1] + 1:after[0] + 1] for d in b.iter(_w("drawing"))
              if d.xpath("./*[local-name()='anchor']")
              and any(_media_of(parts, doc_name, x.get(f"{{{R_NS}}}embed")) == old for x in d.iter(f"{{{A_NS}}}blip"))]
    if not stamps:
        return
    # the footer these pages have now: their own, or the one carried on from an earlier section
    rels = etree.fromstring(parts["word/_rels/document.xml.rels"])
    target = {r.get("Id"): r.get("Target", "").lstrip("/").removeprefix("word/") for r in rels}
    ref = lambda s: next((f for f in s.findall(_w("footerReference")) if f.get(_w("type")) == "default"), None)  # noqa: E731
    current = next((ref(s) for s in [sect, *(sect_of(i) for i in reversed(before))] if ref(s) is not None), None)
    source = "word/" + target.get(current.get(f"{{{R_NS}}}id"), "") if current is not None else ""
    k = 90
    while f"word/footer{k}.xml" in parts:
        k += 1
    name, rels_name = f"word/footer{k}.xml", f"word/_rels/footer{k}.xml.rels"
    if source in parts:
        foot = etree.fromstring(parts[source])
        source_rels = source.replace("word/", "word/_rels/") + ".rels"
        foot_rels = etree.fromstring(parts[source_rels]) if source_rels in parts else None
    else:
        foot, foot_rels = etree.fromstring(f'<w:ftr xmlns:w="{W}"/>'), None
    if foot_rels is None:
        foot_rels = etree.Element(f"{{{PKG_RELS}}}Relationships")
    rel = etree.SubElement(foot_rels, f"{{{PKG_RELS}}}Relationship")
    rel.set("Id", "rIdStamp")
    rel.set("Type", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image")
    rel.set("Target", old.removeprefix("word/"))
    if next(foot.iter(_w("p")), None) is None:
        etree.SubElement(foot, _w("p"))
    page = sect.find(_w("pgSz"))
    page_w, page_h = (int(page.get(_w(a), d)) * 635 if page is not None else int(d) * 635
                      for a, d in (("w", "11906"), ("h", "16838")))
    cx, cy = _extent(stamps[0])
    foot_stamp = etree.fromstring(etree.tostring(stamps[0]))
    for blip in foot_stamp.iter(f"{{{A_NS}}}blip"):
        blip.set(f"{{{R_NS}}}embed", "rIdStamp")
    for tag, pos in (("positionH", (page_w - cx) * 2 // 3), ("positionV", page_h - cy - STAMP_FOOT)):
        el = next(foot_stamp.iter(f"{{{WP}}}{tag}"), None)
        if el is None:
            return
        for c in list(el):
            el.remove(c)
        el.set("relativeFrom", "page")
        etree.SubElement(el, f"{{{WP}}}posOffset").text = str(pos)
    run = etree.SubElement(next(foot.iter(_w("p"))), _w("r"))
    run.append(foot_stamp)
    for d in stamps:
        r = d.getparent()
        r.remove(d)
    parts[name] = etree.tostring(foot, xml_declaration=True, encoding="UTF-8", standalone=True)
    parts[rels_name] = etree.tostring(foot_rels, xml_declaration=True, encoding="UTF-8", standalone=True)
    rel = etree.SubElement(rels, f"{{{PKG_RELS}}}Relationship")
    rel.set("Id", f"rIdFooter{k}")
    rel.set("Type", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer")
    rel.set("Target", f"footer{k}.xml")
    parts["word/_rels/document.xml.rels"] = etree.tostring(rels, xml_declaration=True, encoding="UTF-8", standalone=True)
    ct = etree.fromstring(parts["[Content_Types].xml"])
    over = etree.SubElement(ct, f"{{{CT}}}Override")
    over.set("PartName", f"/{name}")
    over.set("ContentType", "application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml")
    parts["[Content_Types].xml"] = etree.tostring(ct, xml_declaration=True, encoding="UTF-8", standalone=True)
    mine = ref(sect)
    if mine is None:
        mine = etree.Element(_w("footerReference"))
        mine.set(_w("type"), "default")
        sect.insert(len(sect.findall(_w("headerReference"))), mine)
    mine.set(f"{{{R_NS}}}id", f"rIdFooter{k}")
    parts[doc_name] = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def _box_mark(p) -> tuple[int, int] | None:
    """The picture size (EMU) kept in a marker paragraph's hidden bookmark, if it has one."""
    for b in p.iter(_w("bookmarkStart")):
        m = re.fullmatch(re.escape(BOX_MARK) + r"(\d+)_(\d+)", b.get(_w("name"), ""))
        if m and int(m.group(1)) > 0 and int(m.group(2)) > 0:
            return int(m.group(1)) * 36000, int(m.group(2)) * 36000
    return None


def _place_pictures(parts: dict[str, bytes], part: str, root, images: dict[str, list[Picture]]) -> None:
    """Each paragraph holding only {photos}, {cover_photos} or {location_maps} becomes those pictures: a
    borderless table of them, captions underneath. With nothing to show, the paragraph goes."""
    targets = []
    for p in root.iter(_w("p")):
        text = "".join(t.text or "" for t in p.iter(_w("t"))).strip()
        m = TAG.fullmatch(text)
        if m and m.group(1).lower() in PICTURE_TAGS:
            targets.append((p, m.group(1).lower()))
    if not targets:
        return
    rels_name = part.replace("word/", "word/_rels/") + ".rels"
    rels = etree.fromstring(parts[rels_name]) if rels_name in parts else etree.Element(f"{{{PKG_RELS}}}Relationships")
    ids = [int(x) for x in root.xpath("//wp:docPr/@id", namespaces={"wp": WP}) if str(x).isdigit()]
    n = max(ids, default=0) + 1000
    stored: dict[int, str] = {}                   # the same photo on the cover and photo pages: stored once
    kinds: set[str] = set()
    count = sum(1 for k in parts if k.startswith("word/media/photo"))

    def rid_for(pic: Picture) -> str:
        nonlocal count
        if id(pic) not in stored:
            count += 1
            ext = image_kind(pic.data) or "jpeg"
            kinds.add(ext)
            parts[f"word/media/photo{count}.{ext}"] = pic.data
            rel = etree.SubElement(rels, f"{{{PKG_RELS}}}Relationship")
            rel.set("Id", f"rIdPhoto{count}")
            rel.set("Type", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image")
            rel.set("Target", f"media/photo{count}.{ext}")
            stored[id(pic)] = f"rIdPhoto{count}"
        return stored[id(pic)]

    for p, tag in targets:
        pics = images.get(tag) or []
        parent = p.getparent()
        if not pics:
            if parent.tag == _w("tc") and len(parent.findall(_w("p"))) == 1:
                for r in p.findall(_w("r")):
                    p.remove(r)                   # a cell must keep a paragraph
            else:
                parent.remove(p)
            continue
        if tag == "stamp":                       # in the line itself, where he put it
            for r in p.findall(_w("r")):
                p.remove(r)
            n += 1
            cx, cy = _fit(pics[0], STAMP_W, STAMP_W)
            p.append(etree.fromstring(_drawing_xml(rid_for(pics[0]), n, cx, cy)))
            continue
        across = PICTURE_TAGS[tag] if tag != "cover_photos" else min(PICTURE_TAGS[tag], len(pics))
        width = _text_width(root, p)
        col = width // across
        box_w = col - (GAP if across > 1 else 0)
        box_h = int(box_w * PHOTO_BOX) if across > 1 or tag == "cover_photos" else MAP_MAX_H
        if tag == "cover_photos" and across == 1:
            box_w, box_h = int(width * 0.55), int(width * 0.55 * PHOTO_BOX)
        his = _box_mark(p)
        if his:                                  # the size his own report gave these pictures
            box_w = min(box_w, his[0])
            box_h = his[1] if across == 1 else min(his[1], int(box_w * PHOTO_BOX))
        if tag == "photos":                      # a whole number of rows on a page, clear of the stamp
            box_w, box_h = _fit_rows(root, p, box_w, box_h, any(pic.caption for pic in pics))
        if across > 1:
            box_w = min(box_w, int(box_h / PHOTO_BOX))
            col = min(col, box_w + GAP)          # the pair stays together in the middle of the page
        rows = []
        for i in range(0, len(pics), across):
            cells = []
            for pic in pics[i:i + across]:
                n += 1
                cx, cy = _fit(pic, box_w, box_h)
                body = _para(_drawing_xml(rid_for(pic), n, cx, cy), after=20 if pic.caption else 80,
                             keep_next=bool(pic.caption))
                if pic.caption:
                    body += _para(_caption(pic.caption), after=80)
                cells.append(f'<w:tc><w:tcPr><w:tcW w:w="{col // 635}" w:type="dxa"/></w:tcPr>{body}</w:tc>')
            while len(cells) < across:
                cells.append(f'<w:tc><w:tcPr><w:tcW w:w="{col // 635}" w:type="dxa"/></w:tcPr>{_para("")}</w:tc>')
            rows.append('<w:tr><w:trPr><w:cantSplit/></w:trPr>' + "".join(cells) + "</w:tr>")
        place = '<w:jc w:val="center"/>'
        shift = _page_centre_shift(root, p)
        if across > 1 and shift:                 # centred on the paper, not between his uneven margins
            place = f'<w:tblInd w:w="{((width - col * across) // 2 + shift) // 635}" w:type="dxa"/>'
        none = "".join(f'<w:{b} w:val="nil"/>' for b in ("top", "left", "bottom", "right", "insideH", "insideV"))
        table = etree.fromstring(
            f'<w:tbl xmlns:w="{W}"><w:tblPr><w:tblW w:w="{col * across // 635}" w:type="dxa"/>{place}'
            f'<w:tblBorders>{none}</w:tblBorders><w:tblLayout w:type="fixed"/>'
            f'<w:tblCellMar><w:left w:w="0" w:type="dxa"/><w:right w:w="0" w:type="dxa"/></w:tblCellMar>'
            + (f'<w:tblCaption w:val="{PHOTO_TABLE}"/>' if tag == "photos" else "") + '</w:tblPr>'
            f'<w:tblGrid>{"".join(f"<w:gridCol w:w='{col // 635}'/>" for _ in range(across))}</w:tblGrid>'
            + "".join(rows) + "</w:tbl>")
        floaters, at = [], 0
        for el in list(p):
            name = el.get(_w("name"), "") if el.tag == _w("bookmarkStart") else ""
            if name.startswith(AT_MARK) and name[len(AT_MARK):].isdigit():
                at = int(name[len(AT_MARK):])
            elif el.tag == _w("r") and el.xpath(".//*[local-name()='anchor']"):
                floaters.append((at, el))
        cell_paras = [tc.find(_w("p")) for tc in table.iter(_w("tc"))][:len(pics)]
        for at, r in floaters:           # his stamp beside the photo it was next to, so on the same page
            if cell_paras:
                cell_paras[max(0, min(at - 1, len(cell_paras) - 1))].append(r)
        idx = parent.index(p)
        # the heading above goes over the page with its pictures, with any empty lines between them
        chain, before = [], p.getprevious()
        while before is not None and before.tag == _w("p") and len(chain) < 4:
            chain.append(before)
            if "".join(before.itertext()).strip():
                break
            before = before.getprevious()
        if chain and "".join(chain[-1].itertext()).strip():
            for el in chain:
                ppr = el.find(_w("pPr"))
                if ppr is None:
                    ppr = etree.Element(_w("pPr"))
                    el.insert(0, ppr)
                if ppr.find(_w("keepNext")) is None:
                    style = ppr.find(_w("pStyle"))
                    ppr.insert(1 if style is not None and ppr.index(style) == 0 else 0, etree.Element(_w("keepNext")))
        parent.remove(p)
        parent.insert(idx, table)
        after = table.getnext()
        while after is not None and after.tag in (_w("bookmarkStart"), _w("bookmarkEnd")):   # not content
            after = after.getnext()
        if parent.tag == _w("tc") or after is None or after.tag != _w("p"):
            parent.insert(idx + 1, etree.fromstring(_para("", after=0)))   # Word wants a paragraph after a table
    parts[rels_name] = etree.tostring(rels, xml_declaration=True, encoding="UTF-8", standalone=True)
    if stored:
        ct = etree.fromstring(parts["[Content_Types].xml"])
        for ext in kinds:
            if not any(d.get("Extension", "").lower() == ext for d in ct):
                el = etree.SubElement(ct, f"{{{CT}}}Default")
                el.set("Extension", ext)
                el.set("ContentType", f"image/{ext}")
        parts["[Content_Types].xml"] = etree.tostring(ct, xml_declaration=True, encoding="UTF-8", standalone=True)


# ---------------------------------------------------------------- what a template uses

def names_used(template: bytes) -> tuple[set[str], set[str]]:
    """(merge field names, {tag} names) a template asks for."""
    merge, tags = set(), set()
    parts, _ = _read(template)
    for name, data in parts.items():
        if not PARTS.match(name):
            continue
        text = data.decode("utf-8", "ignore")
        for code in re.findall(r'w:instr="([^"]*)"', text) + re.findall(r"<w:instrText[^>]*>([^<]*)<", text):
            for m in re.finditer(r"MERGEFIELD\s+(?:\"|&quot;|\u201c)?([^\s\"\\&\u201d]+)", code):
                merge.add(m.group(1).strip("\u00ab\u00bb"))
        root = etree.fromstring(data)
        for p in root.iter(_w("p")):
            ptext = "".join(t.text or "" for t in p.iter(_w("t")))
            tags.update(m.group(1) for m in TAG.finditer(ptext))
    return merge, tags


def unknown_names(template: bytes, values: Values) -> list[str]:
    merge, tags = names_used(template)
    out = {n for n in merge if not values.knows(n)}
    out |= {n for n in tags if ("." in n and n.split(".")[0] not in values.tables)
            or ("." not in n and not values.knows(n))}
    return sorted(out, key=str.lower)


# ---------------------------------------------------------------- turning one of his reports into a template

def template_from_report(report: bytes, remove_pictures: bool = True) -> tuple[bytes, int]:
    """One of his finished Word reports as a template: each merge field's old result becomes «Name» (so the
    template holds none of that client's values), the link to the workbook goes, and the photos in the body
    are taken out. Returns the template and how many merge fields it has. Text he typed by hand stays: he
    tidies that in Word."""
    if not zipfile.is_zipfile(io.BytesIO(report)):
        raise ValueError("That isn't a Word (.docx) file. Old .doc files: open in Word and save as .docx first.")
    parts, infos = _read(report)
    count = 0
    for name in list(parts):
        if not PARTS.match(name):
            continue
        root = etree.fromstring(parts[name])
        count += _placeholder_results(root)
        if remove_pictures and name == "word/document.xml":
            _remove_pictures(root)
        parts[name] = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    _clean_settings(parts)
    if remove_pictures:
        _drop_unused(parts, "word/document.xml")
    if count == 0 and not any(TAG.search(etree.fromstring(parts[n]).xpath("string()"))
                              for n in parts if PARTS.match(n)):
        raise ValueError("That Word file has no merge fields or {tags}, so there would be nothing to fill.")
    return _write(parts, infos), count


def _placeholder_results(root) -> int:
    """Replace each top-level merge or IF field's shown result with «Name» / its first «Name»."""
    count = 0
    stack: list[dict] = []
    for run in list(root.iter(_w("r"))):
        fc = run.find(_w("fldChar"))
        if fc is not None:
            kind = fc.get(_w("fldCharType"))
            if kind == "begin":
                stack.append({"code": [], "sep": False, "result": [], "nested": []})
            elif kind == "separate" and stack:
                stack[-1]["sep"] = True
            elif kind == "end" and stack:
                frame = stack.pop()
                code = "".join(frame["code"]).strip()
                if stack:
                    stack[-1]["nested"].append(code)
                    if not stack[-1]["sep"]:
                        stack[-1]["code"].append(" ")
                    continue
                word = code.split(None, 1)[0].upper() if code else ""
                if word in ("MERGEFIELD", "IF") and frame["result"]:
                    m = re.search(r'MERGEFIELD\s+"?\u201c?([^\s"\\\u201d]+)', " ".join([code, *frame["nested"]]))
                    label = f"\u00ab{m.group(1)}\u00bb" if m else "\u00abIF\u00bb"
                    ts = [t for r in frame["result"] for t in r.iter(_w("t"))]
                    if ts:
                        ts[0].text = label
                        for t in ts[1:]:
                            t.text = ""
                    count += 1
            continue
        if stack:
            top = stack[-1]
            if top["sep"]:
                top["result"].append(run)
            else:
                top["code"].extend(i.text or "" for i in run.iter(_w("instrText")))
    for fs in root.iter(_w("fldSimple")):
        m = re.search(r'MERGEFIELD\s+"?([^\s"\\]+)', fs.get(_w("instr"), ""))
        if m:
            ts = list(fs.iter(_w("t")))
            if ts:
                ts[0].text = f"\u00ab{m.group(1)}\u00bb"
                for t in ts[1:]:
                    t.text = ""
            count += 1
    return count


PKG_RELS = "http://schemas.openxmlformats.org/package/2006/relationships"
CT = "http://schemas.openxmlformats.org/package/2006/content-types"


def _drop_unused(parts: dict[str, bytes], part: str) -> None:
    """Take out the pictures and pen marks a part no longer shows, so they don't stay inside the file."""
    rels_name = part.replace("word/", "word/_rels/") + ".rels"
    if rels_name not in parts:
        return
    text = parts[part].decode("utf-8", "ignore")
    rels = etree.fromstring(parts[rels_name])
    gone = []
    for rel in list(rels):
        kind = rel.get("Type", "")
        if not (kind.endswith("/image") or kind.endswith("/customXml") and "ink" in rel.get("Target", "")
                or "ink" in kind.lower()):
            continue
        if f'"{rel.get("Id")}"' in text or rel.get("TargetMode") == "External":
            continue
        rels.remove(rel)
        gone.append("word/" + rel.get("Target").lstrip("/").removeprefix("word/"))
    parts[rels_name] = etree.tostring(rels, xml_declaration=True, encoding="UTF-8", standalone=True)
    still = b"".join(v for k, v in parts.items() if k.endswith(".rels"))
    ct = etree.fromstring(parts["[Content_Types].xml"])
    for target in gone:
        if Path(target).name.encode() in still:
            continue                    # another part still uses it
        parts.pop(target, None)
        parts.pop(target.replace("word/ink/", "word/ink/_rels/") + ".rels", None)
        for o in list(ct):
            if o.get("PartName") == "/" + target:
                ct.remove(o)
    parts["[Content_Types].xml"] = etree.tostring(ct, xml_declaration=True, encoding="UTF-8", standalone=True)


MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
PIC = "http://schemas.openxmlformats.org/drawingml/2006/picture"


CM = 360000           # EMU in a centimetre


def _extent(el) -> tuple[int, int]:
    ext = el.xpath(".//*[local-name()='extent']")
    return (int(ext[0].get("cx", 0)), int(ext[0].get("cy", 0))) if ext else (0, 0)


def _is_photo(el) -> bool:
    """A client's photo, map or sketch: a picture at least 3 cm each way. Small pictures (his stamp and
    signature) and long strips (a letterhead) are part of the layout and stay."""
    if el.xpath(".//*[local-name()='contentPart']"):
        return True                                       # pen marks made on that report
    if not el.xpath(".//*[local-name()='pic']"):
        return False
    cx, cy = _extent(el)
    return min(cx, cy) >= 3 * CM and max(cx, cy) < 4 * min(cx, cy)


def _is_strip(el) -> bool:
    """A letterhead placed in the body: a picture at least 12 cm wide and five times wider than tall."""
    cx, cy = _extent(el)
    return bool(el.xpath(".//*[local-name()='pic']")) and cx >= 12 * CM and cy and cx >= 5 * cy


def _remove_pictures(root) -> None:
    """The photos, maps and pen marks of the report it came from; text boxes (which can hold fields), his
    stamp and the letterhead stay. Where that report's pictures were, a paragraph with {cover_photos},
    {location_maps} or {photos} is put, so the next case's pictures go in the same places: a full-width
    picture is the Jantri screenshot when it's wide and short (his are about 18 x 7 cm) and otherwise the
    map, one near the start is on the cover, and the rest are site photos."""
    body = root.find(_w("body"))
    blocks = list(body) if body is not None else []
    _note_floater_places(root)
    marked: set[str] = set()
    emptied = []
    for el in list(root.iter(_w("drawing"), _w("pict"))):
        if el.getparent() is None:      # already went with an outer picture
            continue
        if el.xpath(".//*[local-name()='txbx' or local-name()='textbox']") or not _is_photo(el):
            continue
        p = next(el.iterancestors(_w("p")), None)
        if el.xpath(".//*[local-name()='pic']") and p is not None:
            cx, cy = _extent(el)
            block = next((b for b in [p, *p.iterancestors()] if b.getparent() is body), None)
            if cx >= 15 * CM:
                kind = "jantri_screenshots" if cy * 2 < cx else "location_maps"
            elif block is not None and blocks.index(block) < len(blocks) * 0.15:
                kind = "cover_photos"
            else:
                kind = "photos"
            if kind not in marked:
                marked.add(kind)
                # his picture's size goes with the marker, in a hidden bookmark (Word keeps it when the
                # template is edited), so the next case's pictures come out the size his were
                size = f"{BOX_MARK}{cx // 36000}_{cy // 36000}"          # millimetres
                marker = etree.fromstring(f'<w:p xmlns:w="{W}"><w:pPr><w:jc w:val="center"/></w:pPr>'
                                          f'<w:bookmarkStart w:id="{900 + len(marked)}" w:name="{size}"/>'
                                          f'<w:r><w:t>{{{kind}}}</w:t></w:r>'
                                          f'<w:bookmarkEnd w:id="{900 + len(marked)}"/></w:p>')
                p.addnext(marker)
                marker.set(_MOVE_FLOATERS, "1")
            emptied.append(p)            # the photo's own paragraph, left empty, goes too (a blank line)
        target = el
        anc = el.getparent()
        while anc is not None and anc.tag != f"{{{MC}}}AlternateContent":
            anc = anc.getparent()
        if anc is not None:
            target = anc
        parent = target.getparent()
        if parent is not None:
            parent.remove(target)
    for p in emptied:                   # a stamp or pen mark floating beside his photo goes with the marker
        nxt = p.getnext()
        if p.getparent() is None or nxt is None or nxt.get(_MOVE_FLOATERS) is None:
            continue
        for el in list(p):
            if _is_floater(el) or (el.tag == _w("bookmarkStart") and el.get(_w("name"), "").startswith(AT_MARK)):
                nxt.append(el)
    for m in root.iter(_w("p")):
        m.attrib.pop(_MOVE_FLOATERS, None)
    for p in emptied:                   # later photo paragraphs, now holding nothing
        if p.getparent() is None or p.find(f"{_w('pPr')}/{_w('sectPr')}") is not None:
            continue
        if "".join(p.itertext()).strip() or p.xpath(".//w:drawing|.//w:pict|.//w:br[@w:type='page']",
                                                    namespaces={"w": W}):
            continue
        p.getparent().remove(p)


# ---------------------------------------------------------------- a starting template from a format

def starting_template(view: fields.FormatView, settings: dict) -> bytes:
    """A plain Word template listing the format's sections and fields with their {tags}, to be dressed up
    in Word. Works for any format, his own copies included."""
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm, Pt

    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21.0), Cm(29.7)
    sec.top_margin, sec.bottom_margin, sec.left_margin, sec.right_margin = Cm(3.0), Cm(1.5), Cm(1.9), Cm(1.5)
    style = doc.styles["Normal"]
    style.font.name, style.font.size = "Calibri", Pt(10.5)

    def para(text: str = "", bold: bool = False, size: float | None = None, align=None):
        p = doc.add_paragraph()
        run = p.add_run(text)
        run.bold = bold
        if size:
            run.font.size = Pt(size)
        if align is not None:
            p.alignment = align
        p.paragraph_format.space_after = Pt(2)
        return p

    para("VALUATION REPORT", True, 16, WD_ALIGN_PARAGRAPH.CENTER)
    para("Ref. no. {ref_no}    Report date: {report_date}    Valuation date: {valuation_date}",
         align=WD_ALIGN_PARAGRAPH.CENTER)
    para()
    para("To,")
    para("{bank_name}, {branch} Branch, {bank_city}.")
    para()
    para("Under A/c.- {account_name}", True)
    para("SUB: Valuation of {property_class} {property_type} of {owner_name} situated at {unit_no}, {address1}, "
         "{address2}, {address3}, {locality}, {city}-{pincode}.")
    para("{cover_photos}", align=WD_ALIGN_PARAGRAPH.CENTER)

    values = doc.add_table(rows=0, cols=3)
    values.style = "Table Grid"
    for label, tag in (("Market value", "{market_value}"), ("Realisable value", "{realisable_value}"),
                       ("Distress sale value", "{distress_value}"), ("Jantri value", "{jantri_value}"),
                       ("Insurance value", "{insurance_value}")):
        row = values.add_row().cells
        row[0].text, row[1].text = label, ":"
        row[2].text = f"₹ {tag}/-"
    para("({market_value_words})")
    para()

    n = 0
    for key, title, flds in view.visible_sections():
        if key == "report":
            continue
        n += 1
        para(f"{n}. {title}", True, 12)
        table = doc.add_table(rows=0, cols=3)
        table.style = "Table Grid"
        for f in flds:
            row = table.add_row().cells
            row[0].text, row[1].text, row[2].text = view.label(f.name), ":", "{" + f.name + "}"
        for tname, tdef in fields.TABLES.items():
            if tdef.section == key:
                para(tdef.title, True)
                t = doc.add_table(rows=2, cols=len(tdef.cols) + 1)
                t.style = "Table Grid"
                t.rows[0].cells[0].text = "No."
                t.rows[1].cells[0].text = "{" + tname + ".n}"
                for i, c in enumerate(tdef.cols, 1):
                    t.rows[0].cells[i].text = c.label
                    t.rows[1].cells[i].text = "{" + f"{tname}.{c.name}" + "}"
        if key == "sheds":
            para("Buildings valued", True)
            t = doc.add_table(rows=2, cols=5)
            t.style = "Table Grid"
            for i, (h, tag) in enumerate((("No.", "n"), ("Description", "desc"), ("Area", "area"),
                                          ("Rate", "rate"), ("Amount", "amount"))):
                t.rows[0].cells[i].text = h
                t.rows[1].cells[i].text = "{shed_items." + tag + "}"
        para()

    para("Yours truly,")
    para("{stamp}")
    para("{valuer_name}", True)
    para("{valuer_capacity}")
    para("Regd. No. {registration_no}")
    from docx.enum.text import WD_BREAK
    for title, tag in (("Jantri rates (GARVI)", "{jantri_screenshots}"), ("Location", "{location_maps}"),
                       ("Photographs", "{photos}")):
        doc.paragraphs[-1].add_run().add_break(WD_BREAK.PAGE)
        para(title, True, 12)
        para(tag, align=WD_ALIGN_PARAGRAPH.CENTER)
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


# ---------------------------------------------------------------- letterhead

HEADER = re.compile(r"word/header\d*\.xml$")
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"


def image_size(data: bytes) -> tuple[int, int] | None:
    """Width and height of a PNG or JPEG, read from its header."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    if data[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            length = int.from_bytes(data[i + 2:i + 4], "big")
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                return int.from_bytes(data[i + 7:i + 9], "big"), int.from_bytes(data[i + 5:i + 7], "big")
            i += 2 + length
    return None


def image_kind(data: bytes) -> str | None:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:2] == b"\xff\xd8":
        return "jpeg"
    return None


def _header_pictures(parts: dict[str, bytes], body_strips: bool = True) -> list[tuple[str, str, str]]:
    """(part, relationship id, media part) of each letterhead picture: every picture in the headers, and
    letterhead strips in the body (his covers have one under "FROM")."""
    out = []
    for name in sorted(parts):
        in_header = bool(HEADER.match(name))
        if not in_header and not (body_strips and name == "word/document.xml"):
            continue
        rels_name = name.replace("word/", "word/_rels/") + ".rels"
        if rels_name not in parts:
            continue
        rels = {r.get("Id"): r for r in etree.fromstring(parts[rels_name])}
        root = etree.fromstring(parts[name])
        for drawing in root.iter(_w("drawing")):
            if not in_header and not _is_strip(drawing):
                continue
            for blip in drawing.iter(f"{{{A_NS}}}blip"):
                rid = blip.get(f"{{{R_NS}}}embed")
                rel = rels.get(rid)
                if rel is not None and rel.get("Type", "").endswith("/image") and rel.get("TargetMode") != "External":
                    item = (name, rid, "word/" + rel.get("Target").lstrip("/").removeprefix("word/"))
                    if item not in out:
                        out.append(item)
    return out


def header_picture(docx: bytes) -> bytes | None:
    """The letterhead picture of one of his reports: the first picture in its headers."""
    parts, _ = _read(docx)
    pics = _header_pictures(parts, body_strips=False)
    return parts.get(pics[0][2]) if pics else None


def apply_letterhead(docx: bytes, image: bytes | None) -> bytes:
    """Print the firm's letterhead the way his reports do: as the picture at the top of the first section's
    header. A template whose header already has a picture gets that picture swapped for this firm's
    letterhead (same width, height to suit); one without gets it added. image=None takes header pictures
    out, for printing on pre-printed letterhead paper."""
    parts, infos = _read(docx)
    pics = _header_pictures(parts)
    if image is None:
        for header, rid, _ in pics:
            root = etree.fromstring(parts[header])
            for blip in root.iter(f"{{{A_NS}}}blip"):
                if blip.get(f"{{{R_NS}}}embed") == rid:
                    drawing = next((a for a in blip.iterancestors(_w("drawing"))), None)
                    if drawing is not None and drawing.getparent() is not None:
                        drawing.getparent().remove(drawing)
            parts[header] = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
        return _write(parts, infos)
    kind, size = image_kind(image), image_size(image)
    if not kind or not size:
        raise ValueError("The letterhead has to be a PNG or JPEG picture.")
    if not pics:
        return _add_letterhead(docx, image)
    media = f"word/media/letterhead.{kind}"
    parts[media] = image
    ct = etree.fromstring(parts["[Content_Types].xml"])
    if not any(d.get("Extension", "").lower() == kind for d in ct):
        el = etree.SubElement(ct, f"{{{CT}}}Default")
        el.set("Extension", kind)
        el.set("ContentType", f"image/{kind}")
    parts["[Content_Types].xml"] = etree.tostring(ct, xml_declaration=True, encoding="UTF-8", standalone=True)
    for header, rid, _ in pics:
        rels_name = header.replace("word/", "word/_rels/") + ".rels"
        rels = etree.fromstring(parts[rels_name])
        for rel in rels:
            if rel.get("Id") == rid:
                rel.set("Target", f"media/letterhead.{kind}")
        parts[rels_name] = etree.tostring(rels, xml_declaration=True, encoding="UTF-8", standalone=True)
        root = etree.fromstring(parts[header])
        for blip in root.iter(f"{{{A_NS}}}blip"):
            if blip.get(f"{{{R_NS}}}embed") != rid:
                continue
            drawing = next((a for a in blip.iterancestors(_w("drawing"))), None)
            if drawing is None:
                continue
            # the picture keeps the box it had: as wide as it was, unless that would make it taller
            # (a taller strip under "FROM" pushes the cover onto a second page); then narrower instead
            exts = list(drawing.iter(f"{{{WP}}}extent", f"{{{A_NS}}}ext"))
            box = next(((int(e.get("cx", "0")), int(e.get("cy", "0"))) for e in exts if int(e.get("cx", "0"))), None)
            if box:
                w = box[0]
                h = round(w * size[1] / size[0])
                if box[1] and h > box[1] * 1.02:
                    h, w = box[1], round(box[1] * size[0] / size[1])
                for e in exts:
                    if int(e.get("cx", "0")):
                        e.set("cx", str(w))
                        e.set("cy", str(h))
        parts[header] = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    return _write(parts, infos)


def _media_of(parts: dict[str, bytes], part: str, rid: str) -> str | None:
    rels_name = part.replace("word/", "word/_rels/") + ".rels"
    if rels_name not in parts:
        return None
    for rel in etree.fromstring(parts[rels_name]):
        if rel.get("Id") == rid and rel.get("Type", "").endswith("/image") and rel.get("TargetMode") != "External":
            return "word/" + rel.get("Target").lstrip("/").removeprefix("word/")
    return None


def stamp_picture(parts: dict[str, bytes]) -> str | None:
    """The media file of the template's stamp: the small, roughly square picture (1.2 to 3.5 cm) it shows
    most often. His round stamp is 2.2 cm and appears on nearly every page; his signature is smaller or
    appears once, and loses to it."""
    seen: dict[str, int] = {}
    for name in parts:
        if not PARTS.match(name):
            continue
        root = etree.fromstring(parts[name])
        for drawing in root.iter(_w("drawing")):
            cx, cy = _extent(drawing)
            if not (1.2 * CM <= cx <= 3.5 * CM and 1.2 * CM <= cy <= 3.5 * CM and max(cx, cy) < 1.35 * min(cx, cy)):
                continue
            for blip in drawing.iter(f"{{{A_NS}}}blip"):
                media = _media_of(parts, name, blip.get(f"{{{R_NS}}}embed"))
                if media:
                    seen[media] = seen.get(media, 0) + 1
    return max(seen, key=seen.get) if seen else None


def apply_stamp(docx: bytes, image: bytes) -> bytes:
    """Put the firm's stamp in place of the template's: every picture showing the template's stamp shows
    this one instead, at the same width. A template without a stamp is left as it is ({stamp} places one)."""
    parts, infos = _read(docx)
    old = stamp_picture(parts)
    kind, size = image_kind(image), image_size(image)
    if old is None or not kind or not size:
        return docx
    new = f"word/media/firmstamp.{kind}"
    parts[new] = image
    ct = etree.fromstring(parts["[Content_Types].xml"])
    if not any(d.get("Extension", "").lower() == kind for d in ct):
        el = etree.SubElement(ct, f"{{{CT}}}Default")
        el.set("Extension", kind)
        el.set("ContentType", f"image/{kind}")
    parts["[Content_Types].xml"] = etree.tostring(ct, xml_declaration=True, encoding="UTF-8", standalone=True)
    for name in list(parts):
        if not PARTS.match(name):
            continue
        rels_name = name.replace("word/", "word/_rels/") + ".rels"
        if rels_name not in parts:
            continue
        rels = etree.fromstring(parts[rels_name])
        ids = set()
        for rel in rels:
            target = rel.get("Target", "")
            if rel.get("TargetMode") != "External" and "word/" + target.lstrip("/").removeprefix("word/") == old:
                rel.set("Target", new.removeprefix("word/"))
                ids.add(rel.get("Id"))
        if not ids:
            continue
        parts[rels_name] = etree.tostring(rels, xml_declaration=True, encoding="UTF-8", standalone=True)
        root = etree.fromstring(parts[name])
        for blip in root.iter(f"{{{A_NS}}}blip"):
            if blip.get(f"{{{R_NS}}}embed") not in ids:
                continue
            drawing = next(blip.iterancestors(_w("drawing")), None)
            if drawing is None:
                continue
            for ext in drawing.iter(f"{{{WP}}}extent", f"{{{A_NS}}}ext"):
                cx = int(ext.get("cx", "0"))
                if cx:
                    ext.set("cy", str(round(cx * size[1] / size[0])))
        parts[name] = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    still = b"".join(v for k, v in parts.items() if k.endswith(".rels"))
    if Path(old).name.encode() not in still:
        parts.pop(old, None)
        for o in list(ct):
            if o.get("PartName") == "/" + old:
                ct.remove(o)
        parts["[Content_Types].xml"] = etree.tostring(ct, xml_declaration=True, encoding="UTF-8", standalone=True)
    return _write(parts, infos)


def _add_letterhead(docx: bytes, image: bytes) -> bytes:
    """A template with no letterhead picture: add one at the top of the first section's header, as wide
    as the text."""
    from docx import Document

    doc = Document(io.BytesIO(docx))
    sec = doc.sections[0]
    h = sec.first_page_header if sec.different_first_page_header_footer else sec.header
    p = h.paragraphs[0].insert_paragraph_before() if h.paragraphs else h.add_paragraph()
    width = (sec.page_width or 7560310) - (sec.left_margin or 0) - (sec.right_margin or 0)
    p.add_run().add_picture(io.BytesIO(image), width=width)
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


# ---------------------------------------------------------------- PDF, through Word

class WordMissing(Exception):
    pass


def word_available() -> bool:
    try:
        import winreg
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"Word.Application"))
        return True
    except OSError:
        return False
    except ImportError:
        return False


def finish_in_word(docx_path: Path, pdf_path: Path | None, his: bool = False) -> None:
    """Open the filled report in Word (a separate, hidden copy of Word, so his open documents are left
    alone), bring the table of contents and page numbers up to date, save, and export the PDF. Word now
    and then finishes without writing the PDF and without saying so (seen right after another report):
    then it is tried once more, and failing that it is reported. his: the file has been through his hands,
    so in the contents only the page numbers are brought up to date, not any wording he changed there."""
    import time
    for attempt in range(2):
        _word_once(docx_path, pdf_path, his)
        if pdf_path is None:
            return
        for _ in range(20):
            if pdf_path.exists() and pdf_path.stat().st_size > 0:
                return
            time.sleep(0.25)
        time.sleep(1.5)
    raise RuntimeError("Word didn't write the PDF")


def _word_once(docx_path: Path, pdf_path: Path | None, his: bool = False) -> None:
    try:
        import pythoncom
        import win32com.client
    except ImportError as e:
        raise WordMissing("Word can't be reached from this program.") from e
    pythoncom.CoInitialize()
    word = None
    try:
        try:
            word = win32com.client.DispatchEx("Word.Application")
        except Exception as e:  # noqa: BLE001 - any COM failure means no usable Word
            raise WordMissing("Microsoft Word isn't installed, so only the Word file was made.") from e
        word.Visible = False
        word.DisplayAlerts = 0
        doc = word.Documents.Open(str(docx_path), ConfirmConversions=False, ReadOnly=False,
                                  AddToRecentFiles=False, Visible=False)
        try:
            for i in range(1, doc.TablesOfContents.Count + 1):
                toc = doc.TablesOfContents(i)
                toc.UpdatePageNumbers() if his else toc.Update()
            doc.Save()
            if pdf_path is not None:
                doc.ExportAsFixedFormat(str(pdf_path), 17, OpenAfterExport=False, OptimizeFor=0,
                                        Item=0,          # as it reads, without comments or change marks
                                        CreateBookmarks=1, DocStructureTags=True)
        finally:
            doc.Close(SaveChanges=0)
    finally:
        if word is not None:
            try:
                word.Quit()
            except Exception:  # noqa: BLE001
                pass
        pythoncom.CoUninitialize()
