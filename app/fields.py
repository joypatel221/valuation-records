"""The property form, as data, and the valuation arithmetic.

The fields, option lists and formulas follow the valuer's own Excel workbook (its "Data Entry",
"Value L&B" and "Flat_Office_Shop" sheets), so the numbers match what he used to get. Each field is
declared once here; the form, the saved record and the report templates all use these names.
Adding a field or changing a label for a new regulation is a one-line change, with no database
migration.

Two things are deliberately different from the workbook:
- Age is counted from the valuation date, not from today, so reopening an old case never changes
  its age, depreciation or Jantri value.
- Amounts in words are built here (no add-in), and "Nineteen" no longer runs into the next word.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, replace
from contextvars import ContextVar
from datetime import date

from . import formulas

SQFT_PER_SQM = 10.76391042
SQM_PER_SQYD = 0.83612736
UNITS = ["sq. m.", "sq. ft.", "sq. yd."]


@dataclass
class F:
    name: str
    label: str
    kind: str = "text"            # text, number, money, date, select, toggle, textarea, picklist
    options: list[str] = field(default_factory=list)
    suggest: list[str] = field(default_factory=list)   # free text with suggestions
    picks: list[str] = field(default_factory=list)     # picklist: phrases added to the text with one click
    joiner: str = ", "                                 # picklist: how picked phrases are joined
    help: str = ""
    default: str = ""
    show_if: tuple[str, str] | None = None             # (field, value or "a|b"): only shown for those values
    options_by: tuple[str, dict] | None = None         # (field, {value: [options]}): options depend on another field
    suggest_setting: str = ""                          # suggestions come from a comma-separated setting
    wide: bool = False
    needs_doc: str = ""                                # toggle: the document kind it asks for when switched on

    @property
    def control(self) -> str:
        """How the form shows it: a yes/no switch, a row of buttons for a few short choices, or a list."""
        if self.kind == "toggle":
            return "toggle"
        if self.kind == "select" and not self.options_by and len(self.options) <= 4 and \
                sum(len(o) for o in self.options) <= 44:
            return "segmented"
        return self.kind

    @property
    def size(self) -> str:
        """Width on the form's 4-column grid: s (a quarter), m (a half) or l (the full width)."""
        if self.wide or self.kind == "picklist":
            return "l"
        c = self.control
        if c in ("number", "money", "date"):
            return "s"
        if c == "segmented":
            chars = sum(len(o) + 3 for o in self.options)
            return "s" if chars <= 20 else "m" if chars <= 42 else "l"
        if c == "select":
            return "s" if max(len(o) for o in self.options) <= 16 else "m"
        return "m"


LB, COMP = "L&B", "Composite"
# the rate ranges quoted in the report: the valuer's workbook set the percentages and the rounding case by case
RANGE_ROUNDING = {"₹10": -1, "₹100": -2, "₹1,000": -3}
RATE_RANGE = (5, 10, "₹1,000")        # % below, % above, rounding, when the case doesn't say
LAND_RANGE = (5, 20, "₹1,000")
ONLY_LB, ONLY_COMP = ("report_type", LB), ("report_type", COMP)

PROPERTY_BY_CLASS = {
    "Residential": ["Flat", "Row House", "Bungalow", "Tenement", "Open Plot", "Plot", "Land", "Building", "House"],
    "Commercial": ["Shop", "Office", "Open Plot", "Plot", "Land", "Building"],
    "Industrial": ["Shed", "Property", "Open Plot", "Plot", "Land"],
    "Agricultural": ["Land", "Industry"],
    "Institutional": ["Building", "Land", "Plot"],
}
PROPERTY_TYPES = list(dict.fromkeys(p for ps in PROPERTY_BY_CLASS.values() for p in ps))
COMPOSITE_TYPES = {"Flat", "Shop", "Office"}
EXCLUDED_REASON = ("Value is not considered as BUA is within Building control line or Not approved but under "
                   "construction")


INDUSTRIAL_TYPES = {"Property", "Industry"}       # valued building by building with the shed table
ONLY_INDUSTRIAL = ("property_type", "Property|Industry")
MAX_SHED_ITEMS = 40
OPEN_LAND = {"Open Plot", "Plot", "Land"}

STRUCTURES = ["R.C.C. Frame Structure", "Brick Masonry Load Bearing Structure",
              "Industrial R.C.C. frame Str. with R.C.C. Roof Shed", "Industrial R.C.C. frame Str. with Sheet Roof Shed",
              "Industrial MS fabricated column frame Str. with Sheet Roof Shed",
              "Industrial Bk. M. L. B. structure with Sheet roof shed",
              "Industrial Bk. M. L. B. structure with R.C.C. roof shed"]
DOCUMENTS = ["Sale Deed", "Index-2", "Allotment letter", "Possession Letter", "Share certificate", "Approved Plan",
             "Commencement letter", "B.U. Permission", "N.A. Permission", "RERA Certificate", "VF-7&12", "VF-6",
             "VF-8A", "Sale agreement", "Tax bill", "Electric bill", "Society registration certificate",
             "Impact fee payment receipt", "Impact Plan By GRUDA", "Impact B.U. By GRUDA", "No Due Certificate",
             "NOC by Society", "Declaration for approval of additional construction.", "Declaration",
             "Allotment deed of land", "Construction Agreement", "LSR", "Zoning Certificate", "Lease deed",
             "GIDC Lease deed", "Office Order of GIDC", "Supplementary Lease deed", "Part Plan of TP/FP", "Form-F",
             "Form-D", "New Approved Plan", "Revised Approved Plan", "Property Card", "Mortgage Deed",
             "Parking Allotment letter", "D. M. Order", "Possession Receipt/Agreement", "Approved Plan-Detailed Plan",
             "Approved Plan-Lay out Plan", "City Survey Map", "etc."]
AMENITIES = ["Common Garden", "24 hr. common Security", "Intercom", "CCTV surveillance", "Children Play area",
             "Allotted Parking", "Badminton court", "Club House", "Swimming pool", "Fire fighting system installed",
             "Lift installed in Bungalow", "Enough Common Parking Space Available", "GIDC infrastructure",
             "Nothing Special", "Gym", "Meeting room", "PNG Line", "Gas detector", "Video door central security",
             "Smart card entry", "D.G. Set Power Backup", "VRV Central AC system",
             "Reception with Common Lounge/ waiting room", "Cricket Stadium", "Skating ring",
             "Water supply system with Pressure pump", "Common plot", "etc."]
PROS = ["Well-developed Society", "24 hr. Security service", "Firefighting system installed", "Lift facility available",
        "Allotted Parking space", "Hydraulic allotted Parking", "Common Swimming Pool",
        "Enough Common Parking Space Available", "Corner Plot", "Property situated Near Metro Line",
        "Property situated Near Metro Station", "Property situated Near BRTS Station",
        "Industrial Plot in GIDC with all required Amenities", "Property is on Ground floor",
        "Present usable Built up area is more than original Approved or Allotted BUA",
        "Advantage to use Additional extended Construction", "Advantage to use front margin area",
        "Enough Parking Space available", "Nothing Special", "Nothing"]
CONS = ["Poorly maintained Property", "No lift facility", "Top floor without lift facility", "Poorly maintained Building",
        "Not enough parking of Cars", "Nothing", "Nothing Special"]
CONS_ILLEGAL = [
    "Building is not built as per Approved Plan. Some violations in construction is noticed",
    "Violation of construction like Gallery cover, Orientation of Lift, Stair and Flat noticed",
    "No. of Flats are more than approved plan i.e. physically there are __ flats constructed instead of __ flats "
    "as per Approved Plan",
    "Additional construction noticed, which is not approved by Governing Authority",
    "B.U. permission is not taken by Owner/ Builder/ Society.",
    "Bank is Advised to take declaration from owner for approval and B.U. permission of existing or unauthorised "
    "construction from competent Authority by paying Impact fees under GRUDA rule or any other rule",
    "Bank is Advised to take declaration from owner to get B.U. permission of existing construction from competent "
    "authority by paying necessary fees.",
    "Approved Plan, commencement letter is not available.",
    "Change of use of Property is not approved or no revised Plan",
    "B.U. Permission is not available",
    "Property is not built as per Approved Plan, Gallery cover noticed",
    "Use of Building is converted from Residential to Commercial purpose by paying Impact fees under GRUDA Rule, "
    "but Land N.A. Status is still unchanged",
]
CIVIC = ["Hospital", "Bank", "School", "Temple", "Transportation", "Market", "Derasar"]

# Form 170 (rule 248): the income-tax valuation report under section 514, from April 2026. Its schedules for
# immovable property (SCH IP), agricultural land (SCH AL) and machinery and plant (SCH MP) are below.
F170 = "Form 170"
# The standard report formats. The valuer can change each one's fields, and copy any into a new format
# (see FormatView); a copy keeps the rules of the standard format it came from, its "base".
STANDARD_FORMATS = ("CBI,UBI", "SBI", "CBDT", F170)
YES_NO = ["Yes", "No"]
AREA_KINDS = ["Residential", "Commercial", "Mixed area", "Industrial"]
SQM_PER_ACRE = 4046.8564224
ONLY_F170 = ("report_format", F170)
F170_IP, F170_AL, F170_MP = ("f170_ip", "Yes"), ("f170_al", "Yes"), ("f170_mp", "Yes")
SECTION_SHOW_IF = {"sheds": [("property_type", "Property|Industry")], "f170": [ONLY_F170],
                   "f170_ip": [ONLY_F170, F170_IP], "f170_al": [ONLY_F170, F170_AL], "f170_mp": [ONLY_F170, F170_MP]}
PAN_RE = re.compile(r"[A-Z]{5}[0-9]{4}[A-Z]")
BULLET = "\n● "

AHMEDABAD_TALUKAS = ["Ahmedabad City", "Ghatlodia", "Maninagar", "Vejalpur", "Sabarmati", "Asarwa", "Daskroi",
                     "Sanand", "Dholka", "Bavla", "Viramgam", "Detroj-Rampura", "Mandal", "Dhandhuka", "Dholera"]
AUTHORITIES = ["AUDA", "AMC", "Nagarpalika", "Gram Panchayat", "GUDA", "GIDC", "Deputy Town Planner",
               "Town Planner, Ahmedabad"]

