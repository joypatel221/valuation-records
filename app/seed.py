"""Fake Ahmedabad cases for demos and screenshots. Never run this against real data.

    set VALUATION_DATA_DIR=demo-data
    python -m app.seed

The names, numbers and rates below are invented. The demo password is DEMO_PASSWORD.
"""

from __future__ import annotations

import random
import sys
from datetime import date, timedelta

from . import fields, vault
from .config import DATA_DIR
from .db import (Bank, Branch, Case, Client, Property, ReportFormat, SessionLocal, get_settings, init_db,
                 set_setting)
from .fields import STANDARD_FORMATS

DEMO_PASSWORD = "demo-valuer-2026"

# locality: (lat, lng, composite rate ₹/sq m for flats, land rate ₹/sq m, TP scheme, authority, taluka)
LOCALITIES = {
    "Bopal": (23.0336, 72.4637, 52000, 70000, "1", "AUDA", "Daskroi"),
    "South Bopal": (23.0150, 72.4700, 55000, 75000, "1", "AUDA", "Daskroi"),
    "Shela": (23.0010, 72.4580, 46000, 60000, "3", "AUDA", "Sanand"),
    "Satellite": (23.0300, 72.5170, 85000, 150000, "3", "AMC", "Vejalpur"),
    "Prahladnagar": (23.0120, 72.5100, 90000, 160000, "84", "AMC", "Vejalpur"),
    "Vastrapur": (23.0370, 72.5290, 95000, 170000, "1", "AMC", "Ghatlodia"),
    "Thaltej": (23.0500, 72.5030, 82000, 140000, "37", "AMC", "Ghatlodia"),
    "Gota": (23.1020, 72.5400, 50000, 65000, "41", "AMC", "Ghatlodia"),
    "Chandkheda": (23.1100, 72.5850, 46000, 60000, "43", "AMC", "Sabarmati"),
    "Naranpura": (23.0560, 72.5560, 72000, 120000, "28", "AMC", "Ahmedabad City"),
    "Maninagar": (22.9960, 72.6030, 58000, 90000, "6", "AMC", "Maninagar"),
    "Nikol": (23.0470, 72.6650, 40000, 50000, "102", "AMC", "Asarwa"),
}
BUILDINGS = ["Shaligram Residency", "Sun Orchid", "Shivalik Heights", "Aaryan Gloria", "Sarthak Platinum",
             "Pushpak Elegance", "Sangath Pure", "Navkar Avenue", "Shrinand Sky", "Gala Haven", "Swati Crimson",
             "Ganesh Meridian", "Satyam Greens", "Raghuvir Prime", "Shilp Residency"]
FIRST = ["Rakesh", "Nilesh", "Hetal", "Kinjal", "Bhavesh", "Jignesh", "Pooja", "Dhruv", "Krupa", "Mehul",
         "Nirali", "Paresh", "Riddhi", "Sagar", "Tejal", "Vishal"]
SURNAMES = ["Shah", "Patel", "Mehta", "Desai", "Joshi", "Trivedi", "Bhatt", "Parikh", "Thakkar", "Vyas"]
BANKS = [("State Bank of India", "SBI", ["Bopal", "Satellite", "Naranpura"]),
         ("Union Bank of India", "UBI", ["Gota", "Thaltej", "Drive in road"]),
         ("Central Bank of India", "CBI", ["Maninagar", "Chandkheda"]),
         ("Bank of India", "BOI", ["Prahladnagar"])]
FORM170_COMMON = {"report_format": "Form 170", "valuation_reference": "Demo notice no. 2026/001",
                  "assessee_pan": "AAAPZ1234C", "ip_covenant": "No", "ip_easement": "No", "ip_contribution": "No",
                  "ip_acquisition": "No"}
FORMAT = {"SBI": "SBI", "UBI": "CBI,UBI", "CBI": "CBI,UBI", "BOI": "CBI,UBI"}