SECTIONS: list[tuple[str, str, list[F]]] = [
    ("report", "Report", [
        F("report_type", "Valuation method", kind="select", options=[LB, COMP],
          help="Land & Building for bungalows, plots and sheds; Composite for flats, shops and offices"),
        F("report_format", "Report format", kind="select", options=list(STANDARD_FORMATS),
          help="Form 170: the income-tax valuation report (section 514) in force from April 2026"),
        F("firm", "Valuation firm", suggest_setting="firm_codes", help="Picks the letterhead"),
        F("valuation_date", "Valuation date", kind="date", help="Age and depreciation are counted to this date"),
        F("account_name", "Account name", help="Borrower's account, e.g. M/s. ABC Traders"),
        F("value_type", "Type of value", kind="select",
          options=["Market Value", "Distress Sale Value", "Market Value and Auction Value"], default="Market Value"),
        F("purchase", "Purchase?", kind="toggle", options=YES_NO, default="No"),
        F("purchaser_name", "Purchaser name", show_if=("purchase", "Yes")),
        F("owner_name", "Owner's name", wide=True, help="As it should appear in the report, with Mr./Mrs."),
        F("owner_mobile", "Owner's mobile"),
        F("owner_address", "Owner's address", wide=True),
        F("identified_by", "Property identified by"),
        F("ownership", "Ownership type", kind="select", options=["Sole Ownership", "Co-Ownership", "Joint Ownership"]),
    ]),
    ("f170", "Form 170", [
        F("valuation_reference", "Valuation reference (item 6)", wide=True,
          help="The reference the report is submitted against, e.g. the notice or order no. with date"),
        F("f170_ip", "SCH IP: immovable property", kind="toggle", options=YES_NO, default="Yes"),
        F("f170_al", "SCH AL: agricultural land", kind="toggle", options=YES_NO, default="No"),
        F("f170_mp", "SCH MP: machinery and plant", kind="toggle", options=YES_NO, default="No"),
        F("assessee_name", "Assessee's full name", wide=True,
          help="First, middle and last name in full, no abbreviations. Left blank, the owner's name is used"),
        F("assessee_pan", "Assessee's PAN"),
        F("assessee_std", "Assessee's STD code"),
        F("assessee_phone", "Assessee's phone no."),
        F("assessee_mobile", "Assessee's mobile", help="Left blank, the owner's mobile is used"),
        F("assessee_email", "Assessee's email"),
        F("assessee_address", "Assessee's address", kind="textarea", wide=True,
          help="Flat / door / building, road / street, area, post office, district, state, PIN, country. "
               "Left blank, the owner's address is used"),
        F("asset_description", "Brief description of the asset", kind="textarea", wide=True,
          help="Up to 500 words"),
        F("khasra_no", "Khasra no.", help="Leave blank where land records have no khasra no."),
        F("plot_no", "Plot no. of land"),
        F("other_identifier", "Other unique identifier", wide=True,
          help="Left blank, the TPS and F.P. numbers are used"),
        F("post_office", "Post office (asset's address)"),
        F("state", "State", default="Gujarat"),
    ]),
    ("location", "Property & location", [
        F("property_class", "Type of property", kind="select", options=list(PROPERTY_BY_CLASS)),
        F("property_type", "Property", kind="select", options=PROPERTY_TYPES,
          options_by=("property_class", PROPERTY_BY_CLASS)),
        F("property_subtype", "Arrangement", kind="select",
          options=["Individual", "Twin type", "Cross type", "Row house type", "N.A."]),
        F("unit_no", "Property no.", help="e.g. Flat no.- A-404 or Bungalow no.- 12+13"),
        F("address1", "Address line 1", help="Building / society name"),
        F("address2", "Address line 2"),
        F("address3", "Address line 3"),
        F("locality", "Area", suggest=["Bopal", "South Bopal", "Shela", "Satellite", "Prahladnagar", "Vastrapur",
                                       "Thaltej", "Memnagar", "Gota", "Chandkheda", "Naranpura", "Maninagar",
                                       "Nikol", "Naroda", "Vejalpur", "Navrangpura"]),
        F("city", "City"),
        F("pincode", "PIN code"),
        F("tp_scheme", "TPS no.", help="As in the report, e.g. TPS no.- 1 (Memnagar)"),
        F("fp_no", "F.P. no.", help="e.g. F.P. no.- 123"),
        F("survey_no", "Survey / block no.", wide=True, help="e.g. Sub Plot no.- 8,9, Survey no.- 97"),
        F("village", "Mouje", help="As on village form 7/12 or the sale deed, e.g. Memnagar (sim)"),
        F("taluka", "Taluka", suggest=AHMEDABAD_TALUKAS),
        F("district", "District"),
        F("sub_district", "Sub-district (S.D.)", help="e.g. Ahmedabad- 3 (Memnagar)"),
        F("maps_url", "Google location", wide=True,
          help="Paste a Google Maps link or 'lat, long'; the coordinates are filled in and the map shows the place"),
        F("latitude", "Latitude", kind="number"),
        F("longitude", "Longitude", kind="number"),
    ]),
    ("boundaries", "Boundaries", [
        F("north_doc", "North (documents)"), F("south_doc", "South (documents)"),
        F("east_doc", "East (documents)"), F("west_doc", "West (documents)"),
        F("north_site", "North (actual)"), F("south_site", "South (actual)"),
        F("east_site", "East (actual)"), F("west_site", "West (actual)"),
    ]),
    ("documents", "Documents", [
        F("docs_provided", "Documents provided", kind="picklist", picks=DOCUMENTS, wide=True),
        F("docs_not_provided", "Documents not provided", kind="picklist", picks=DOCUMENTS, wide=True),
        F("attaching_docs", "Attaching copies of documents?", kind="toggle", options=["yes", "no"], default="no"),
    ]),
    ("surroundings", "Locality", [
        F("locality_status", "Locality", kind="select",
          options=["Developing", "Developed", "Well Developed", "Well Developing"]),
        F("locality_type", "Locality type", kind="select",
          options=["Residential", "Commercial", "Residential cum Commercial", "Residential cum Agricultural",
                   "Agricultural", "Industrial", "Industrial Cum Commercial", "Industrial Cum residential",
                   "Industrial cum commercial cum residential", "Industrial cum agricultural"]),
        F("surrounded_by", "Surrounded by", kind="select",
          options=["Residential cum Commercial", "Residential", "Commercial", "Residential cum Agricultural",
                   "Agricultural", "Industrial", "Industrial Cum Commercial", "Industrial Cum residential",
                   "Industrial cum commercial cum residential"]),
        F("locality_class", "Class of locality", kind="select",
          options=["Middle", "Higher", "Middle-higher", "Lower", "lower-middle", "Posh-higher", "Posh", "I class",
                   "Medium", "Ordinary"]),
        F("classification", "Classification", kind="select", options=["Urban", "Semi Urban", "Rural"]),
        F("abutting_road", "Abutting on road"),
        F("civic_amenities", "Civic amenities nearby", kind="picklist", picks=CIVIC, wide=True,
          default="Hospital, Bank, School, Temple, Transportation, Market etc. are available in the vicinity."),
    ]),
    ("building", "Building", [
        F("floor", "Floor", show_if=ONLY_COMP, help="Filled from the flat number if left blank (404 → Fourth floor)"),
        F("building_floors", "Floors of building", help="e.g. Ground plus two floors"),
        F("floor_differs", "Floor number different in BU / CL / approved plan?", kind="toggle",
          options=["yes", "no"], default="no", show_if=ONLY_COMP),
        F("floor_as_per_plan", "Floor as per BU / CL / plan", show_if=("floor_differs", "yes")),
        F("floors_as_per_plan", "Floors of building as per BU / CL / plan", show_if=("floor_differs", "yes")),
        F("building_type", "Building type", kind="select",
          options=["Residential", "Residential cum Commercial", "Commercial", "Industrial",
                   "Commercial cum Industrial"]),
        F("structure", "Type of structure", kind="select", options=STRUCTURES, default=STRUCTURES[0]),
        F("building_height", "Building height", kind="select", options=["Low rise", "High rise"], show_if=ONLY_COMP),
        F("roof_height", "Roof height", help="e.g. 3.25 m on G.F., F.F., 3 m on S.F."),
        F("foundation", "Foundation type", kind="select",
          options=["R.C.C. isolated/combined column footing", "Brick Masonry Load bearing spread footing"]),
        F("year_built", "Construction year", kind="number"),
        F("year_comment", "Construction year comment"),
        F("total_life", "Life of building (years)", kind="number", default="60"),
        F("no_of_units", "No. of units", show_if=ONLY_COMP, help="e.g. 12 flats in Block, Total 108 flats"),
        F("lifts", "Lifts", kind="select", options=["No lift", "One lift", "Two lifts", "Three lifts", "Four lifts"]),
        F("water", "Water", kind="select",
          options=["Society", "Society Bore well", "Personal Bore well", "AMC", "AUDA", "Nagarpalika",
                   "Gram Panchayat", "GIDC"]),
        F("drainage", "Drainage", kind="select",
          options=["Soak well", "Public Sewer of AMC", "Public Sewer of AUDA", "Estate", "GIDC",
                   "Public Sewer of Nagarpalika"]),
        F("property_maintenance", "Maintenance of property", kind="select",
          options=["Very well maintained", "Well maintained", "Normally maintained", "Poorly maintained",
                   "Very poorly maintained"]),
        F("quality", "Quality of construction", kind="select", options=["A-class", "B-class", "C-class"]),
        F("appearance", "Appearance of building", kind="select", options=["Excellent", "Good", "Normal", "Poor"]),
        F("building_maintenance", "Maintenance of building", kind="select",
          options=["Very well maintained", "Well maintained", "Normally maintained", "Poorly maintained"]),
        F("interior", "Interior", kind="select", options=["Excellent", "Good", "Normal", "Poor"]),
        F("plot_position", "Corner or intermittent plot", kind="select",
          options=["Corner Plot", "Intermittent Plot", "Last corner plot"], show_if=ONLY_LB),
        F("amenities", "Amenities", kind="picklist", picks=AMENITIES, wide=True),
        F("pros", "Pros", kind="picklist", picks=PROS, wide=True),
        F("cons", "Cons", kind="picklist", picks=CONS, wide=True),
        F("cons_illegal", "Illegal construction / violations", kind="picklist", picks=CONS_ILLEGAL, joiner=BULLET,
          wide=True, help="Edit the blanks (__) after picking"),
        F("cons_special", "Special remarks", kind="textarea", wide=True),
    ]),
    ("legal", "Title, approvals & tenancy", [
        F("tenure", "Free hold / lease hold", kind="select", options=["Free hold", "Lease hold"], default="Free hold"),
        F("lessor_lessee", "Lessor / lessee", wide=True, show_if=("tenure", "Lease hold")),
        F("lease_nature", "Nature of lease", show_if=("tenure", "Lease hold")),
        F("lease_start", "Lease commencement date", kind="date", show_if=("tenure", "Lease hold")),
        F("lease_term", "Term of lease / renewal", show_if=("tenure", "Lease hold")),
        F("lease_premium", "Initial premium", show_if=("tenure", "Lease hold")),
        F("ground_rent", "Ground rent per annum", show_if=("tenure", "Lease hold")),
        F("unearned_increase", "Unearned increase", show_if=("tenure", "Lease hold")),
        F("usage_restriction", "Usage restriction", wide=True,
          help="Left blank, it says the property is to be used for its type's purpose as per the approved plan"),
        F("plan_no", "Approved plan no. with date", wide=True),
        F("bu_no", "B.U. permission no. with date", wide=True),
        F("approving_authority", "Approving authority", suggest=AUTHORITIES),
        F("under_limit_of", "Under limit of", suggest=AUTHORITIES),
        F("occupied_by", "Occupied by", kind="select", options=["Owner Occupied", "Tenant Occupied"],
          default="Owner Occupied"),
        F("tenant_name", "Tenant name", show_if=("occupied_by", "Tenant Occupied")),
        F("tenant_since", "Tenanted since", show_if=("occupied_by", "Tenant Occupied")),
        F("tenant_rent", "Monthly rent (₹)", kind="money", show_if=("occupied_by", "Tenant Occupied")),
        F("uds_land", "UDS of land", show_if=ONLY_COMP,
          help="Left blank, the report explains the undivided share held through the society"),
        F("tax_no", "Tax no."), F("ward", "Ward"), F("tax_name", "Tax in name of"),
        F("tax_amount", "Tax amount and payment"),
        F("electricity_no", "Electricity connection no.", wide=True),
        F("meter_name", "Meter in name of"),
    ]),
    ("areas", "Areas", [
        F("area_unit", "Unit", kind="select", options=UNITS, default="sq. m.",
          help="Areas and market rates are in this unit; Jantri rates are always per sq. m."),
        F("area_doc_source", "Construction area as per", suggest=["Approved Plan and B.U. Permission", "Sale deed",
                                                                  "Index-2", "Allotment letter", "Approved Plan"]),
        F("area_doc", "Construction area as per document", kind="number"),
        F("area_doc_type", "Area type (document)", kind="select",
          options=["Built up area", "Super Built up area", "Carpet area", "BUA", "SBUA"]),
        F("area_site", "Construction area as per site measurement", kind="number"),
        F("area_site_type", "Area type (site)", kind="select",
          options=["Built up area", "BUA", "Carpet area", "Super Built up area"]),
        F("area_details", "Construction area details", kind="textarea", wide=True),
        F("area_comment", "Construction area comment", wide=True),
        F("jantri_const_area", "Construction area considered for Jantri (sq. m.)", kind="number",
          help="Left blank, the document area is used"),
        F("jantri_area_comment", "Comment on Jantri area", wide=True),
        F("land_doc_source", "Land area as per", suggest=["Sale deed", "VF-7&12", "VF-8A", "Index-2", "Approved Plan"],
          show_if=ONLY_LB),
        F("land_area_doc", "Land area as per document", kind="number", show_if=ONLY_LB),
        F("land_area_doc_type", "Land area type (document)", kind="select",
          options=["Net Plot area", "Super Plot area", "Plot area"], show_if=ONLY_LB),
        F("land_area_details", "Land area details", kind="textarea", wide=True, show_if=ONLY_LB),
        F("land_comment", "Land area comment", wide=True, show_if=ONLY_LB),
        F("land_area_site", "Land area as per site measurement", kind="number", show_if=ONLY_LB),
        F("land_area_site_type", "Land area type (site)", kind="select", options=["Net Plot area", "Super Plot area"],
          show_if=ONLY_LB),
    ]),
    ("sheds", "Industrial buildings", [
        F("shed_built", "Constructed in", show_if=ONLY_INDUSTRIAL, help="Shown in the table heading, e.g. 2015-16"),
        F("shed_discount_pct", "Discounting factor (%)", kind="number", show_if=ONLY_INDUSTRIAL,
          help="Your judgement for this property: taken off the depreciated replacement cost to reach the "
               "market value of the buildings"),
        F("shed_excluded_reason", "Why the buildings below aren't valued", kind="textarea", show_if=ONLY_INDUSTRIAL,
          default=EXCLUDED_REASON, wide=True),
    ]),
    ("valuation", "Valuation", [
        F("const_rate", "Composite rate (₹ per unit of area)", kind="money", show_if=ONLY_COMP),
        F("comp_furniture", "Furniture, fixtures, partitions (₹, lump sum)", kind="money", show_if=ONLY_COMP),
        F("land_rate", "Land rate (₹ per unit of area)", kind="money", show_if=ONLY_LB),
        F("land_range_below", "Land rate range: % below", kind="number", show_if=ONLY_LB, help="5% if left blank"),
        F("land_range_above", "Land rate range: % above", kind="number", show_if=ONLY_LB, help="20% if left blank"),
        F("land_range_round", "Round the land rate range to", kind="select", options=list(RANGE_ROUNDING),
          show_if=ONLY_LB, help="₹1,000 if not chosen"),
        F("replacement_rate", "Construction replacement rate (₹ per unit of area)", kind="money", show_if=ONLY_LB,
          help="Not used for industrial properties: their buildings are valued in the table above"),
        F("rate_range_below", "Rate range: % below", kind="number",
          help="The comparable-rate range the report quotes: this much below the rate (5% if left blank)"),
        F("rate_range_above", "Rate range: % above", kind="number", help="10% if left blank"),
        F("rate_range_round", "Round the rate range to", kind="select", options=list(RANGE_ROUNDING),
          help="₹1,000 if not chosen"),
        F("part_a_label", "Part A", wide=True, show_if=ONLY_LB,
          default="Land value with paving, Gate, compound wall and development."),
        F("part_b_label", "Part B", wide=True, show_if=ONLY_LB,
          default="Building value with services items, extra items, amenities and misc. items."),
        F("part_c_label", "Part C", wide=True, show_if=ONLY_LB, default="Interior, Furniture, Fitting, Fixtures"),
        F("part_c_amount", "Part C amount (₹)", kind="money", show_if=ONLY_LB),
        F("jantri_flat_rate", "Jantri rate for flat / shop / office (₹ per sq. m.)", kind="money", show_if=ONLY_COMP,
          help="From GARVI for this property, as in force on the valuation date"),
        F("jantri_land_rate", "Jantri land rate (₹ per sq. m.)", kind="money", show_if=ONLY_LB,
          help="From GARVI for this property, as in force on the valuation date"),
        F("jantri_const_rate", "Jantri construction rate (₹ per sq. m.)", kind="money",
          help="From GARVI for this property, as in force on the valuation date"),
        F("jantri_dep_rate", "Jantri depreciation (% per year)", kind="number",
          help="Default from Settings; capped at 60%"),
        F("insurance_rate", "Insurance construction rate (₹ per unit of area)", kind="money"),
        F("realisable_pct", "Realisable value (% of market)", kind="number", help="Default from Settings"),
        F("distress_pct", "Distress sale value (% of market)", kind="number", help="Default from Settings"),
        F("book_value", "Book value", default="Not known (as per books of account).", wide=True),
        F("valuation_remarks", "Justification / remarks", kind="textarea", wide=True),
    ]),
    ("f170_ip", "SCH IP · immovable property", [
        F("ip_asset_type", "Type of asset", kind="select", options=AREA_KINDS,
          help="Left blank, taken from the type of property"),
        F("ip_area_kind", "Kind of area the asset is in", kind="select", options=AREA_KINDS,
          help="Left blank, taken from the locality type"),
        F("ip_locality_class", "Classification of locality", kind="select",
          options=["High class", "Middle class", "Poor class"], help="Left blank, taken from the class of locality"),
        F("land_shape", "Shape, dimensions and physical features of the land", kind="textarea", wide=True,
          help="The land area itself comes from the Areas section"),
        F("lessor_name", "Name of lessor", show_if=("tenure", "Lease hold")),
        F("lessee_name", "Name of lessee", show_if=("tenure", "Lease hold")),
        F("lease_end", "Date of termination of lease", kind="date", show_if=("tenure", "Lease hold")),
        F("ip_covenant", "Restrictive covenant on the use of land?", kind="toggle", options=YES_NO, default="No",
          needs_doc="Covenant / easement document"),
        F("ip_easement", "Any agreements of easements?", kind="toggle", options=YES_NO, default="No",
          needs_doc="Covenant / easement document"),
        F("ip_tp_scheme", "In a TP scheme or development plan?", kind="toggle", options=YES_NO, default="No",
          needs_doc="TP scheme / development plan document", help="Switched on by itself when a TPS no. is filled in"),
        F("ip_contribution", "Contribution to development made or demanded?", kind="toggle", options=YES_NO,
          default="No", needs_doc="Development contribution document"),
        F("ip_acquisition", "Land notified for acquisition?", kind="toggle", options=YES_NO, default="No",
          needs_doc="Acquisition notification"),
        F("ip_occupants", "Occupant(s) of the building", kind="select",
          options=["Owner", "Tenant", "Both Owner and Tenant"], help="Left blank, taken from occupied by"),
        F("ip_owner_area", "Area under owner occupation (sq. m.)", kind="number",
          show_if=("ip_occupants", "Both Owner and Tenant"), help="Attach the document showing the portion"),
        F("fsi_permissible", "Permissible FSI / FAR", kind="number"),
        F("fsi_used_pct", "Permissible FSI / FAR utilised (%)", kind="number"),
        F("ip_rate_basis", "Basis of the land rate, if no sale instances are relied on", kind="textarea",
          wide=True, help="Up to 500 words. The adopted rate is the land rate (or composite rate) above"),
        F("const_start_year", "Year construction began", kind="number",
          help="The year of completion is the construction year in the Building section"),
        F("const_method", "Method of construction", kind="select",
          options=["By contract", "By employing labour directly", "Both"],
          help="Attach the contract agreements, and the proof of the material and labour rates"),
    ]),
    ("f170_al", "SCH AL · agricultural land", [
        F("al_land_type", "Type of land as per land records", kind="select",
          options=["Nehri", "Chahi", "Banjar", "Other"]),
        F("al_land_type_other", "Type of land", show_if=("al_land_type", "Other")),
        F("al_area_acre", "Area (acres)", kind="number",
          help="Left blank, worked out from the land area in the Areas section"),
        F("al_land_revenue", "Annual land revenue (₹)", kind="money", help="Akar as on village form 8-A"),
        F("al_crops", "Crops grown during the year", wide=True),
        F("al_tp_scheme", "Town planning scheme", kind="textarea"),
        F("al_dev_plan_govt", "Development plan of the government", kind="textarea"),
        F("al_dev_plan_body", "Development plan of a statutory body", kind="textarea"),
        F("al_dev_other", "Any other plan", kind="textarea"),
        F("al_features", "Features of the land", kind="textarea", wide=True,
          help="Quality and fertility, and anything else that affects its value. Up to 500 words"),
        F("al_irrigation", "Mode of irrigation", kind="select",
          options=["Wells", "Electric tube well", "Tube well", "Canal"]),
        F("al_habitation", "Nearness to habitation", kind="select", options=["Village", "Town", "Market", "Any other"]),
        F("al_habitation_other", "Nearness to habitation: details", show_if=("al_habitation", "Any other")),
        F("al_approach_road", "Approach roads available?", kind="toggle", options=YES_NO, default="No"),
        F("al_cultivated", "Cultivated by", kind="select", options=["Self", "Tenants"]),
        F("al_transport", "Transport of the produce to the market", kind="textarea", wide=True),
        F("al_rate_basis", "Basis of the unit value, if no sale instances are relied on", kind="textarea",
          wide=True, help="Up to 500 words"),
        F("al_unit_value", "Unit value adopted (₹ per acre)", kind="money"),
        F("al_value", "Value of the asset (₹)", kind="money", help="Left blank: area × unit value"),
    ]),
    ("f170_mp", "SCH MP · machinery and plant", [
        F("mp_type", "Type of asset", kind="select", options=["Machine", "Plant"]),
        F("mp_description", "Brief description of the asset", kind="textarea", wide=True, help="Up to 500 words"),
        F("mp_approach", "Approach to valuation", kind="textarea", wide=True,
          help="Make, manufacturer, original price, price to the owner if not the first owner, year of "
               "manufacture, present price of similar new machinery. Up to 1000 words"),
        F("mp_unit_value", "Unit value adopted (₹)", kind="money"),
        F("mp_value", "Value of the asset (₹)", kind="money", help="Left blank: the total of the table below"),
    ]),
]


@dataclass
class Col:
    name: str
    label: str
    kind: str = "text"          # text, textarea, number, money, select
    options: list[str] = field(default_factory=list)


@dataclass
class Table:
    """A repeating group from Form 170 ("repeat, if required"), shown as rows under its section."""
    section: str
    title: str
    cols: list[Col]
    help: str = ""
    blank: int = 2              # empty rows offered for typing
    total: str = ""             # a column whose total is shown


_SALE_COLS = [Col("name", "Name of the asset"), Col("address", "Address", "textarea"),
              Col("reg_no", "Registration no."), Col("price", "Sale price ₹", "money"), Col("area", "Area sold, with unit")]
TABLES: dict[str, Table] = {
    "co_owners": Table("f170", "Co-owners and their shares", [Col("name", "Name of co-owner"),
                                                              Col("share", "Share %", "number")],
                       help="For joint or co-ownership. The shares must add up to 100%.", total="share"),
    "ip_sales": Table("f170_ip", "Sale instances in the locality", _SALE_COLS,
                      help="Leave empty if none are relied on, and give the basis of the land rate above."),
    "build_rates": Table("f170_ip", "Basic rates of materials and labour",
                         [Col("item", "Material or labour type"),
                          Col("kind", "Material / labour", "select", ["Material", "Labour"]),
                          Col("unit", "Unit"), Col("rate", "Rate ₹", "money")],
                         help="For work done by engaging labour directly."),
    "al_sales": Table("f170_al", "Sale instances of similar land in the locality", _SALE_COLS,
                      help="Leave empty if none are relied on, and give the basis of the unit value above."),
    "machines": Table("f170_mp", "Machinery and plant",
                      [Col("desc", "Machine / plant", "textarea"), Col("make", "Make and manufacturer"),
                       Col("year", "Year of manufacture", "number"), Col("original", "Original price ₹", "money"),
                       Col("owner_price", "Price to owner ₹", "money"),
                       Col("new_price", "Present price, new ₹", "money"), Col("value", "Value adopted ₹", "money")],
                      help="Price to owner only if he is not the first owner.", blank=3, total="value"),
}