def run(n_cases: int = 30, seed: int = 7) -> None:
    rnd = random.Random(seed)
    if vault.exists():
        sys.exit(f"{DATA_DIR} is already set up. Use an empty VALUATION_DATA_DIR for demo data.")
    vault.create(DEMO_PASSWORD)
    init_db()
    with SessionLocal() as db:
        set_setting(db, "practice_name", "Demo Valuation Practice")
        set_setting(db, "valuer_name", "Demo Valuer")
        set_setting(db, "first_ref_no", "880")
        set_setting(db, "firm_codes", "N, BA, B, A")
        set_setting(db, "registration_no", "DEMO/RV/0001")
        set_setting(db, "valuer_pan", "AAAPD1234Q")
        set_setting(db, "practice_address", "Demo address, Ahmedabad")
        branches = []
        for name, short, brs in BANKS:
            bank = Bank(name=name, short=short)
            db.add(bank)
            for br in brs:
                b = Branch(bank=bank, name=br)
                db.add(b)
                branches.append(b)
        db.flush()
        for name in STANDARD_FORMATS:
            db.add(ReportFormat(name=name, base=name, position=STANDARD_FORMATS.index(name), layout={}))
        settings = get_settings(db)
        start = date.today() - timedelta(days=720)
        for i in range(n_cases):
            loc = rnd.choice(list(LOCALITIES))
            lat, lng, comp_rate, land_rate, tp, auth, taluka = LOCALITIES[loc]
            allotted = start + timedelta(days=int(i * 720 / n_cases) + rnd.randint(0, 10))
            age_days = (date.today() - allotted).days
            status = ("paid" if age_days > 90 else "invoiced" if age_days > 45 else "sent" if age_days > 20
                      else rnd.choice(["allotted", "site_visit", "draft"]))
            surname = rnd.choice(SURNAMES)
            case = Case(ref_no=880 + i, status=status, branch=rnd.choice(branches), purpose=rnd.choice(["Housing Loan", "Mortgage loan", "Financial Review"]),
                        allotment_date=allotted,
                        inspection_date=allotted + timedelta(days=1) if status != "allotted" else None,
                        report_date=allotted + timedelta(days=3) if status in ("sent", "invoiced", "paid") else None,
                        fee=rnd.choice([2500, 3000, 3500, 4000]), allotted_by="Branch manager")
            case.clients = [Client(position=0, name=f"{rnd.choice(FIRST)} {surname}", phone=f"9800000{rnd.randint(100, 999)}",
                                   role="Purchaser")]
            if rnd.random() < 0.5:
                case.clients.append(Client(position=1, name=f"{rnd.choice(FIRST)} {surname}", role="Purchaser"))
            built_year = rnd.randint(2008, 2024)
            growth = 1 + 0.04 * (allotted.year - 2025)
            bungalow = rnd.random() < 0.3
            surname2 = rnd.choice(FIRST) + " " + surname
            data = {
                "report_format": FORMAT[case.branch.bank.short], "firm": "N", "valuation_date": None,
                "value_type": "Market Value", "purchase": "No", "owner_name": "Mr. " + surname2,
                "identified_by": "Mr. " + surname2, "ownership": "Sole Ownership", "property_class": "Residential",
                "city": "Ahmedabad", "district": "Ahmedabad", "locality": loc, "taluka": taluka, "village": loc,
                "tp_scheme": f"TPS no.- {tp} ({loc})", "fp_no": f"F.P. no.- {rnd.randint(10, 250)}",
                "survey_no": f"Survey no.- {rnd.randint(100, 999)}", "sub_district": "Ahmedabad- 3",
                "pincode": "3800" + str(rnd.randint(51, 61)),
                "latitude": round(lat + rnd.uniform(-0.006, 0.006), 6),
                "longitude": round(lng + rnd.uniform(-0.006, 0.006), 6),
                "north_doc": "Society road", "south_doc": "Adjoining property", "east_doc": "Passage",
                "west_doc": "Open space", "docs_provided": "Sale Deed, Index-2, Approved Plan, B.U. Permission",
                "attaching_docs": "no", "locality_status": "Well Developed", "locality_type": "Residential",
                "surrounded_by": "Residential cum Commercial", "locality_class": "Middle-higher",
                "classification": "Urban", "structure": "R.C.C. Frame Structure", "jantri_const_rate": 19800, "year_built": built_year,
                "total_life": 60, "foundation": "R.C.C. isolated/combined column footing", "quality": "A-class",
                "tenure": "Free hold", "occupied_by": "Owner Occupied",
                "plan_no": f"BLNBR/{rnd.randint(1000, 9999)} dated 15/06/{built_year - 3}",
                "bu_no": f"BU/{rnd.randint(1000, 9999)} dated 20/03/{built_year}",
                "approving_authority": auth, "under_limit_of": auth, "area_unit": "sq. m.",
                "area_doc_source": "Approved Plan and B.U. Permission",
                "civic_amenities": "Hospital, Bank, School, Temple, Transportation, Market etc. are available in the vicinity.",
                "valuation_remarks": "Rate adopted after local enquiry and recent transactions in the vicinity.",
                "insurance_rate": 25000,
            }
            if i % 10 == 4:   # an industrial unit, valued building by building
                land = rnd.choice([2500.0, 4200.0, 6800.0])
                data.update({
                    "report_type": "L&B", "property_class": "Industrial", "property_type": "Property",
                    "unit_no": f"Plot no.- {rnd.randint(10, 400)}", "address1": "Demo Industrial Estate",
                    "address2": "Phase-II", "building_type": "Industrial", "locality_type": "Industrial",
                    "structure": "Industrial R.C.C. frame Str. with Sheet Roof Shed", "jantri_const_rate": 17000, "lifts": "No lift",
                    "land_area_doc": land, "land_area_doc_type": "Plot area", "land_doc_source": "Sale deed",
                    "land_rate": round(land_rate * 0.35 * growth, -2), "jantri_land_rate": round(land_rate * 0.15, -2),
                    "shed_built": f"{built_year}-{(built_year + 1) % 100:02d}", "shed_discount_pct": 45,
                    "shed_items": [
                        {"desc": "Production shed - R.C.C. columns, MS truss, sheet roof, avg. ht. 8 m",
                         "area": round(land * 0.35), "rate": 7000},
                        {"desc": "Godown - MS frame structure with sheet roof", "area": round(land * 0.12), "rate": 5000},
                        {"desc": "Two storied office - R.C.C. frame structure", "area": 120, "rate": 11000},
                        {"desc": "R.C.C. roads and flooring within compound", "lump": 1500000},
                        {"desc": "Compound wall with gate", "lump": 800000},
                    ],
                    "shed_excluded": [
                        {"desc": "Security cabin near gate - Bk. M. L.B. str., within building control line", "area": 12},
                        {"desc": "New shed - under construction, columns and roof truss erected", "area": 640},
                    ],
                })
            elif bungalow:
                land = rnd.choice([150.0, 210.5, 268.0, 334.4, 420.0])
                data.update({
                    "report_type": "L&B", "property_type": "Bungalow", "property_subtype": "Individual",
                    "unit_no": f"Bungalow no.- {rnd.randint(1, 60)}", "address1": rnd.choice(BUILDINGS) + " Bungalows",
                    "building_floors": "Ground plus one floor", "building_type": "Residential",
                    "area_doc": round(land * rnd.uniform(0.9, 1.3), 2), "area_doc_type": "Built up area",
                    "land_area_doc": land, "land_area_doc_type": "Net Plot area", "land_doc_source": "Sale deed",
                    "land_rate": round(land_rate * rnd.uniform(0.9, 1.1) * growth, -3),
                    "replacement_rate": 25000, "part_c_amount": rnd.choice([0, 500000, 1000000]),
                    "jantri_land_rate": round(land_rate * 0.4, -2), "plot_position": "Intermittent Plot",
                    "lifts": "No lift", "water": auth, "drainage": f"Public Sewer of {auth}",
                })
            else:
                unit = f"{rnd.choice('ABCD')}-{rnd.randint(1, 12)}0{rnd.randint(1, 4)}"
                area = rnd.choice([62.5, 71.0, 85.3, 99.0, 115.6, 138.2, 162.0])
                data.update({
                    "report_type": "Composite", "property_type": "Flat", "unit_no": f"Flat no.- {unit}",
                    "address1": rnd.choice(BUILDINGS), "address2": f"Near {loc} cross road",
                    "building_floors": "Ground plus twelve floors", "building_type": "Residential",
                    "building_height": "High rise", "no_of_units": "52 flats in block", "lifts": "Two lifts",
                    "area_doc": area, "area_doc_type": "Built up area",
                    "const_rate": round(comp_rate * rnd.uniform(0.9, 1.1) * growth, -2),
                    "jantri_flat_rate": round(comp_rate * 0.42, -2), "water": auth,
                    "drainage": f"Public Sewer of {auth}", "amenities": "Allotted Parking, Lift, CCTV surveillance",
                })
            if i == 14:       # an industrial unit valued for income tax: Form 170 with buildings and machinery
                data.update(FORM170_COMMON, f170_ip="Yes", f170_mp="Yes", const_start_year=built_year - 1,
                            const_method="By contract", fsi_permissible=1.0, fsi_used_pct=38,
                            asset_description="Industrial unit with production shed, godown and office building "
                                              "on a plot in a developed industrial estate",
                            ip_rate_basis="Recent sales of industrial plots in the same estate.",
                            mp_type="Plant", mp_description="Chemical processing plant with reactors and utilities",
                            mp_approach="Present price of similar new machinery from supplier quotations, less "
                                        "depreciation for age and condition.",
                            machines=[{"desc": "SS reactor 5 KL", "make": "Demo Engineering", "year": 2018,
                                       "new_price": 2400000, "value": 1450000},
                                      {"desc": "Cooling tower", "make": "Demo Cooling", "year": 2018,
                                       "new_price": 900000, "value": 520000}],
                            co_owners=[{"name": "Demo Partner One", "share": 50}, {"name": "Demo Partner Two", "share": 50}],
                            ownership="Co-Ownership")
            elif i == 9:      # agricultural land for income tax: Form 170, SCH AL only
                data.update(FORM170_COMMON, f170_ip="No", f170_al="Yes", report_type="L&B",
                            property_class="Agricultural", property_type="Land", unit_no="",
                            address1="Survey no. land", land_area_doc=12140.0, land_area_doc_type="Plot area",
                            land_doc_source="VF-7&12", al_land_type="Chahi", al_land_revenue=48,
                            al_crops="Wheat, cotton", al_irrigation="Electric tube well", al_habitation="Village",
                            al_approach_road="Yes", al_cultivated="Self", al_unit_value=9000000,
                            land_rate=2200, jantri_land_rate=900,  # ₹90 lakh an acre is about ₹2,200 a sq. m.
                            al_features="Fertile black soil, level land, approach from the village road.",
                            al_transport="Village road to the APMC market about 8 km away.",
                            asset_description="Agricultural land under cultivation, with a tube well",
                            al_sales=[{"name": "Survey no. 211", "address": "Same village", "reg_no": "1234/2026",
                                       "price": 27000000, "area": "3 acres"}])
            data = {k: v for k, v in data.items() if v is not None}
            settings = {**settings, "firm_codes": "N"}
            result = fields.compute(data, settings, case.report_date)
            prop = Property(data=data)
            from .services import refresh_search_columns
            refresh_search_columns(prop, result)
            case.property = prop
            db.add(case)
        db.commit()
    print(f"Demo data created in {DATA_DIR} ({n_cases} cases). Password: see DEMO_PASSWORD in app/seed.py")


if __name__ == "__main__":
    run()