# The annexure to 8(C)(ii): technical details of each building on the land
TECH_COLS = [("main", "Main building"), ("annexe", "Annexe"), ("servants", "Servants' quarters"),
             ("garages", "Garages"), ("pump", "Pump house")]
TECH_ROWS = [
    ("floors", "1", "No. of floors and height of each floor"),
    ("plinth", "2", "Plinth area floor-wise (IS: 3861-1966)"),
    ("year", "3", "Year of construction"),
    ("life", "4", "Estimated future life"),
    ("construction", "5", "Type of construction: load bearing walls / RCC frame / steel frame"),
    ("foundations", "6", "Type of foundations"),
    ("walls_plinth", "7(a)", "Walls: basement and plinth"),
    ("walls_ground", "7(b)", "Walls: ground floor"),
    ("walls_super", "7(c)", "Walls: superstructure above ground floor"),
    ("partitions", "8", "Partitions"),
    ("doors_g", "9(a)", "Doors and windows: ground floor"),
    ("doors_1", "9(b)", "Doors and windows: 1st floor"),
    ("doors_2", "9(c)", "Doors and windows: 2nd floor, etc."),
    ("flooring_g", "10(a)", "Flooring: ground floor"),
    ("flooring_1", "10(b)", "Flooring: 1st floor"),
    ("flooring_2", "10(c)", "Flooring: 2nd floor, etc."),
    ("finishing_g", "11(a)", "Finishing: ground floor"),
    ("finishing_1", "11(b)", "Finishing: 1st floor"),
    ("finishing_2", "11(c)", "Finishing: 2nd floor, etc."),
    ("roofing", "12", "Roofing and terracing"),
    ("features", "13", "Special architectural or decorative features"),
    ("wiring", "14(a)", "Internal wiring: surface or conduit"),
    ("elec_fittings", "14(b)", "Class of electrical fittings: superior / ordinary / poor"),
    ("wc", "15(a.1)", "No. of water closets"),
    ("basins", "15(a.2)", "No. of lavatory basins"),
    ("urinals", "15(a.3)", "No. of urinals"),
    ("sinks", "15(a.4)", "No. of sinks"),
    ("bathtubs", "15(a.5)", "No. of bath tubs"),
    ("bidets", "15(a.6)", "No. of bidets"),
    ("geysers", "15(a.7)", "No. of geysers"),
    ("san_fittings", "15(b)", "Class of sanitary fittings: superior coloured / superior white / ordinary"),
    ("wall_size", "16(a)", "Compound wall: height and length"),
    ("wall_type", "16(b)", "Compound wall: type of construction"),
    ("lifts", "17", "No. of lifts and capacity"),
    ("ug_pump", "18", "Underground pump: capacity and type of construction"),
    ("tank_where", "19(a)", "Overhead tank: where located"),
    ("tank_capacity", "19(b)", "Overhead tank: capacity"),
    ("tank_type", "19(c)", "Overhead tank: type of construction"),
    ("pumps", "20", "Pumps: number and horse power"),
    ("roads", "21", "Roads and paving within the compound: approximate area and type"),
    ("sewage", "22", "Sewage disposal: public sewer, or septic tanks with number and capacity"),
]
WORD_LIMITS = {"asset_description": 500, "civic_amenities": 500, "land_shape": 500, "ip_rate_basis": 500,
               "al_tp_scheme": 500, "al_dev_plan_govt": 500, "al_dev_plan_body": 500, "al_dev_other": 500,
               "al_features": 500, "al_transport": 500, "al_rate_basis": 500, "al_habitation_other": 500,
               "mp_description": 500, "mp_approach": 1000}


def show_if_attr(cond) -> str:
    """One condition (field, 'a|b') or a list of them, all of which must hold, as the form's data-show-if."""
    if not cond:
        return ""
    conds = [cond] if isinstance(cond[0], str) else cond
    return ";".join(f"{a}={b}" for a, b in conds)

ALL_FIELDS: dict[str, F] = {f.name: f for _, _, fs in SECTIONS for f in fs}


# ---------------------------------------------------------------- reading form input

def clean(form, known: dict[str, "F"] | None = None) -> dict:
    """Keep only known fields, trimmed; numbers stored as numbers, blanks dropped. known: the fields of
    the report format in use (FormatView.known), which adds the valuer's own fields."""
    out: dict = {}
    for name, f in (known or ALL_FIELDS).items():
        raw = form.get(name)
        if raw is None:
            continue
        long_text = f.kind in ("textarea", "picklist")
        value = str(raw).strip()[:12000 if long_text else 400]   # Form 170 allows 1000 words in places
        if value == "":
            continue
        if f.kind in ("number", "money"):
            num = to_number(value)
            if num is None:
                continue
            out[name] = num
        elif f.kind in ("select", "toggle") and f.options and value not in f.options:
            continue
        elif f.kind == "date":
            try:
                out[name] = date.fromisoformat(value).isoformat()
            except ValueError:
                continue
        else:
            out[name] = value.replace("\r\n", "\n") if long_text else " ".join(value.split())
    return out


def clean_table(name: str, columns: dict[str, list[str]]) -> list[dict]:
    """Rows of one of the Form 170 TABLES, from the posted columns ({column: [values]}). A row needs its
    first column; empty rows are dropped, numbers become numbers and unknown choices are dropped."""
    table = TABLES[name]
    first = table.cols[0].name
    count = min(max((len(v) for v in columns.values()), default=0), MAX_SHED_ITEMS)
    rows = []
    for i in range(count):
        row: dict = {}
        for c in table.cols:
            vals = columns.get(c.name) or []
            raw = " ".join(str(vals[i]).split())[:1500] if i < len(vals) else ""
            if not raw:
                continue
            if c.kind in ("number", "money"):
                n = to_number(raw)
                if n is not None:
                    row[c.name] = n
            elif c.kind == "select":
                if raw in c.options:
                    row[c.name] = raw
            else:
                row[c.name] = raw
        if row.get(first):
            rows.append(row)
    return rows


def clean_tech(form: dict) -> dict:
    """The technical details annexure: {row: {building: text}} from inputs named tech__<row>__<building>."""
    rows, cols = {r for r, _, _ in TECH_ROWS}, {c for c, _ in TECH_COLS}
    out: dict = {}
    for key, value in form.items():
        parts = key.split("__")
        value = " ".join(str(value).split())[:400]
        if len(parts) == 3 and parts[0] == "tech" and parts[1] in rows and parts[2] in cols and value:
            out.setdefault(parts[1], {})[parts[2]] = value
    return out


def clean_excluded(descs: list[str], areas: list[str]) -> list[dict]:
    """Buildings listed in the report with their area but given no value (unapproved, under construction,
    within the building line). A row needs a description; the area is optional."""
    items = []
    for i, desc in enumerate(descs[:MAX_SHED_ITEMS]):
        desc = " ".join(str(desc).split())[:1500]
        if not desc:
            continue
        area = to_number(areas[i]) if i < len(areas) and str(areas[i]).strip() else None
        items.append({"desc": desc, **({"area": area} if area else {})})
    return items


def clean_items(descs: list[str], areas: list[str], rates: list[str], lumps: list[str]) -> list[dict]:
    """Rows of the industrial buildings table. A row needs a description and either area × rate or a
    lump sum; empty rows are dropped."""
    items = []
    for i, desc in enumerate(descs[:MAX_SHED_ITEMS]):
        desc = " ".join(str(desc).split())[:1500]
        pick = lambda col: to_number(col[i]) if i < len(col) and str(col[i]).strip() else None
        area, rate, lump = pick(areas), pick(rates), pick(lumps)
        if not desc or not ((area and rate) or lump):
            continue
        item = {"desc": desc}
        if area:
            item["area"] = area
        if area and rate:
            item["rate"] = rate
        elif lump:
            item["lump"] = lump
        items.append(item)
    return items


def to_number(value) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    s = re.sub(r"[₹,\s]", "", str(value))
    try:
        n = float(s)
    except ValueError:
        return None
    return n if n == n and abs(n) < 1e13 else None   # no NaN, nothing absurd


def xround(x: float, digits: int = 0) -> float:
    """Excel's ROUND: halves go away from zero (Python's round() goes to the even number).
    The small nudge undoes binary noise, e.g. 2.675 stored as 2.67499999."""
    if digits < 0:              # whole numbers throughout: dividing by 0.00001 would give 15399999.999999998
        unit = 10 ** -digits
        return math.copysign(float(math.floor(abs(x) / unit + 0.5 + 1e-9) * unit), x)
    m = 10.0 ** digits
    return math.copysign(math.floor(abs(x) * m + 0.5 + 1e-9), x) / m


def plain_value(v) -> str:
    return _num(v) if isinstance(v, (int, float)) else str(v)


def _num(x: float) -> str:
    """A number the way Excel prints it inside a sentence: no exponent, no trailing zeros."""
    return f"{xround(x, 6):.6f}".rstrip("0").rstrip(".")


# ---------------------------------------------------------------- small derivations

_WORD_ORDINALS = ["Ground", "First", "Second", "Third", "Fourth", "Fifth", "Sixth", "Seventh", "Eighth", "Ninth",
                  "Tenth", "Eleventh", "Twelfth", "Thirteenth", "Fourteenth", "Fifteenth", "Sixteenth",
                  "Seventeenth", "Eighteenth", "Nineteenth", "Twentieth"]


def floor_from_unit(unit_no: str) -> str:
    """A-404 → Fourth floor, 1203 → Twelfth floor, 88 → Eighth floor, 5 → Ground floor."""
    digits = re.search(r"(\d+)", unit_no or "")
    if not digits:
        return ""
    n = int(digits.group(1))
    level = n // 100 if n >= 100 else n // 10
    return f"{_WORD_ORDINALS[level]} floor" if level < len(_WORD_ORDINALS) else f"{ordinal(level)} floor"


def ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


_COORD_PATTERNS = [r"!3d(-?\d+\.\d+)!4d(-?\d+\.\d+)",        # the pin; @ is only the middle of the screen
                   r"@(-?\d+\.\d+),(-?\d+\.\d+)", r"[?&](?:q|query|ll|destination)=(-?\d+\.\d+),\s*(-?\d+\.\d+)",
                   r"(?:^|\s)(-?\d{1,2}\.\d{3,}),\s*(-?\d{1,3}\.\d{3,})\s*$"]


def coords_from_maps(text: str) -> tuple[float, float] | None:
    """Coordinates from a full Google Maps link, or text ending in 'lat, long' (e.g.
    '2HCC+2H, Ahmedabad or 23.022500, 72.571400'). Short maps.app.goo.gl links don't contain them."""
    for pat in _COORD_PATTERNS:
        m = re.search(pat, text or "")
        if m:
            lat, lng = float(m.group(1)), float(m.group(2))
            if -90 <= lat <= 90 and -180 <= lng <= 180:
                return lat, lng
    return None


def to_sqm(value: float | None, unit: str) -> float | None:
    """Same conversion as the workbook."""
    if value is None:
        return None
    if unit == "sq. yd.":
        return value * SQM_PER_SQYD
    if unit == "sq. ft.":
        return value / SQFT_PER_SQM
    return value


def per_sqm(rate: float | None, unit: str) -> float | None:
    """A rate per unit of area, expressed per sq. m."""
    if rate is None:
        return None
    return rate / to_sqm(1.0, unit)


def strip_titles(name: str) -> str:
    for t in ("M/s. ", "Mr. ", "Mrs. ", "Ms. "):
        name = name.replace(t, "")
    return name


def file_name(data: dict, bank_short: str, branch: str, report_date: date | None) -> str:
    """The workbook's file name: date_firm_account-owner_R_Bungalow_UBI, branch."""
    account, owner = data.get("account_name", ""), data.get("owner_name", "")
    who = strip_titles(account)
    same = {strip_titles(x).strip().casefold() for x in (account, data.get("purchaser_name", "")) if x}
    if owner and strip_titles(owner).strip().casefold() not in same:     # the same people, with or without Mr./Mrs.
        who += ("-" if who else "") + strip_titles(owner)
    parts = [(report_date or date.today()).isoformat(), data.get("firm", ""), who,
             (data.get("property_class") or " ")[0], data.get("property_type", ""),
             f"{bank_short}, {branch}" if branch else bank_short]
    name = "_".join(p.strip() for p in parts)
    return re.sub(r'[<>:"/\\|?*\n\r\t]', "-", name)[:180]


# ---------------------------------------------------------------- the valuation

def method_of(data: dict) -> str:
    if data.get("report_type") in (LB, COMP):
        return data["report_type"]
    return COMP if data.get("property_type") in COMPOSITE_TYPES else LB


def compute(data: dict, settings: dict, valuation_date: date | None = None) -> dict:
    """Everything the workbook calculated. Returns a dict of results plus notes saying which
    values were estimated or defaulted, so nothing is filled in silently."""
    vdate = valuation_date
    if data.get("valuation_date"):
        vdate = date.fromisoformat(data["valuation_date"])
    vdate = vdate or date.today()
    unit = data.get("area_unit", "sq. m.")
    method = method_of(data)
    r: dict = {"notes": [], "method": method, "unit": unit, "placeholders": {}, "suggested": {}}
    if not data.get("report_type"):
        r["notes"].append(f"Method taken as {method} from the property type.")

    # floor (composite properties), coordinates
    if method == COMP:
        r["floor"] = data.get("floor") or floor_from_unit(data.get("unit_no", ""))
        if not data.get("floor") and r["floor"]:
            r["notes"].append(f"Floor taken from the property number: {r['floor']}.")
            r["placeholders"]["floor"] = r["floor"]
    if data.get("latitude") is not None and data.get("longitude") is not None:
        r["coords"] = (data["latitude"], data["longitude"])
    else:
        r["coords"] = coords_from_maps(data.get("maps_url", ""))
        if r["coords"]:
            r["notes"].append("Coordinates taken from the Google location.")

    # age and life, counted to the valuation date
    life = data.get("total_life") or to_number(settings.get("total_life_years")) or 60
    r["total_life"] = int(life)
    if data.get("year_built"):
        r["age"] = max(0, vdate.year - int(data["year_built"]))
        r["balance_life"] = max(0, int(life) - r["age"])

    # rate ranges shown in the report: so many % either side of the rate, rounded, set per case (blank:
    # the valuer's -5%/+10% on construction, -5%/+20% on land, to ₹1,000)
    def rate_range(rate, prefix, defaults):
        below, above = (data.get(f"{prefix}_below"), data.get(f"{prefix}_above"))
        below = defaults[0] if below is None else below
        above = defaults[1] if above is None else above
        # blank rounding: ₹1,000, or ₹10 for a rate under ₹10,000 (industrial land at ₹1,400 a sq. m. was
        # given as ₹1,330 to ₹1,680; to the ₹1,000 it would be ₹1,000 to ₹1,000)
        auto = defaults[2] if rate >= 10000 else "₹10"
        if not data.get(f"{prefix}_round"):
            r["placeholders"][f"{prefix}_round"] = auto
        digits = RANGE_ROUNDING.get(data.get(f"{prefix}_round") or auto, -3)
        for k, v in ((f"{prefix}_below", defaults[0]), (f"{prefix}_above", defaults[1])):
            if data.get(k) is None:
                r["placeholders"][k] = _num(v)
        return xround(rate - rate * below / 100, digits), xround(rate + rate * above / 100, digits)

    rate = data.get("const_rate") if method == COMP else data.get("replacement_rate")
    if rate:
        r["rate_from"], r["rate_to"] = rate_range(rate, "rate_range", RATE_RANGE)
    if method == LB and data.get("land_rate"):
        r["land_rate_from"], r["land_rate_to"] = rate_range(data["land_rate"], "land_range", LAND_RANGE)

    area = data.get("area_doc")
    area_sqm = xround(to_sqm(area, unit), 2) if area else None
    r["area_sqm"] = area_sqm
    rv_pct = data.get("realisable_pct") or to_number(settings.get("realisable_pct")) or 90
    dsv_pct = data.get("distress_pct") or to_number(settings.get("distress_pct")) or 80
    age = min(r.get("age", 0), int(life))   # no depreciation beyond the building's life

    # Jantri depreciation: rate × age, at most 60%
    jdep_rate = data.get("jantri_dep_rate") or to_number(settings.get("jantri_dep_rate")) or 1.2
    jdep = min(jdep_rate * r.get("age", 0), 60) / 100
    r["jantri_dep_pct"] = xround(jdep * 100, 4)
    jconst = data.get("jantri_const_rate")          # looked up on GARVI for this property
    r["jantri_const_rate"] = jconst
    jconst_area = data.get("jantri_const_area") or area_sqm

    industrial = method == LB and data.get("property_type") in INDUSTRIAL_TYPES
    r["industrial"] = industrial

    # the valuer's own formulas (formulas.py), put in place of the steps below that they replace
    own = formulas.stored(settings)
    runner = formulas.Runner(own, data, r, {"realisable_pct": rv_pct, "distress_pct": dsv_pct,
                                            "part_c": data.get("part_c_amount") or 0,
                                            "furniture": data.get("comp_furniture") or 0}, vdate) if own else None
    step = runner.step if runner else (lambda name: None)
    failed = runner.failed if runner else set()
    if industrial:
        # the workbook's "Ind. Bulds Value" sheet: each building at its depreciated replacement rate (or a
        # lump sum), then a discounting factor because industrial buildings suit only similar industries
        rows, shed_area, cost = [], 0.0, 0.0
        for it in data.get("shed_items") or []:
            amount = it["area"] * it["rate"] if it.get("rate") else it.get("lump", 0)
            rows.append({**it, "amount": amount})
            shed_area += it.get("area") or 0                  # workbook: total of the area column
            cost += amount
        disc = data.get("shed_discount_pct")          # the valuer decides it for each property: no default
        r["shed_items"], r["shed_area"], r["shed_cost"], r["shed_discount_pct"] = rows, shed_area, cost, disc
        # listed with their areas but not valued; kept out of the area, the cost and the Jantri
        r["shed_excluded"] = data.get("shed_excluded") or []
        r["shed_excluded_reason"] = data.get("shed_excluded_reason") or EXCLUDED_REASON
        if rows and disc is not None:
            r["shed_building_value"] = cost - cost * disc / 100
            r["shed_dep_text"] = (f"Depreciation considering age of the building, Total life- {int(life)} yrs., "
                                  f"considering present condition and maintenance, and Depreciation rate "
                                  f"{_num(90 / life)}% per year.")
            r["shed_method_text"] = (
                "Method to arrive Building value by Land and Building method which is prescribed by Bank is a "
                "depreciated replacement cost, not a value, that can be recovered/realize in open market. As "
                "requirement of Industrial buildings for different type of industries varies in terms of "
                "construction design, height, span and specifications of buildings, Material used, Design flow of "
                "production and are to be designed as per their production line up requirement etc., So, these "
                "types of industrial construction may not be suitable to purchaser for other type of industries, "
                f"so, it affects marketability of building and its value. So, we prefer to apply {_num(disc)}% "
                "Discounting factor on Depreciated replacement cost arrived in above Table.")
            if shed_area:
                area_sqm = xround(to_sqm(shed_area, unit), 2)
                r["area_sqm"] = area_sqm
                jconst_area = data.get("jantri_const_area") or area_sqm

    if method == LB:
        land = data.get("land_area_doc")
        if land and data.get("land_rate"):
            r["land_value"] = xround(land * data["land_rate"])
        step("land_value")
        if industrial:
            if "shed_building_value" in r:
                r["building_value"] = r["shed_building_value"]
        elif area and data.get("replacement_rate"):
            dep_rate = 90 / life                                  # % per year, to 10% salvage at end of life
            dep = age * dep_rate / 100
            r["replacement_cost"] = data["replacement_rate"] * area
            r["dep_rate"], r["dep_pct"] = dep_rate, xround(dep * 100, 4)
            r["depreciation"] = r["replacement_cost"] * dep
            r["building_value"] = xround(r["replacement_cost"] - r["depreciation"])
            r["dep_text"] = (f"Age of the building-{r.get('age', 0)} yrs., Total life-{int(life)} yrs. Considering "
                             f"present condition and maintenance, Depreciation rate-{_num(dep_rate)}% per year i.e. "
                             f"{_num(dep_rate)} X {age} ={_num(dep * 100)}%. Depreciation amount is "
                             f"{_num(r['replacement_cost'])}/- X {_num(dep * 100)}% = {_num(r['depreciation'])}/-")
        step("building_value")
        if industrial and "building_value" in r.get("own_steps", []):
            r["shed_building_value"] = r["building_value"]       # what the buildings' table ends with
        r["part_c"] = data.get("part_c_amount") or 0
        waiting = industrial and r["shed_items"] and "building_value" not in r   # no discount factor yet
        if not waiting:
            if ("land_value" in r or "building_value" in r) and not failed:
                r["total_value"] = r.get("land_value", 0) + r.get("building_value", 0) + r["part_c"]
            step("total_value")
            if "total_value" in r:
                r["market_value"] = xround(r["total_value"], -5)
            step("market_value")
        ins = data.get("insurance_rate")
        if industrial:
            if r["shed_items"]:
                r["insurance_value"] = r["shed_cost"]     # workbook: depreciated replacement cost, unrounded
        elif ins and area and "building_value" in r and data.get("replacement_rate"):
            raw = r["building_value"] if ins < data["replacement_rate"] else ins * area
            r["insurance_value"] = xround(raw, -5)
        step("insurance_value")
        # Jantri: land + construction, less depreciation on the construction
        jland = data.get("jantri_land_rate")
        if jland and land and jconst and jconst_area:
            land_sqm = xround(to_sqm(land, unit), 2)
            r["jantri_land_area"], r["jantri_const_area"] = land_sqm, jconst_area
            r["jantri_land_amt"] = xround(land_sqm * jland, 2)
            r["jantri_const_amt"] = xround(jconst_area * jconst, 2)
            r["jantri_dep_amt"] = xround(-(r["jantri_const_amt"] * jdep), 2)
            r["jantri_value"] = xround(r["jantri_land_amt"] + r["jantri_const_amt"] + r["jantri_dep_amt"])
        step("jantri_value")
    else:
        crate = data.get("const_rate")
        if area and crate:
            r["composite_value"] = xround(area * crate)
        step("composite_value")
        if "composite_value" in r:
            r["furniture"] = data.get("comp_furniture") or 0
            r["total_value"] = xround(r["composite_value"] + r["furniture"])
        step("total_value")
        if "total_value" in r:
            r["market_value"] = xround(r["total_value"], -4)
        step("market_value")
        ins = data.get("insurance_rate")
        if area and crate and ins:
            r["insurance_value"] = xround(min(ins, crate) * area, -5)
        step("insurance_value")
        # Jantri: flat rate on the area, less depreciation on the construction part
        jflat = data.get("jantri_flat_rate")
        if jflat and jconst and jconst_area:
            r["jantri_const_area"] = jconst_area
            r["jantri_flat_amt"] = xround(jconst_area * jflat)
            r["jantri_const_amt"] = xround(jconst * jconst_area)
            r["jantri_dep_amt"] = -jdep * jconst * jconst_area
            r["jantri_value"] = xround(r["jantri_flat_amt"] + r["jantri_dep_amt"])
        step("jantri_value")

    if r.get("market_value"):
        r["realisable_pct"], r["distress_pct"] = rv_pct, dsv_pct
        r["realisable_value"] = xround(r["market_value"] * rv_pct / 100)
        r["distress_value"] = xround(r["market_value"] * dsv_pct / 100)
        step("realisable_value")
        step("distress_value")
    if runner:
        runner.finish()

    # rate per sq. m. that comparables are matched on: what the valuer adopted
    adopted = data.get("const_rate") if method == COMP else data.get("land_rate")
    r["adopted_rate_sqm"] = round(per_sqm(adopted, unit), 2) if adopted else None

    # standard sentences the workbook built
    ptype, pclass = data.get("property_type", "Property"), data.get("property_class", "Residential")
    r["annexure"] = "Annexure-II" if base_format(data) == "CBDT" else "Annexure-I"
    r["doc_note"] = ("Some Important Photocopies of the Documents Submitted to us are attached herewith as "
                     + r["annexure"]) if data.get("attaching_docs") == "yes" else ""
    r["usage_restriction"] = data.get("usage_restriction") or \
        f"As per Approved plan, Property to be Used for {pclass} Purpose only."
    if data.get("floor_differs") == "yes":
        r["floor_note"] = (f"Note: - As per Approved Plan/Commencement Letter/B.U. Permission, {ptype} is on "
                           f"{data.get('floor_as_per_plan', '')}, Considering floor numbering mentioned in Approved "
                           f"plan/Commencement Letter/B.U. Permission i.e. {data.get('floors_as_per_plan', '')}, In "
                           f"General/common terms, it is said that building is of {data.get('building_floors', '')}, "
                           f"so, considering numbering method of floors in general/common term, {ptype} is on "
                           f"{r.get('floor') or data.get('floor', '')}.")
    if ptype == "Open Plot" or data.get("occupied_by", "Owner Occupied") == "Owner Occupied":
        r["cbdt_rent_note"] = "Point no.- 26 to 37 are not Applicable as Property is Owner Occupied"
    if method == COMP and not data.get("uds_land"):
        r["uds_note"] = ("UDS of Land is not mentioned. By virtue of holding Share certificate of Association, owner "
                         "holds the right on proportionate undivided share of leasehold land of lessor or As per "
                         "mentioned in Lease deed" if data.get("tenure") == "Lease hold" else
                         "UDS of Land is not mentioned. By virtue of holding Share certificate, owner holds the right "
                         "on proportionate undivided share of land of Society or Association.")

    # the main building's technical details, from what the Building section already says
    floors = ", ".join(p for p in (data.get("building_floors"), data.get("roof_height")) if p)
    r["tech_defaults"] = {k: v for k, v in {
        "floors": floors, "year": str(int(data["year_built"])) if data.get("year_built") else "",
        "life": f"{r['balance_life']} years" if "balance_life" in r else "",
        "construction": data.get("structure", ""), "foundations": data.get("foundation", ""),
        "lifts": data.get("lifts", ""), "sewage": data.get("drainage", "")}.items() if v}
    if r.get("area_sqm") and not data.get("jantri_const_area"):
        r["placeholders"]["jantri_const_area"] = _num(r["area_sqm"])
    if base_format(data) == F170:
        form170(data, settings, r)
    return r


def _area_kind(text: str) -> str:
    """The workbook's long locality types reduced to Form 170's four kinds of area."""
    t = (text or "").lower()
    if not t or "agricultural" in t:
        return ""
    if "cum" in t:
        return "Mixed area"
    return text if text in AREA_KINDS else ""


_LOCALITY_CLASS = {"Higher": "High class", "Posh-higher": "High class", "Posh": "High class", "I class": "High class",
                   "Middle": "Middle class", "Middle-higher": "Middle class", "Medium": "Middle class",
                   "lower-middle": "Middle class", "Lower": "Poor class", "Ordinary": "Poor class"}


def form170(data: dict, settings: dict, r: dict) -> None:
    """Form 170 answers. Where the form asks again for something the case already records, the answer is
    taken from there unless the valuer has entered it on the Form 170 sections."""
    r["f170"] = True
    r["f170_schedules"] = [s for s, f in (("IP", "f170_ip"), ("AL", "f170_al"), ("MP", "f170_mp"))
                           if data.get(f, ALL_FIELDS[f].default) == "Yes"]
    r["assessee_name"] = data.get("assessee_name") or data.get("owner_name", "")
    r["assessee_mobile"] = data.get("assessee_mobile") or data.get("owner_mobile", "")
    r["assessee_address"] = data.get("assessee_address") or data.get("owner_address", "")
    r["other_identifier"] = data.get("other_identifier") or ", ".join(
        str(data[k]) for k in ("tp_scheme", "fp_no") if data.get(k))
    r["placeholders"].update({k: r[k] for k in ("assessee_name", "assessee_mobile", "assessee_address",
                                                "other_identifier") if r[k] and not data.get(k)})
    owners = data.get("co_owners") or []
    r["co_owner_share_total"] = sum(o.get("share") or 0 for o in owners) if owners else None
    r["valuer_missing"] = [label for key, label in (("valuer_name", "valuer's name"),
                                                    ("registration_no", "registration no."),
                                                    ("valuer_pan", "valuer's PAN"), ("practice_address", "address"))
                           if not (settings.get(key) or "").strip()]
    # SCH IP
    r["ip_asset_type"] = data.get("ip_asset_type") or _area_kind(data.get("property_class", ""))
    r["ip_area_kind"] = data.get("ip_area_kind") or _area_kind(data.get("locality_type", ""))
    r["ip_locality_class"] = data.get("ip_locality_class") or _LOCALITY_CLASS.get(data.get("locality_class", ""), "")
    r["ip_tp_scheme"] = data.get("ip_tp_scheme") or ("Yes" if data.get("tp_scheme") else "No")
    r["ip_occupants"] = data.get("ip_occupants") or {"Owner Occupied": "Owner", "Tenant Occupied": "Tenant"}.get(
        data.get("occupied_by", "Owner Occupied"), "")
    r["ip_land_area_sqm"] = xround(to_sqm(data["land_area_doc"], r["unit"]), 2) if data.get("land_area_doc") else None
    r["ip_land_rate"] = data.get("const_rate") if r["method"] == COMP else data.get("land_rate")
    r["tech"] = {row: {**({"main": r["tech_defaults"][row]} if row in r["tech_defaults"] else {}),
                       **(data.get("tech") or {}).get(row, {})}
                 for row, _, _ in TECH_ROWS if row in r["tech_defaults"] or row in (data.get("tech") or {})}
    # SCH AL: Gujarat records give the area in hectare-are-sq. m.; the form wants acres
    acres = data.get("al_area_acre")
    if acres is None and r["ip_land_area_sqm"]:
        acres = xround(r["ip_land_area_sqm"] / SQM_PER_ACRE, 4)
    r["al_area_acre"] = acres
    r["al_value"] = data.get("al_value") or (xround(acres * data["al_unit_value"])
                                             if acres and data.get("al_unit_value") else None)
    # SCH MP
    machines = data.get("machines") or []
    r["mp_items_total"] = sum(m.get("value") or 0 for m in machines) if machines else None
    r["mp_value"] = data.get("mp_value") or r["mp_items_total"]
    for k in ("al_area_acre", "al_value", "mp_value"):
        if r[k] and not data.get(k):
            r["placeholders"][k] = _num(r[k])
    # choices worked out from other fields: shown as the suggested button until one is picked
    r["suggested"] = {k: r[k] for k in ("ip_asset_type", "ip_area_kind", "ip_locality_class", "ip_occupants")
                      if r[k] and not data.get(k)}


# ---------------------------------------------------------------- checks before sending

_VIEW: ContextVar["FormatView | None"] = ContextVar("format_view", default=None)


def _label(name: str) -> str:
    view = _VIEW.get()
    return view.label(name) if view else ALL_FIELDS[name].label


def _hidden() -> set[str]:
    view = _VIEW.get()
    return view.hidden if view else set()


def checks(data: dict, result: dict, doc_kinds: set[str] | None = None,
           view: "FormatView | None" = None) -> list[tuple[str, str]]:
    """Problems to look at before the report goes out: ('error'|'warn', message). doc_kinds, when given,
    are the kinds of documents attached to the case. view, the report format's layout, gives the labels
    the valuer chose, and fields hidden in that format are not asked for."""
    token = _VIEW.set(view)
    try:
        return _checks(data, result, doc_kinds)
    finally:
        _VIEW.reset(token)


def _checks(data: dict, result: dict, doc_kinds: set[str] | None) -> list[tuple[str, str]]:
    out = own_formula_checks(result)
    if base_format(data) == F170:
        out += form170_checks(data, result, doc_kinds)
        if "IP" not in result.get("f170_schedules", []):
            return out              # agricultural land or machinery only: the building checks don't apply
    return out + property_checks(data, result)


def own_formula_checks(result: dict) -> list[tuple[str, str]]:
    """A value the valuer's own formula gives, but couldn't in this case."""
    out = []
    for target, title, blank, why in result.get("own_problems", []):
        if why.endswith("couldn't be worked out."):
            continue                    # follows from another figure that is already named here
        reason = f"{formulas.value_label(blank, _VIEW.get())} is empty." if blank else why
        out.append(("error" if target in formulas.STEPS else "warn", f"{title} (your formula) is left empty: {reason}"))
    return out


# Form 170's yes/no questions that ask for a document when the answer is yes (see each field's needs_doc)
F170_DOCS = ["ip_covenant", "ip_easement", "ip_tp_scheme", "ip_contribution", "ip_acquisition"]


def _f170_required(data: dict, result: dict) -> list[str]:
    sch = result.get("f170_schedules", [])
    required = ["valuation_reference", "assessee_pan", "asset_description"]
    if "IP" in sch:
        if data.get("property_type") not in OPEN_LAND:
            required += ["const_start_year", "const_method"]
    if "AL" in sch:
        required += ["al_land_type", "al_unit_value", "al_cultivated"]
    if "MP" in sch:
        required += ["mp_type", "mp_description", "mp_approach"]
    return required


def required_names(data: dict, result: dict) -> set[str]:
    """The fields the checks ask for in this case, so the form can mark the pages still missing some."""
    out = set()
    if result.get("f170"):
        out |= set(_f170_required(data, result))
        if "IP" not in result.get("f170_schedules", []):
            return out
    return out | set(_property_required(data, result))


def form170_checks(data: dict, result: dict, doc_kinds: set[str] | None) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    sch = result.get("f170_schedules", [])
    if not sch:
        out.append(("error", "Form 170: choose at least one schedule (IP, AL or MP)."))
    required = _f170_required(data, result)
    missing = [_label(n) for n in required if data.get(n) in (None, "") and n not in _hidden()]
    if not result.get("assessee_name"):
        missing.insert(0, "Assessee's full name")
    if "AL" in sch and not result.get("al_area_acre"):
        missing.append("Area (acres) or the land area")
    if "MP" in sch and not result.get("mp_value"):
        missing.append("Value of the machinery and plant")
    if missing:
        out.append(("error", "Form 170 missing: " + ", ".join(missing) + "."))
    if result.get("valuer_missing"):
        out.append(("error", "Form 170 needs the " + ", ".join(result["valuer_missing"]) + " in Settings."))
    pan = data.get("assessee_pan", "")
    if pan and not PAN_RE.fullmatch(pan.upper().replace(" ", "")):
        out.append(("error", f"The assessee's PAN '{pan}' isn't in the form ABCDE1234F."))
    total = result.get("co_owner_share_total")
    if total is not None and abs(total - 100) > 0.001:
        out.append(("error", f"The co-owners' shares add up to {_num(total)}%, not 100%."))
    if total is None and data.get("ownership") in ("Co-Ownership", "Joint Ownership"):
        out.append(("warn", "Joint or co-ownership: list the co-owners and their shares."))
    if "IP" in sch:
        if not data.get("ip_sales") and not data.get("ip_rate_basis"):
            out.append(("error", "SCH IP: give sale instances in the locality, or the basis of the land rate."))
        if result.get("ip_occupants") == "Both Owner and Tenant" and not data.get("ip_owner_area"):
            out.append(("error", "SCH IP: give the area under owner occupation."))
        if data.get("const_method") in ("By employing labour directly", "Both") and not data.get("build_rates"):
            out.append(("error", "SCH IP: give the basic rates of materials and labour."))
        if data.get("tenure") == "Lease hold" and not (data.get("lessor_name") and data.get("lessee_name")):
            out.append(("warn", "SCH IP: leasehold, but the lessor's or lessee's name is empty."))
        if doc_kinds is not None:
            wanted = [ALL_FIELDS[f].needs_doc for f in F170_DOCS if result.get(f, data.get(f)) == "Yes"]
            if data.get("const_method") in ("By contract", "Both"):
                wanted.append("Contract agreement")
            wanted.append("Site plan (dimensioned)")
            for kind in dict.fromkeys(wanted):
                if kind not in doc_kinds:
                    out.append(("warn", f"Form 170 asks for a document: attach one of kind \"{kind}\" under Documents."))
    if "AL" in sch:
        if not data.get("al_sales") and not data.get("al_rate_basis"):
            out.append(("error", "SCH AL: give sale instances of similar land, or the basis of the unit value."))
        if data.get("al_land_type") == "Other" and not data.get("al_land_type_other"):
            out.append(("error", "SCH AL: the type of land is 'Other', but it isn't described."))
    for name, limit in WORD_LIMITS.items():
        words = len(str(data.get(name, "")).split())
        if words > limit:
            out.append(("warn", f"{_label(name)}: {words} words; Form 170 allows {limit}."))
    return out


def _property_required(data: dict, result: dict) -> list[str]:
    method = result.get("method", method_of(data))
    ptype = data.get("property_type", "")
    required = ["report_format", "owner_name", "property_type", "address1", "village", "taluka",
                "north_doc", "south_doc", "east_doc", "west_doc", "area_doc"]
    industrial = method == LB and ptype in INDUSTRIAL_TYPES
    if industrial:
        required = [n for n in required if n != "area_doc"] + ["land_area_doc", "land_rate", "jantri_land_rate"]
    elif method == LB:
        required += ["land_area_doc", "land_rate", "replacement_rate", "jantri_land_rate"]
    else:
        required += ["const_rate", "jantri_flat_rate"]
    if ptype not in OPEN_LAND:
        required += ["year_built", "jantri_const_rate"]
    if data.get("purchase") == "Yes":
        required.append("purchaser_name")
    return required


def property_checks(data: dict, result: dict) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    method = result.get("method", method_of(data))
    ptype = data.get("property_type", "")
    industrial = method == LB and ptype in INDUSTRIAL_TYPES
    required = _property_required(data, result)
    missing = [_label(n) for n in required if data.get(n) in (None, "") and n not in _hidden()]
    if missing:
        out.append(("error", "Missing: " + ", ".join(missing) + "."))

    def gap(a, b):
        return abs(data[b] - data[a]) / data[a] if data.get(a) and data.get(b) else 0
    if gap("area_doc", "area_site") > 0.10:
        out.append(("warn", f"Site-measured construction area differs from the document area by "
                            f"{gap('area_doc', 'area_site'):.0%}. Explain it in the area comment."))
    if method == LB and gap("land_area_doc", "land_area_site") > 0.05:
        out.append(("warn", f"Site-measured land area differs from the document area by "
                            f"{gap('land_area_doc', 'land_area_site'):.0%}."))

    mv, jv = result.get("market_value"), result.get("jantri_value")
    if mv and jv:
        if mv < jv:
            out.append(("warn", f"Market value is {(jv - mv) / jv:.0%} below the Jantri value. Give reasons in "
                                "the remarks."))
        elif mv > 3 * jv:
            out.append(("warn", f"Market value is {mv / jv:.1f}× the Jantri value. Check the adopted rates."))
    if result.get("age") is not None and result["age"] >= result.get("total_life", 60):
        out.append(("warn", "The building has reached the end of its estimated life."))
    if data.get("year_built") and data["year_built"] > date.today().year:
        out.append(("error", "Construction year is in the future."))
    if data.get("floor_differs") == "yes" and not data.get("floor_as_per_plan"):
        out.append(("error", "Floor differs from the plan, but the floor as per plan is empty."))
    if data.get("occupied_by") == "Tenant Occupied" and not data.get("tenant_name"):
        out.append(("warn", "Tenant occupied, but no tenant name."))
    if data.get("tenure") == "Lease hold" and not data.get("lessor_lessee"):
        out.append(("warn", "Lease hold, but the lessor / lessee is empty."))
    if ptype and ptype not in OPEN_LAND and not data.get("bu_no") and \
            "B.U. Permission" not in data.get("docs_provided", ""):
        out.append(("warn", "No B.U. permission recorded for a completed building."))
    if industrial and not data.get("shed_items"):
        out.append(("error", "Add the buildings in the industrial buildings table."))
    if industrial and data.get("shed_items") and data.get("shed_discount_pct") is None:
        out.append(("error", "Enter the discounting factor for the industrial buildings."))
    if industrial and not result.get("shed_area"):
        out.append(("warn", "No built-up areas in the buildings table, so there is no construction area for Jantri."))
    if "__" in data.get("cons_illegal", ""):
        out.append(("error", "Fill in the blanks (__) in the violations text."))
    if data.get("attaching_docs") == "yes" and not data.get("docs_provided"):
        out.append(("warn", "Attaching documents, but none are listed as provided."))
    if not result.get("coords"):
        out.append(("warn", "No location coordinates: paste the Google location."))
    for k in ("rate_range_below", "rate_range_above", "land_range_below", "land_range_above"):
        v = data.get(k)
        if v is not None and not 0 <= v <= 50:
            out.append(("warn", f"{_label(k)} is {_num(v)}%: a range is usually within 0 to 50%."))
    return out


# ---------------------------------------------------------------- Indian formatting

def inr(amount: float | None, symbol: bool = True) -> str:
    """12345678 → ₹1,23,45,678 (Indian digit grouping)."""
    if not isinstance(amount, (int, float)):   # None, or an empty value from a template
        return ""
    neg, n = amount < 0, int(xround(abs(amount)))
    s = str(n)
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        head = ",".join(re.findall(r"\d{1,2}", head[::-1]))[::-1]
        s = f"{head},{tail}"
    return ("-" if neg else "") + ("₹" if symbol else "") + s


_ONES = ["", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Eleven", "Twelve",
         "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen", "Eighteen", "Nineteen"]
_TENS = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]


def _two(n: int) -> str:
    return _ONES[n] if n < 20 else (_TENS[n // 10] + (" " + _ONES[n % 10] if n % 10 else ""))


def _three(n: int) -> str:
    h, rest = divmod(n, 100)
    return " ".join(p for p in ((_ONES[h] + " Hundred") if h else "", _two(rest) if rest else "") if p)


def in_words(amount: float | None) -> str:
    """Amount in words, Indian system: 12500000 → 'Rupees One Crore Twenty Five Lakh Only'."""
    if not isinstance(amount, (int, float)):
        return ""
    n = int(xround(amount))
    if n == 0:
        return "Rupees Zero Only"
    parts = []
    crore, n = divmod(n, 10_000_000)
    lakh, n = divmod(n, 100_000)
    thousand, n = divmod(n, 1000)
    if crore:
        parts.append((in_words(crore)[7:-5] if crore >= 100 else _two(crore)) + " Crore")
    if lakh:
        parts.append(_two(lakh) + " Lakh")
    if thousand:
        parts.append(_two(thousand) + " Thousand")
    if n:
        parts.append(_three(n))
    return "Rupees " + " ".join(parts) + " Only"


# ---------------------------------------------------------------- report formats the valuer edits

CUSTOM_KINDS = {"text": "Short text", "textarea": "Long text", "number": "Number", "money": "Amount (₹)",
                "date": "Date", "toggle": "Yes / No switch", "select": "Choice from a list"}
LOCKED = {"report_format"}           # always shown: it is how a format is chosen
LOCKED_SECTIONS = {"report"}


def base_format(data: dict) -> str:
    """The standard format whose rules apply: a copied format remembers the one it came from."""
    return data.get("report_base") or data.get("report_format") or ""


def slug(text: str, prefix: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:40] or "field"
    return f"{prefix}{s}"


def custom_field(name: str, d: dict) -> F:
    kind = d.get("kind") if d.get("kind") in CUSTOM_KINDS else "text"
    options = ["Yes", "No"] if kind == "toggle" else [str(o) for o in d.get("options", []) if str(o).strip()]
    if kind == "select" and not options:
        kind = "text"
    return F(name, d.get("label") or name, kind=kind, options=options, help=d.get("help", ""),
             default="No" if kind == "toggle" else "", wide=kind == "textarea")


class FormatView:
    """One report format: which sections and fields its form shows, in what order and under what names.

    layout, as stored:
      {"sections": [{"key", "title"?, "hidden"?, "fields": [{"name", "label"?, "help"?, "hidden"?}]}],
       "custom":   {field name: {"label", "kind", "options"?, "help"?}},
       "custom_sections": {section key: title}}
    An empty layout is the standard form. Fields and sections added to the program later, and so missing
    from a saved layout, appear at their standard place, so an update never loses a field."""

    def __init__(self, name: str, base: str, layout: dict | None = None, format_names: list[str] | None = None):
        self.name, self.base = name, base
        self.layout = layout or {}
        self.format_names = list(STANDARD_FORMATS) if format_names is None else format_names
        self.custom = {n: custom_field(n, d) for n, d in (self.layout.get("custom") or {}).items()}
        self._build()

    def _field(self, name: str) -> F | None:
        if name == "report_format":
            return replace(ALL_FIELDS[name], options=list(self.format_names))
        return self.custom.get(name) or ALL_FIELDS.get(name)

    def _build(self):
        saved = [s for s in self.layout.get("sections", []) if isinstance(s, dict) and s.get("key")]
        custom_sections = self.layout.get("custom_sections") or {}
        standard = {key: (title, [f.name for f in fs]) for key, title, fs in SECTIONS}
        order: list[str] = [s["key"] for s in saved if s["key"] in standard or s["key"] in custom_sections]
        for i, (key, _, _) in enumerate(SECTIONS):        # sections new to this layout, at their standard place
            if key not in order:
                before = next((k for k, _, _ in reversed(SECTIONS[:i]) if k in order), None)
                order.insert(order.index(before) + 1 if before else 0, key)
        by_key = {s["key"]: s for s in saved}
        placed: set[str] = set()
        self.sections: list[dict] = []
        for key in dict.fromkeys(order):
            s = by_key.get(key, {})
            entries = []
            for e in s.get("fields", []):
                n = e.get("name") if isinstance(e, dict) else None
                if n and n not in placed and self._field(n):
                    entries.append(dict(e))
                    placed.add(n)
            self.sections.append({"key": key, "title": s.get("title") or standard.get(key, (custom_sections.get(key),))[0]
                                  or key, "hidden": bool(s.get("hidden")) and key not in LOCKED_SECTIONS,
                                  "custom": key not in standard, "fields": entries})
        keys = [s["key"] for s in self.sections]
        for key, _, fs in SECTIONS:                       # fields new to this layout, after their standard neighbour
            for i, f in enumerate(fs):
                if f.name in placed:
                    continue
                target = next((s for s in self.sections if any(e["name"] in [g.name for g in fs[:i]]
                                                               for e in s["fields"])), None) \
                    or self.sections[keys.index(key)]
                names = [e["name"] for e in target["fields"]]
                prev = next((g.name for g in reversed(fs[:i]) if g.name in names), None)
                target["fields"].insert(names.index(prev) + 1 if prev else 0, {"name": f.name})
                placed.add(f.name)
        for n in self.custom:                             # the valuer's own fields not placed anywhere yet
            if n not in placed:
                self.sections[-1]["fields"].append({"name": n})
        for s in self.sections:
            for e in s["fields"]:
                if e["name"] in LOCKED:
                    e.pop("hidden", None)

    # what the form and the checks need
    def effective(self, entry: dict) -> F:
        f = self._field(entry["name"])
        changes = {k: entry[k] for k in ("label", "help") if entry.get(k)}
        return replace(f, **changes) if changes else f

    def visible_sections(self) -> list[tuple[str, str, list[F]]]:
        return [(s["key"], s["title"], [self.effective(e) for e in s["fields"] if not e.get("hidden")])
                for s in self.sections if not s["hidden"]]

    @property
    def hidden(self) -> set[str]:
        out = set()
        for s in self.sections:
            for e in s["fields"]:
                if s["hidden"] or e.get("hidden"):
                    out.add(e["name"])
        return out

    @property
    def known(self) -> dict[str, F]:
        """Every field a case in this format can hold: hidden fields too, so their saved answers stay."""
        out = {n: f for n, f in ALL_FIELDS.items()}
        out["report_format"] = self._field("report_format")
        out.update(self.custom)
        return out

    def label(self, name: str) -> str:
        for s in self.sections:
            for e in s["fields"]:
                if e["name"] == name:
                    return e.get("label") or self._field(name).label
        f = self._field(name)
        return f.label if f else name

    def to_layout(self) -> dict:
        """What is stored: only what differs from the field list, so later program updates still show."""
        standard_titles = {k: t for k, t, _ in SECTIONS}
        sections = []
        for s in self.sections:
            fields_out = []
            for e in s["fields"]:
                fields_out.append({k: v for k, v in e.items() if k == "name" or v})
            entry = {"key": s["key"], "fields": fields_out}
            if s["hidden"]:
                entry["hidden"] = True
            if s["custom"] or s["title"] != standard_titles.get(s["key"]):
                entry["title"] = s["title"]
            sections.append(entry)
        return {"sections": sections,
                "custom": {n: {k: v for k, v in (self.layout.get("custom") or {}).get(n, {}).items()} for n in self.custom},
                "custom_sections": {s["key"]: s["title"] for s in self.sections if s["custom"]}}

    # editing, from the Formats screen
    def section(self, key: str) -> dict:
        return next(s for s in self.sections if s["key"] == key)

    def entry(self, name: str) -> tuple[dict, dict]:
        """(section, field entry) for a field name."""
        for s in self.sections:
            for e in s["fields"]:
                if e["name"] == name:
                    return s, e
        raise KeyError(name)

    def is_custom(self, name: str) -> bool:
        return name in self.custom

    def add_field(self, section_key: str, label: str, kind: str, options: list[str] | None = None,
                  help_text: str = "") -> str:
        label = " ".join(label.split())[:120]
        if not label:
            raise ValueError("Give the field a name.")
        name, n = slug(label, "x_"), 2
        while name in ALL_FIELDS or name in self.custom:
            name, n = f"{slug(label, 'x_')}_{n}", n + 1
        d = {"label": label, "kind": kind if kind in CUSTOM_KINDS else "text",
             "options": [o.strip() for o in (options or []) if o.strip()], "help": help_text.strip()}
        self.layout.setdefault("custom", {})[name] = d
        self.custom[name] = custom_field(name, d)
        self.section(section_key)["fields"].append({"name": name})
        return name

    def update_custom(self, name: str, kind: str | None = None, options: list[str] | None = None):
        d = self.layout.setdefault("custom", {})[name]
        if kind is not None:
            d["kind"] = kind if kind in CUSTOM_KINDS else "text"
        if options is not None:
            d["options"] = [o.strip() for o in options if o.strip()]
        self.custom[name] = custom_field(name, d)

    def add_section(self, title: str) -> str:
        title = " ".join(title.split())[:80]
        if not title:
            raise ValueError("Give the section a name.")
        key, n = slug(title, "xs_"), 2
        while any(s["key"] == key for s in self.sections):
            key, n = f"{slug(title, 'xs_')}_{n}", n + 1
        self.layout.setdefault("custom_sections", {})[key] = title
        self.sections.append({"key": key, "title": title, "hidden": False, "custom": True, "fields": []})
        return key

    def remove(self, name_or_key: str):
        """Take one of the valuer's own fields or sections out of this format. Standard ones can only be
        hidden. Answers already saved in cases stay in them."""
        if name_or_key in self.custom:
            s, e = self.entry(name_or_key)
            s["fields"].remove(e)
            del self.custom[name_or_key]
            self.layout.get("custom", {}).pop(name_or_key, None)
            return
        s = self.section(name_or_key)
        if not s["custom"]:
            raise ValueError("Standard sections can be hidden, not removed.")
        if any(not self.is_custom(e["name"]) for e in s["fields"]):
            raise ValueError("Move the standard fields out of this section first, or hide it.")
        for e in list(s["fields"]):
            self.remove(e["name"])
        self.sections.remove(s)
        self.layout.get("custom_sections", {}).pop(name_or_key, None)

    def move(self, name_or_key: str, step: int):
        """Up (-1) or down (+1): a field within its section, or a whole section."""
        if any(s["key"] == name_or_key for s in self.sections):
            items = self.sections
            i = next(i for i, s in enumerate(items) if s["key"] == name_or_key)
        else:
            sec, e = self.entry(name_or_key)
            items, i = sec["fields"], sec["fields"].index(e)
        j = i + step
        if 0 <= j < len(items):
            items[i], items[j] = items[j], items[i]

    def move_to(self, name: str, section_key: str):
        sec, e = self.entry(name)
        sec["fields"].remove(e)
        self.section(section_key)["fields"].append(e)


# ---------------------------------------------------------------- set phrases in a text (documents, amenities…)

def _phrase_pattern(phrase: str) -> re.Pattern:
    """The phrase as an entry of its own: "Approved Plan" is not found inside "New Approved Plan"."""
    return re.compile(r"(^|[,\n])([ \t]*●?[ \t]*)" + re.escape(phrase) + r"[ \t]*(?=$|[,\n])", re.I)


def has_phrase(text: str, phrase: str) -> bool:
    return bool(_phrase_pattern(phrase).search(text or ""))


def set_phrase(text: str, phrase: str, on: bool, joiner: str = ", ") -> str:
    """Put a phrase in the text, or take it out, leaving everything typed by hand as it is."""
    text = (text or "").rstrip()
    if on == has_phrase(text, phrase):
        return text
    if on:
        if joiner.startswith("\n"):
            return (text + joiner if text else joiner.lstrip("\n")) + phrase
        return (text.rstrip(",") + joiner + phrase) if text else phrase
    m = _phrase_pattern(phrase).search(text)
    left, right = text[:m.start()], text[m.end():]
    if not left:
        right = right.lstrip(",\n ") if not joiner.startswith("\n") else right.lstrip("\n")
    return (left + right).strip(" ") if not joiner.startswith("\n") else (left + right)
