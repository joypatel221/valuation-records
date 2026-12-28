"""What the app does, without any screen: create and save cases, property details, documents, banks,
settings and backups. The desktop windows call these, so every rule lives in one place."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import threading
import uuid
import zipfile
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from sqlalchemy import func, or_, select

from . import backup, fields, formulas, photos, storage, vault
from .config import BACKUP_DIR, BACKUP_EVERY_HOURS, MAX_UPLOAD_BYTES
from .db import (DOCUMENT_KINDS, PHOTO_KINDS, PHOTO_PLACES, STATUSES, AuditLog, Bank, Branch, Case, Client, Document,
                 Letterhead, Property, ReportDraft, ReportFormat, ReportPhoto, ReportTemplate, Stamp, SessionLocal, Setting, audit,
                 get_settings, next_ref_no, set_setting)

CLIENT_ROLES = ["Owner", "Purchaser", "Willing purchaser", "Co-applicant"]
NEARBY_KM = 1.0


class Problem(Exception):
    """Something the valuer has to put right; the message is shown to him as it is."""


# ---------------------------------------------------------------- first run and unlocking

def setup(practice_name: str, valuer_name: str, first_ref_no: int, password: str, password2: str) -> tuple[bytes, str]:
    """Create the vault and the practice settings. Returns the data key and the recovery key (shown once)."""
    if vault.exists():
        raise Problem("This laptop is already set up.")
    if problem := vault.password_problem(password):
        raise Problem(problem)
    if password != password2:
        raise Problem("The two passwords don't match.")
    key, recovery = vault.create(password)
    with SessionLocal() as db:
        set_setting(db, "practice_name", practice_name.strip())
        set_setting(db, "valuer_name", valuer_name.strip())
        set_setting(db, "first_ref_no", str(max(1, int(first_ref_no or 1))))
        audit(db, "setup")
        db.commit()
    return key, recovery


_failures: list[float] = []


def too_many_failures() -> bool:
    cutoff = datetime.now().timestamp() - 15 * 60
    _failures[:] = [t for t in _failures if t > cutoff]
    return len(_failures) >= 8


def unlock(password: str) -> bytes:
    if too_many_failures():
        raise Problem("Too many wrong passwords. Wait 15 minutes, or use your recovery key.")
    key = vault.unlock(password)
    with SessionLocal() as db:
        audit(db, "unlock" if key else "unlock_failed")
        db.commit()
    if key is None:
        _failures.append(datetime.now().timestamp())
        raise Problem("Wrong password.")
    _failures.clear()
    return key


def recover(recovery_key: str, new_password: str) -> bytes:
    if too_many_failures():
        raise Problem("Too many attempts. Wait 15 minutes.")
    key = vault.unlock_with_recovery(recovery_key)
    if key is None:
        _failures.append(datetime.now().timestamp())
        raise Problem("That recovery key didn't work.")
    if problem := vault.password_problem(new_password):
        raise Problem(problem)
    vault.set_password(key, new_password)
    with SessionLocal() as db:
        audit(db, "password_reset_with_recovery_key")
        db.commit()
    return key


def change_password(key: bytes, current: str, new: str) -> None:
    if vault.unlock(current) is None:
        raise Problem("Your current password was wrong.")
    if problem := vault.password_problem(new):
        raise Problem(problem)
    vault.set_password(key, new)
    with SessionLocal() as db:
        audit(db, "password_changed")
        db.commit()


# ---------------------------------------------------------------- cases

def search(db, q: str = "", status: str = "", bank_id: int = 0, limit: int = 300) -> list[Case]:
    stmt = select(Case).outerjoin(Property).outerjoin(Branch, Case.branch_id == Branch.id)
    if status:
        stmt = stmt.where(Case.status == status)
    if bank_id:
        stmt = stmt.where(Branch.bank_id == bank_id)
    q = q.strip()[:100]
    if q:
        like = f"%{q}%"
        conds = [Property.building.ilike(like), Property.locality.ilike(like), Property.tp_scheme.ilike(like),
                 Property.fp_no.ilike(like),
                 Case.id.in_(select(Client.case_id).where(or_(Client.name.ilike(like), Client.phone.ilike(like))))]
        if q.isdigit():
            conds.append(Case.ref_no == int(q))
        stmt = stmt.where(or_(*conds))
    return list(db.scalars(stmt.order_by(Case.ref_no.desc()).limit(limit)).unique().all())


def branches(db) -> list[Branch]:
    return list(db.scalars(select(Branch).join(Bank).order_by(Bank.name, Branch.name)).all())


def banks(db) -> list[Bank]:
    return list(db.scalars(select(Bank).order_by(Bank.name)).all())


def find_or_add_branch(db, bank_text: str, branch_name: str) -> Branch:
    """Quick add from the new-case form. Matches an existing bank by short or full name (any case),
    otherwise creates it with the typed text as both, to be completed later under Banks."""
    bank_text, branch_name = " ".join(bank_text.split())[:120], " ".join(branch_name.split())[:120]
    low = bank_text.lower()
    bank = db.scalar(select(Bank).where(or_(func.lower(Bank.short) == low, func.lower(Bank.name) == low)))
    if bank is None:
        bank = Bank(name=bank_text, short=bank_text if len(bank_text) <= 20 else "")
        db.add(bank)
        db.flush()
        audit(db, "bank_added", name=bank_text)
    branch = db.scalar(select(Branch).where(Branch.bank_id == bank.id, func.lower(Branch.name) == branch_name.lower()))
    if branch is None:
        branch = Branch(bank_id=bank.id, name=branch_name, city=home_city(db))
        db.add(branch)
        db.flush()
        audit(db, "branch_added", bank=bank.short or bank.name, name=branch_name)
    return branch


def save_clients(case: Case, rows: list[tuple[str, str, str]]) -> None:
    """rows: (name, phone, role). Blank names are dropped."""
    case.clients.clear()
    for i, (name, phone, role) in enumerate(rows):
        name = " ".join(str(name).split())[:160]
        if name:
            case.clients.append(Client(position=i, name=name, phone=str(phone).strip()[:30],
                                       role=role if role in CLIENT_ROLES else "Owner"))


def home_city(db) -> str:
    """The city to start a new branch or property with: the one used last, or the practice's own place."""
    last = db.scalars(select(Property).order_by(Property.id.desc()).limit(1)).first()
    return ((last.data or {}).get("city") if last else "") or get_settings(db).get("valuer_place", "")


def create_case(db, *, branch_id: int | None, new_bank: str = "", new_branch: str = "", purpose: str = "",
                allotted_by: str = "", allotment_date: date | None = None,
                clients: list[tuple[str, str, str]]) -> Case:
    case = Case(ref_no=next_ref_no(db), status="allotted", purpose=purpose[:60], allotted_by=allotted_by.strip()[:120],
                allotment_date=allotment_date or date.today())
    case.branch_id = branch_id if branch_id and db.get(Branch, branch_id) else None
    if new_bank.strip() or new_branch.strip():
        if not (new_bank.strip() and new_branch.strip()):
            raise Problem("To add a branch here, fill in both the bank and the branch.")
        case.branch_id = find_or_add_branch(db, new_bank, new_branch).id
    save_clients(case, clients)
    if not case.clients:
        raise Problem("Enter at least one client name.")
    settings = get_settings(db)
    firms = firm_codes(settings)
    last = db.scalars(select(Property).order_by(Property.id.desc()).limit(1)).first()
    city = home_city(db)
    case.property = Property(data={k: v for k, v in {
        "district": ((last.data or {}).get("district") if last else "") or city, "city": city, "area_unit": "sq. m.", "firm": firms[0] if firms else "",
        "total_life": fields.to_number(settings.get("total_life_years")) or 60}.items() if v})
    db.add(case)
    db.flush()
    audit(db, "case_created", case.id, ref_no=case.ref_no)
    db.commit()
    return case


def update_case(db, case: Case, *, status: str, branch_id: int | None, purpose: str, allotted_by: str,
                allotment_date: date | None, inspection_date: date | None, report_date: date | None,
                fee, notes: str, clients: list[tuple[str, str, str]]) -> None:
    old_status = case.status
    if status in dict(STATUSES):
        case.status = status
    case.branch_id = branch_id if branch_id and db.get(Branch, branch_id) else None
    case.purpose, case.allotted_by = purpose[:60], allotted_by.strip()[:120]
    case.allotment_date, case.inspection_date, case.report_date = allotment_date, inspection_date, report_date
    case.fee = fields.to_number(fee) if fee not in (None, "") else None
    case.notes = notes[:5000]
    save_clients(case, clients)
    if case.status == "site_visit" and not case.inspection_date:
        case.inspection_date = date.today()
    if case.status in ("draft", "sent") and not case.report_date:
        case.report_date = date.today()
    audit(db, "case_updated", case.id, **({"status": [old_status, case.status]} if old_status != case.status else {}))
    db.commit()


def delete_case(db, case: Case, confirm: str) -> None:
    if confirm.strip() != str(case.ref_no):
        raise Problem(f"Type the reference number {case.ref_no} to confirm deleting.")
    stored = [d.stored_name for d in case.documents]
    case_id, ref = case.id, case.ref_no
    db.delete(case)
    audit(db, "case_deleted", case_id, ref_no=ref)
    db.commit()
    for name in stored:   # backups keep their own copies, so a deleted case can still be restored
        storage.delete(name)


def set_status(db, case: Case, status: str) -> None:
    """Move a case on (sent, invoiced, paid ...), with the dates that go with it."""
    if status not in dict(STATUSES) or status == case.status:
        return
    old, case.status = case.status, status
    if status == "site_visit" and not case.inspection_date:
        case.inspection_date = date.today()
    if status in ("draft", "sent") and not case.report_date:
        case.report_date = date.today()
    audit(db, "case_updated", case.id, status=[old, status])
    db.commit()


# What comes next on a case, in the order the work is done. Each: (key, what to do, button text, action).
# The action is "open:<part>" for a part of the case page, "property" for the form, "status:<status>".
def next_step(case: Case, data: dict, errors: int, photo_count: int, reports_made: int,
              to_finish: bool = False) -> tuple[str, str, str, str]:
    if case.status == "cancelled":
        return "done", "This case is cancelled.", "", ""
    if case.status == "paid":
        return "done", "Done: the report is sent and the fee is paid.", "", ""
    if not case.branch_id or not case.clients:
        return "case", "Fill in the bank, branch and client.", "", "open:case"
    if not data.get("owner_name") and not data.get("property_type"):
        return "property", "Fill in the property details.", "Open the form", "property"
    if photo_count == 0:
        return "photos", "Add the site photos.", "Add photos…", "add:photos"
    if errors:
        return "checks", f"Put right {errors} thing{'s' if errors > 1 else ''} the checks found.", "See the checks", \
            "open:checks"
    if reports_made == 0:
        return "report", "Make the report.", "Make report", "make:report"
    if case.status in ("allotted", "site_visit", "draft") and to_finish:
        return "report", "Look over the Word file and change what you like, then make the final PDF.", \
            "Open the report part", "open:report"
    if case.status in ("allotted", "site_visit", "draft"):
        return "send", "Send the report to the bank, then mark it sent.", "Mark as sent", "status:sent"
    if case.status == "sent":
        return "bill", "Raise the invoice, then mark it invoiced.", "Mark as invoiced", "status:invoiced"
    return "paid", "Waiting for the fee.", "Mark as paid", "status:paid"


def case_next(db, case: Case) -> tuple[str, str, str, str]:
    """next_step for a case, worked out without opening its photos (for lists of cases)."""
    data = (case.property.data if case.property else {}) or {}
    errors = 0
    if data:
        result = fields.compute(data, get_settings(db), case.report_date)
        kinds = {d.kind for d in case.documents}
        errors = sum(1 for lvl, _ in fields.checks(data, result, kinds, view_for(db, data.get("report_format")))
                     if lvl == "error")
    photos_n = sum(1 for d in case.documents if d.kind == "Photo" and is_photo(d))
    made = sum(1 for d in case.documents if d.kind == "Valuation report")
    draft = db.get(ReportDraft, case.id)
    return next_step(case, data, errors, photos_n, made, draft is not None and draft.final_at is None)


def firm_codes(settings: dict) -> list[str]:
    return [c.strip() for c in settings.get("firm_codes", "").split(",") if c.strip()]


def file_name(case: Case, data: dict) -> str:
    branch = case.branch
    return fields.file_name(data, branch.bank.short if branch else "", branch.name if branch else "", case.report_date)


# ---------------------------------------------------------------- property details

def collect(values: dict, lists: dict[str, list[str]], tech: dict[str, str],
            view: fields.FormatView | None = None) -> dict:
    """The saved property record from what the form holds: single values, table columns
    (shed_desc, shedx_area, ip_sales__price ...) and technical-details cells (tech__row__col).
    view is the report format the form was shown in: it adds the valuer's own fields."""
    data = fields.clean(values, view.known if view else None)
    if view and data.get("report_format") == view.name:
        data["report_base"] = view.base
    col = lambda name: [str(x) for x in lists.get(name, [])]
    items = fields.clean_items(col("shed_desc"), col("shed_area"), col("shed_rate"), col("shed_lump"))
    if items:
        data["shed_items"] = items
    excluded = fields.clean_excluded(col("shedx_desc"), col("shedx_area"))
    if excluded:
        data["shed_excluded"] = excluded
    for name, table in fields.TABLES.items():
        rows = fields.clean_table(name, {c.name: col(f"{name}__{c.name}") for c in table.cols})
        if rows:
            data[name] = rows
    t = fields.clean_tech(tech)
    if t:
        data["tech"] = t
    return data


def refresh_search_columns(prop: Property, result: dict) -> None:
    d = prop.data
    prop.property_type = d.get("property_type", "")
    prop.locality = d.get("locality", "") or d.get("village", "")
    prop.building = d.get("address1", "")
    prop.tp_scheme = str(d.get("tp_scheme", ""))
    prop.fp_no = str(d.get("fp_no", ""))
    prop.method = result["method"]
    prop.area_sqm = result.get("area_sqm")
    prop.rate_sqm = result.get("adopted_rate_sqm")
    prop.market_value = result.get("market_value")
    prop.latitude, prop.longitude = result["coords"] if result.get("coords") else (None, None)


def save_property(db, case: Case, data: dict) -> dict:
    """Store the property record (from collect()) and return the computed values."""
    settings = get_settings(db)
    result = fields.compute(data, settings, case.report_date)
    if "latitude" not in data and result.get("coords"):
        data["latitude"], data["longitude"] = result["coords"]
    prop = case.property or Property(case_id=case.id)
    changed = sorted(k for k in set(prop.data or {}) | set(data) if (prop.data or {}).get(k) != data.get(k))
    prop.data = data
    refresh_search_columns(prop, result)
    case.property = prop
    audit(db, "property_saved", case.id, changed=changed[:40])
    db.commit()
    return result


def _km(lat1, lon1, lat2, lon2) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def comparables(db, prop: Property | None, limit: int = 8) -> list[tuple[Property, float | None]]:
    """His own past valuations by the same method within NEARBY_KM. Only when one of the two cases has no
    map location does the same area or TP scheme count instead."""
    if not prop or not (prop.locality or prop.tp_scheme or prop.latitude):
        return []
    stmt = (select(Property).join(Case).where(Property.id != prop.id, Property.rate_sqm.is_not(None),
                                              Property.method == prop.method, Case.status != "cancelled"))
    scored = []
    for p in db.scalars(stmt).all():
        dist = None
        if prop.latitude and p.latitude:
            dist = _km(prop.latitude, prop.longitude, p.latitude, p.longitude)
        same_area = (prop.locality and p.locality.lower() == prop.locality.lower()) or \
                    (prop.tp_scheme and p.tp_scheme == prop.tp_scheme)
        if (dist <= NEARBY_KM) if dist is not None else same_area:
            scored.append((p.property_type != prop.property_type, dist if dist is not None else 99, p))
    scored.sort(key=lambda t: (t[0], t[1], -(t[2].case.report_date or t[2].case.allotment_date or date.min).toordinal()))
    return [(p, d) for _, d, p in scored[:limit]]


# ---------------------------------------------------------------- documents

def add_document(db, case: Case, path: Path, kind: str, key: bytes) -> Document:
    data = Path(path).read_bytes()[:MAX_UPLOAD_BYTES + 1]
    name = storage.safe_name(Path(path).name)
    if len(data) > MAX_UPLOAD_BYTES:
        raise Problem("That file is over 100 MB.")
    if not data or not storage.allowed(name, data):
        raise Problem("Add a PDF, a picture (JPG, PNG, WebP, HEIC, TIFF) or a Word or Excel file.")
    stored, sha = storage.save(data, key)
    doc = Document(case_id=case.id, kind=kind if kind in DOCUMENT_KINDS else "Other", filename=name,
                   content_type=storage.content_type(name), size=len(data), sha256=sha, stored_name=stored)
    db.add(doc)
    audit(db, "document_added", case.id, filename=name, kind=doc.kind)
    db.commit()
    return doc


def set_document_kind(db, doc: Document, kind: str) -> None:
    if kind not in DOCUMENT_KINDS or kind == doc.kind:
        return
    audit(db, "document_kind_changed", doc.case_id, filename=doc.filename, kind=kind)
    doc.kind = kind
    db.commit()


def delete_document(db, doc: Document) -> None:
    case_id, stored = doc.case_id, doc.stored_name
    audit(db, "document_deleted", case_id, filename=doc.filename)
    db.delete(doc)
    db.commit()
    storage.delete(stored)


# ---------------------------------------------------------------- photos for the report

PHOTO_EXT = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".heic"}
PHOTO_FAR_KM = 1.0            # a photo geotagged farther than this from the property is flagged
COVER_PHOTOS = 2


def _documents(db, case: Case) -> list[Document]:
    """The case's documents as they are now (case.documents can lag behind ones just added)."""
    return list(db.scalars(select(Document).where(Document.case_id == case.id).order_by(Document.id)))


def is_photo(doc: Document) -> bool:
    return doc.kind in PHOTO_KINDS and Path(doc.filename).suffix.lower() in PHOTO_EXT


def _photo_row(doc: Document, key: bytes, position: int) -> ReportPhoto:
    data = storage.load(doc.stored_name, key)
    tag = photos.geotag(data)
    thumb = photos.thumbnail(data, shape=doc.kind == "Photo")
    return ReportPhoto(document_id=doc.id, position=position, place="photos", readable=thumb is not None,
                       taken_at=tag.taken_at, latitude=tag.latitude, longitude=tag.longitude, thumb=thumb)


def case_photos(db, case: Case, key: bytes) -> list[Document]:
    """The case's photos, then its location maps, in the valuer's order, each with its .photo settings. A
    photo added some other way (the documents list) gets its settings here, at the end of the order."""
    docs = [d for d in _documents(db, case) if is_photo(d)]
    top = max((d.photo.position for d in docs if d.photo is not None), default=0)
    made = False
    for d in sorted(docs, key=lambda d: d.id):
        if d.photo is None:
            top += 1
            d.photo = _photo_row(d, key, top)
            made = True
    if made:
        db.commit()
    return sorted(docs, key=lambda d: (d.kind != "Photo", d.photo.position, d.id))


def add_photos(db, case: Case, paths: list, key: bytes, kind: str = "Photo") -> tuple[list[Document], list[str]]:
    """Add photos (or location maps) at the end of the order. Returns those added and a line for each that
    couldn't be."""
    kind = kind if kind in PHOTO_KINDS else "Photo"
    top = max((d.photo.position for d in _documents(db, case) if d.photo is not None), default=0)
    added, problems = [], []
    for p in paths:
        name = Path(p).name
        if Path(p).suffix.lower() not in PHOTO_EXT:
            problems.append(f"{name}: add a JPG, PNG or TIFF picture.")
            continue
        try:
            doc = add_document(db, case, Path(p), kind, key)
        except Problem as e:
            problems.append(f"{name}: {e}")
            continue
        top += 1
        doc.photo = _photo_row(doc, key, top)
        db.commit()
        added.append(doc)
        if not doc.photo.readable:
            problems.append(f"{name} is kept, but it can't be printed in the report: "
                            "save it as JPG (HEIC photos can't be read) and add that instead.")
    return added, problems


def set_photo(db, doc: Document, key: bytes, caption: str | None = None, place: str | None = None,
              turn: int = 0) -> None:
    """Change a photo's caption, its place (in the report, also on the cover, left out), or turn it by a
    quarter (90) or back (-90)."""
    row = doc.photo
    if row is None:
        return
    if caption is not None:
        row.caption = " ".join(caption.split())[:200]
    if place is not None and place in PHOTO_PLACES:
        row.place = place if doc.kind == "Photo" or place != "cover" else "photos"
    if turn:
        row.rotation = (row.rotation + turn) % 360
        row.thumb = photos.thumbnail(storage.load(doc.stored_name, key), row.rotation, doc.kind == "Photo")
    db.commit()


def order_photos(db, case: Case, doc_ids: list[int]) -> None:
    """Put the photos in this order (ids of the case's photos; any not named keep their place after)."""
    rows = {d.id: d.photo for d in _documents(db, case) if d.photo is not None}
    n = 0
    for i in doc_ids:
        if i in rows:
            n += 1
            rows.pop(i).position = n
    for row in sorted(rows.values(), key=lambda r: r.position):
        n += 1
        row.position = n
    db.commit()


def photo_checks(docs: list[Document], case: Case, result: dict) -> list[tuple[str, str]]:
    """Warnings about the photos: none for the report, ones that can't be printed, ones geotagged far
    from the property or taken on another day than the site visit."""
    out: list[tuple[str, str]] = []
    shown = [d for d in docs if d.kind == "Photo" and d.photo.place]
    if not shown:
        out.append(("warn", "No site photos for the report: add them under Photos."))
    for d in docs:
        if d.photo.place and not d.photo.readable:
            out.append(("warn", f"{d.filename} can't be printed in the report: save it as JPG and add that."))
    if sum(1 for d in shown if d.photo.place == "cover") > COVER_PHOTOS:
        out.append(("warn", f"More than {COVER_PHOTOS} photos are marked for the cover: it shows the first "
                            f"{COVER_PHOTOS}."))
    coords = result.get("coords")
    if coords:
        far = [(d.filename, _km(coords[0], coords[1], d.photo.latitude, d.photo.longitude))
               for d in shown if d.photo.latitude is not None]
        far = [(n, km) for n, km in far if km > PHOTO_FAR_KM]
        if len(far) == 1:
            out.append(("warn", f"{far[0][0]} was taken {far[0][1]:.1f} km from the property's location."))
        elif far:
            out.append(("warn", f"{len(far)} photos were taken more than {PHOTO_FAR_KM:g} km from the property's "
                                f"location (up to {max(km for _, km in far):.1f} km): check they are of this "
                                "property, and its Google location."))
    visit = case.inspection_date
    if visit:
        other = [d for d in shown if d.photo.taken_at and d.photo.taken_at.date() != visit]
        if other:
            out.append(("warn", f"{len(other)} photo{'s were' if len(other) > 1 else ' was'} taken on another day "
                                f"than the site visit ({visit:%d-%m-%Y})."))
    return out


def report_pictures(docs: list[Document], key: bytes) -> dict:
    """The pictures for the report's {photos}, {cover_photos}, {location_maps} and {jantri_screenshots}."""
    from .reports import Picture
    out: dict[str, list] = {"photos": [], "cover_photos": [], "location_maps": [], "jantri_screenshots": []}
    for d in docs:
        if not d.photo.place or not d.photo.readable:
            continue
        ready = photos.for_report(storage.load(d.stored_name, key), d.photo.rotation, d.kind == "Photo")
        if ready is None:
            continue
        pic = Picture(ready[0], ready[1], ready[2], d.photo.caption)
        if d.kind != "Photo":
            out["location_maps" if d.kind == "Location map" else "jantri_screenshots"].append(pic)
            continue
        out["photos"].append(pic)
        if d.photo.place == "cover":
            out["cover_photos"].append(pic)
    # the cover: those marked for it, then the first photos, as his covers show the first two
    cover = out["cover_photos"][:COVER_PHOTOS]
    cover += [p for p in out["photos"] if all(p is not c for c in cover)][:COVER_PHOTOS - len(cover)]
    out["cover_photos"] = cover
    return out


# ---------------------------------------------------------------- banks and settings

def add_bank(db, name: str, short: str) -> Bank:
    name = " ".join(name.split())[:120]
    if not name:
        raise Problem("Enter the bank's full name.")
    if db.scalar(select(Bank).where(func.lower(Bank.name) == name.lower())):
        raise Problem("That bank is already in the list.")
    bank = Bank(name=name, short=short.strip()[:20])
    db.add(bank)
    db.commit()
    return bank


def add_branch(db, bank: Bank, name: str, city: str = "") -> Branch:
    name = " ".join(name.split())[:120]
    if not name:
        raise Problem("Enter the branch name.")
    branch = Branch(bank_id=bank.id, name=name, city=city.strip()[:80])
    db.add(branch)
    db.commit()
    return branch


SETTING_FIELDS = {"practice_name": 160, "valuer_name": 160, "registration_no": 80, "practice_address": 400,
                  "phone": 30, "email": 120, "valuer_pan": 10, "valuer_mobile": 30, "valuer_capacity": 80,
                  "valuer_place": 80, "first_ref_no": 10, "realisable_pct": 6, "distress_pct": 6,
                  "total_life_years": 6, "jantri_dep_rate": 6, "firm_codes": 60, "reports_folder": 400}


def save_settings(db, values: dict) -> None:
    for k, limit in SETTING_FIELDS.items():
        if k in values:
            set_setting(db, k, str(values[k]).strip()[:limit])
    if "extra_backup_dirs" in values:
        dirs = [p.strip() for p in str(values["extra_backup_dirs"]).splitlines() if p.strip()]
        set_setting(db, "extra_backup_dirs", "\n".join(dirs[:5]))
    audit(db, "settings_saved")
    db.commit()


# ---------------------------------------------------------------- backups

_backup_lock = threading.Lock()
backup_status: dict = {"running": False, "last_error": "", "last_results": []}


def backup_destinations(settings: dict) -> list[Path]:
    extra = [Path(p.strip()) for p in settings.get("extra_backup_dirs", "").splitlines() if p.strip()]
    return [BACKUP_DIR, *extra]


def run_backup(key: bytes) -> list[tuple[str, str]]:
    """Back up to every destination that's available right now. Returns (destination, result)."""
    if not _backup_lock.acquire(blocking=False):
        return [("", "A backup is already running.")]
    backup_status["running"] = True
    results = []
    try:
        with SessionLocal() as db:
            settings = get_settings(db)
        for dest in backup_destinations(settings):
            if dest != BACKUP_DIR and not dest.exists():
                results.append((str(dest), "skipped: not connected"))
                continue
            try:
                folder = backup.make_backup(key, dest)
                info = backup.verify(folder, key)
                results.append((str(dest), "ok, checked" if info["ok"] else f"made but check failed: {info}"))
            except Exception as e:  # noqa: BLE001 - one bad destination mustn't stop the others
                results.append((str(dest), f"failed: {e}"))
        with SessionLocal() as db:
            if any(r.startswith("ok") for d, r in results if d == str(BACKUP_DIR)):
                set_setting(db, "last_backup_at", datetime.now().isoformat(timespec="seconds"))
            audit(db, "backup", results=results)
            db.commit()
        backup_status["last_results"] = results
        return results
    finally:
        backup_status["running"] = False
        _backup_lock.release()


def backup_due() -> bool:
    with SessionLocal() as db:
        last = get_settings(db).get("last_backup_at")
    return not last or datetime.now() - datetime.fromisoformat(last) > timedelta(hours=BACKUP_EVERY_HOURS)


def maybe_backup(key: bytes) -> None:
    if backup_due() and not backup_status["running"]:
        threading.Thread(target=run_backup, args=(key,), daemon=True).start()


def activity(db, limit: int = 300):
    rows = db.scalars(select(AuditLog).order_by(AuditLog.at.desc()).limit(limit)).all()
    refs = dict(db.execute(select(Case.id, Case.ref_no)).all())
    return rows, refs


def practice_name(db) -> str:
    return (db.get(Setting, "practice_name") or Setting(value="")).value


# ---------------------------------------------------------------- report formats

def formats(db) -> list[ReportFormat]:
    """Every report format. A new account has none: the valuer adds the ones his clients ask for."""
    return list(db.scalars(select(ReportFormat).order_by(ReportFormat.position, ReportFormat.id)).all())


# What a new format can start from: base -> what it asks for. The base decides which rules it follows.
STARTERS = {"": "General valuation form", "CBI,UBI": "Bank report, as for CBI and UBI", "SBI": "Bank report, as for SBI",
            "CBDT": "Income tax, CBDT", fields.F170: "Income tax, Form 170 (from April 2026)"}


def add_format(db, name: str, base: str = "") -> ReportFormat:
    name = _check_name(db, name)
    pos = max((f.position for f in formats(db)), default=-1) + 1
    fmt = ReportFormat(name=name, base=base if base in STARTERS else "", position=pos, layout={})
    db.add(fmt)
    audit(db, "format_added", name=name)
    db.commit()
    return fmt


def view_of(db, fmt: ReportFormat) -> fields.FormatView:
    return fields.FormatView(fmt.name, fmt.base, fmt.layout or {}, [f.name for f in formats(db)])


def view_for(db, name: str | None) -> fields.FormatView:
    """The layout for a case's report format; an unknown or empty name gets the first format's, and the
    general form while there is no format at all."""
    all_formats = formats(db)
    fmt = next((f for f in all_formats if f.name == name), None) or (all_formats[0] if all_formats else None)
    if fmt is None:
        return fields.FormatView("", "", {}, [])
    return fields.FormatView(fmt.name, fmt.base, fmt.layout or {}, [f.name for f in all_formats])


def _check_name(db, name: str, exclude: int | None = None) -> str:
    name = " ".join(str(name).split())[:80]
    if not name:
        raise Problem("Give the format a name.")
    clash = db.scalar(select(ReportFormat).where(func.lower(ReportFormat.name) == name.lower()))
    if clash and clash.id != exclude:
        raise Problem(f"There is already a format called {clash.name}.")
    return name


def copy_format(db, source: ReportFormat, name: str) -> ReportFormat:
    name = _check_name(db, name)
    pos = max((f.position for f in formats(db)), default=0) + 1
    fmt = ReportFormat(name=name, base=source.base, position=pos, layout=dict(source.layout or {}))
    db.add(fmt)
    items = formulas.stored(get_settings(db))              # his formulas for the first apply to the copy too
    copies = [{**f, "id": uuid.uuid4().hex, "format": name} for f in items if f.get("format") == source.name]
    if copies:
        _put_formulas(db, items + copies)
    audit(db, "format_copied", source=source.name, name=name)
    db.commit()
    return fmt


def rename_format(db, fmt: ReportFormat, name: str) -> int:
    """Rename, and move every case in the old name over to it. Returns how many cases moved."""
    name = _check_name(db, name, exclude=fmt.id)
    old, moved = fmt.name, 0
    if name == old:
        return 0
    for prop in db.scalars(select(Property)).all():
        if (prop.data or {}).get("report_format") == old:
            prop.data = {**prop.data, "report_format": name, "report_base": fmt.base}
            moved += 1
    fmt.name = name
    for t in db.scalars(select(ReportTemplate).where(ReportTemplate.format_name == old)).all():
        t.format_name = name
    items = formulas.stored(get_settings(db))
    if any(f.get("format") == old for f in items):
        _put_formulas(db, [{**f, "format": name} if f.get("format") == old else f for f in items])
    audit(db, "format_renamed", old=old, name=name, cases=moved)
    db.commit()
    return moved


def cases_using(db, fmt: ReportFormat) -> int:
    return sum(1 for p in db.scalars(select(Property)).all() if (p.data or {}).get("report_format") == fmt.name)


def delete_format(db, fmt: ReportFormat) -> None:
    n = cases_using(db, fmt)
    if n:
        raise Problem(f"{n} case{'s use' if n > 1 else ' uses'} {fmt.name}. Move them to another format first.")
    items = formulas.stored(get_settings(db))
    _put_formulas(db, [f for f in items if f.get("format") != fmt.name])
    audit(db, "format_deleted", name=fmt.name)
    for t in db.scalars(select(ReportTemplate).where(ReportTemplate.format_name == fmt.name)).all():
        db.delete(t)
    db.delete(fmt)
    db.commit()


def save_format(db, fmt: ReportFormat, view: fields.FormatView, notes: str | None = None) -> None:
    fmt.layout = view.to_layout()
    if notes is not None:
        fmt.notes = notes[:2000]
    audit(db, "format_saved", name=fmt.name)
    db.commit()


def reset_format(db, fmt: ReportFormat) -> None:
    """Back to the standard field list. The valuer's own fields are dropped from the form, but answers
    already given in cases stay saved."""
    used = [n for n in (fmt.layout or {}).get("custom", {}) if formula_using(db, n, fmt)]
    if used:
        raise Problem(f"A formula uses {view_of(db, fmt).label(used[0])}. Change or remove the formula first.")
    fmt.layout = {}
    audit(db, "format_reset", name=fmt.name)
    db.commit()


# ---------------------------------------------------------------- the valuer's own formulas (formulas.py)

HEADLINE_STEPS = ["market_value", "realisable_value", "distress_value", "insurance_value", "jantri_value"]


def _put_formulas(db, items: list[dict]) -> None:
    set_setting(db, "formulas", json.dumps(items, ensure_ascii=False))


def formula_names(db, format_name: str = "") -> dict[str, str]:
    """Every answer on the form a formula can use, with its label: in one format, or in any."""
    views = [view_of(db, f) for f in formats(db) if not format_name or f.name == format_name] \
        or [fields.FormatView("", "", {}, [])]
    out = {n: f.label for n, f in fields.ALL_FIELDS.items()}
    for v in views:
        out.update({n: v.label(n) for n in v.known})
    return out


def formula_using(db, name: str, fmt: ReportFormat | None = None) -> dict | None:
    """A formula that uses this value, if there is one. fmt: only those that apply to this format."""
    return next((f for f in formulas.stored(get_settings(db))
                 if (fmt is None or f.get("format", "") in ("", fmt.name)) and name in formulas.names_in(f["text"])), None)


def formula_items(db, new: dict, old_id: str | None = None) -> list[dict]:
    """The stored formulas with this one added, or put in place of old_id. Raises Problem if it can't be used."""
    items = [f for f in formulas.stored(get_settings(db)) if f.get("id") != old_id]
    f = {"id": old_id or uuid.uuid4().hex, "target": new.get("target", ""), "text": str(new.get("text", "")).strip(),
         "method": new.get("method", ""), "format": new.get("format", ""), "from": new.get("from") or "",
         "blanks0": bool(new.get("blanks0")), "kind": new.get("kind") if new.get("kind") in formulas.KINDS else "money"}
    if f["target"] in formulas.STEPS:
        f["kind"] = "money"
    else:
        f["label"] = " ".join(str(new.get("label", "")).split())[:80]
        if not f["label"]:
            raise Problem("Give the value a name.")
        clash = {t: g for t, g in ((g["target"], g) for g in items if formulas.is_own(g))
                 if g["label"].casefold() == f["label"].casefold() and t != f["target"]}
        if clash:
            raise Problem(f"There is already a value called {f['label']}. Edit that one, or choose another name.")
        if not f["target"]:
            taken, base, n = {g["target"] for g in items}, fields.slug(f["label"], formulas.OWN), 2
            f["target"] = base
            while f["target"] in taken:
                f["target"], n = f"{base}_{n}", n + 1
        for g in items:                                    # one name for every dated version
            if g["target"] == f["target"]:
                g["label"] = f["label"]
    same = next((g for g in items if all(g.get(k, "") == f[k] for k in ("target", "method", "format", "from"))), None)
    if same:
        raise Problem(f"{formulas.title(f)} already has a formula for the same cases from that date. Edit that one.")
    items.append(f)
    if problem := formulas.problem_with(items, formula_names(db)):
        raise Problem(problem)
    _check_formula_scope(db, f)
    return items


def _check_formula_scope(db, f: dict) -> None:
    """A field he added is only on the forms of some formats: the formula must not apply where it can't be filled in."""
    fmts = formats(db)
    if f["format"] and f["format"] not in [x.name for x in fmts]:
        raise Problem(f"There is no format called {f['format']}.")
    for name in formulas.names_in(f["text"]):
        have = [x.name for x in fmts if name in ((x.layout or {}).get("custom") or {})]
        if name in fields.ALL_FIELDS or not have:
            continue
        lacking = [x.name for x in fmts if x.name not in have] if not f["format"] else \
            ([f["format"]] if f["format"] not in have else [])
        if lacking and formulas.STEPS.get(f["target"]):
            label = formula_names(db)[name]
            raise Problem(f"{label} is only on the form for {', '.join(have)}. Choose that report format for this "
                          f"formula, or add the field to {', '.join(lacking)} too.")


def formula_effects(db, items: list[dict]) -> list[dict]:
    """The cases whose main figures would change if these were the formulas."""
    now = get_settings(db)
    then = {**now, "formulas": json.dumps(items, ensure_ascii=False)}
    out = []
    for case in db.scalars(select(Case).order_by(Case.ref_no.desc())).all():
        data = (case.property.data if case.property else None) or {}
        if not data:
            continue
        a, b = (fields.compute(data, s, case.report_date) for s in (now, then))
        diff = [(k, a.get(k), b.get(k)) for k in HEADLINE_STEPS if a.get(k) != b.get(k)]
        if diff:
            out.append({"id": case.id, "ref_no": case.ref_no, "status": case.status, "changes": diff})
    return out


def store_formulas(db, items: list[dict]) -> None:
    """Keep the formulas, and bring the values shown in the lists of cases up to date with them."""
    changed = {e["id"] for e in formula_effects(db, items)}
    _put_formulas(db, items)
    db.flush()
    settings = get_settings(db)
    for case in db.scalars(select(Case).where(Case.id.in_(changed))).all():
        refresh_search_columns(case.property, fields.compute(case.property.data, settings, case.report_date))
    audit(db, "formulas_saved", formulas=[f"{formulas.title(f)} = {f['text']}"[:200] for f in items][:40])
    db.commit()


def without_formula(db, formula_id: str) -> list[dict]:
    items = [f for f in formulas.stored(get_settings(db)) if f.get("id") != formula_id]
    if problem := formulas.problem_with(items, formula_names(db)):
        raise Problem(problem)
    return items


# ---------------------------------------------------------------- getting started

def hide_getting_started(db) -> None:
    set_setting(db, "getting_started", "hidden")
    db.commit()


def getting_started(db) -> list[tuple[str, str, bool, str]]:
    """What a new account still needs: (what, why, done, the screen it is on)."""
    s = get_settings(db)
    has = lambda model: db.scalar(select(func.count()).select_from(model)) > 0      # noqa: E731
    return [
        ("Fill in your practice details", "Name, registration number and address, as they print on reports.",
         bool(s.get("valuer_name") and s.get("registration_no")), "settings"),
        ("Add a report format", "What the property form asks for, for each bank or purpose.", has(ReportFormat), "formats"),
        ("Add a Word template", "The report itself. One of your finished reports can become the template.",
         has(ReportTemplate), "formats"),
        ("Add your banks and branches", "The ones that send you work.", has(Bank), "banks"),
        ("Add a letterhead and stamp", "First enter your firm code, then choose its pictures.", bool(letterheads(db)), "settings"),
        ("Choose a second place for backups", "A pen drive or another disk, in case the laptop is lost.",
         bool(s.get("extra_backup_dirs")), "settings"),
        ("Create your first case", "The details come from the allotment letter.", has(Case), "new_case"),
    ]


# ---------------------------------------------------------------- report templates and letterheads

MAX_TEMPLATE_BYTES = 25 * 1024 * 1024
TEMPLATE_METHODS = ["", fields.LB, fields.COMP]        # "" = used for any method


def templates(db, format_name: str | None = None) -> list[ReportTemplate]:
    stmt = select(ReportTemplate).order_by(ReportTemplate.format_name, ReportTemplate.title, ReportTemplate.id)
    if format_name is not None:
        stmt = stmt.where(ReportTemplate.format_name == format_name)
    return list(db.scalars(stmt).all())


def _docx_bytes(path: Path) -> bytes:
    path = Path(path)
    if path.suffix.lower() != ".docx":
        raise Problem("Choose a Word file (.docx). An old .doc file: open it in Word and save it as .docx first.")
    data = path.read_bytes()[:MAX_TEMPLATE_BYTES + 1]
    if len(data) > MAX_TEMPLATE_BYTES:
        raise Problem("That Word file is over 25 MB.")
    if not data.startswith(b"PK\x03\x04"):
        raise Problem("That file isn't a Word (.docx) document.")
    return data


def _template_title(db, format_name: str, title: str) -> str:
    title = " ".join(str(title).split())[:120] or "Report"
    taken = {t.title.lower() for t in templates(db, format_name)}
    base, n = title, 1
    while title.lower() in taken:
        n += 1
        title = f"{base} ({n})"
    return title


def add_template(db, format_name: str, title: str, content: bytes, method: str = "", filename: str = "") -> ReportTemplate:
    t = ReportTemplate(format_name=format_name, method=method if method in TEMPLATE_METHODS else "",
                       title=_template_title(db, format_name, title), filename=filename[:200], content=content)
    db.add(t)
    audit(db, "template_added", format=format_name, title=t.title)
    db.commit()
    return t


def firm_code_of(file_name: str) -> str:
    """The firm code in one of his report file names: 2025-01-15_N_Owner_R_Flat_UBI -> N."""
    m = re.match(r"\d{4}-\d{2}-\d{2}_([A-Za-z]{1,6})_", Path(file_name).name)
    return m.group(1).upper() if m else ""


def template_title_of(file_name: str, method: str = "") -> str:
    """A name for a template made from one of his reports, without the client's name in it:
    2025-01-15_N_<owner>_R_Flat_UBI, Drive in road -> Flat, UBI."""
    name = Path(file_name).name
    parts = (name[:-5] if name.lower().endswith(".docx") else name).split("_")   # not .stem: "Mr." has a dot
    title = ""
    if len(parts) >= 6 and re.fullmatch(r"\d{4}-\d{2}-\d{2}", parts[0]):
        title = f"{parts[-2]}, {parts[-1].split(',')[0].strip()}".strip(", ")
    method_text = {fields.LB: "L&B", fields.COMP: "Composite"}.get(method, "")
    if not title:
        return f"{method_text} report" if method_text else "Report"
    return f"{title} ({method_text})" if method_text else title


def import_report(db, format_name: str, path: Path, method: str = "", remove_photos: bool = True) -> dict:
    """One of his finished reports as a template for a format. Its letterhead is kept for its firm code
    when that code has none yet. Returns what was done, for the screen to say."""
    from . import reports
    data = _docx_bytes(path)
    try:
        content, count = reports.template_from_report(data, remove_pictures=remove_photos)
    except ValueError as e:
        raise Problem(str(e)) from e
    name = Path(path).stem
    title = template_title_of(name, method)
    t = add_template(db, format_name, title, content, method, Path(path).name)
    code, saved = firm_code_of(name), ""
    picture = reports.header_picture(data)
    if code and picture and reports.image_kind(picture) and db.get(Letterhead, code) is None:
        db.add(Letterhead(code=code, filename=f"from {Path(path).name}"[:200], content=picture))
        audit(db, "letterhead_saved", code=code, source="report")
        db.commit()
        saved = code
    return {"template": t, "fields": count, "letterhead": saved}


def starting_template(db, fmt: ReportFormat, method: str = "") -> ReportTemplate:
    from . import reports
    content = reports.starting_template(view_of(db, fmt), get_settings(db))
    return add_template(db, fmt.name, "Starting template", content, method)


def add_template_file(db, format_name: str, path: Path, method: str = "") -> ReportTemplate:
    """A Word file that already is a template (merge fields or {tags})."""
    from . import reports
    data = _docx_bytes(path)
    merge, tags = reports.names_used(data)
    if not merge and not tags:
        raise Problem("That Word file has no merge fields or {tags}, so there would be nothing to fill. "
                      "To use one of your finished reports, choose \"Import one of your reports\" instead.")
    return add_template(db, format_name, Path(path).stem, data, method, Path(path).name)


def update_template(db, t: ReportTemplate, content: bytes | None = None, title: str | None = None,
                    method: str | None = None) -> None:
    if content is not None:
        if not content.startswith(b"PK\x03\x04"):
            raise Problem("That isn't a Word (.docx) file.")
        t.content = content
    if title is not None and title.strip() and title.strip() != t.title:
        t.title = _template_title(db, t.format_name, title)
    if method is not None:
        t.method = method if method in TEMPLATE_METHODS else ""
    audit(db, "template_saved", format=t.format_name, title=t.title)
    db.commit()


def delete_template(db, t: ReportTemplate) -> None:
    audit(db, "template_deleted", format=t.format_name, title=t.title)
    db.delete(t)
    db.commit()


def templates_for_case(db, data: dict) -> list[ReportTemplate]:
    """The case's format's templates, those made for its method first."""
    view = view_for(db, data.get("report_format"))
    method = fields.method_of(data)
    ts = [t for t in templates(db, view.name) if t.method in ("", method)]
    return sorted(ts, key=lambda t: (t.method != method, t.title.lower()))


def known_names(settings: dict | None = None) -> set[str]:
    """Every name a template can use (lower case), whatever the case."""
    from . import reports
    from types import SimpleNamespace
    blank = SimpleNamespace(ref_no=0, purpose="", allotted_by="", allotment_date=None, inspection_date=None,
                            report_date=None, branch=None, clients=[])
    v = reports.values_for(blank, {}, fields.compute({}, {}), settings or {})
    return {k.lower() for k in v.app} | {k.lower() for k in v.workbook} | {k.lower() for k in v.tables}


def template_unknowns(t: ReportTemplate, view: fields.FormatView | None = None) -> list[str]:
    """Names in the template that nothing fills, usually typing slips."""
    from . import reports
    with SessionLocal() as db:
        settings = get_settings(db)
    known = known_names(settings) | ({n.lower() for n in view.known} if view else set())
    merge, tags = reports.names_used(t.content)
    out = {n for n in merge if n.lower() not in known}
    out |= {n for n in tags if n.split(".")[0].lower() not in known}
    return sorted(out, key=str.lower)


def letterheads(db) -> dict[str, Letterhead]:
    return {lh.code: lh for lh in db.scalars(select(Letterhead)).all()}


def stamps(db) -> dict[str, Stamp]:
    return {st.code: st for st in db.scalars(select(Stamp)).all()}


def set_letterhead(db, code: str, path: Path, stamp: bool = False) -> None:
    """Keep a firm code's letterhead (or, stamp=True, its stamp): a PNG or JPEG picture."""
    from . import reports
    model, what = (Stamp, "stamp") if stamp else (Letterhead, "letterhead")
    code = code.strip().upper()[:10]
    data = Path(path).read_bytes()[:10 * 1024 * 1024 + 1]
    if len(data) > 10 * 1024 * 1024:
        raise Problem("That picture is over 10 MB.")
    if not reports.image_kind(data) or not reports.image_size(data):
        raise Problem(f"The {what} has to be a PNG or JPEG picture.")
    row = db.get(model, code) or model(code=code)
    row.content, row.filename = data, Path(path).name[:200]
    db.add(row)
    audit(db, f"{what}_saved", code=code, source=Path(path).name)
    db.commit()


def remove_letterhead(db, code: str, stamp: bool = False) -> None:
    row = db.get(Stamp if stamp else Letterhead, code)
    if row:
        audit(db, f"{'stamp' if stamp else 'letterhead'}_removed", code=code)
        db.delete(row)
        db.commit()


def reports_folder(settings: dict) -> Path:
    if settings.get("reports_folder", "").strip():
        return Path(settings["reports_folder"].strip())
    return Path.home() / "Documents" / "Valuation Reports"


def _free_name(folder: Path, stem: str, suffix: str) -> Path:
    path, n = folder / f"{stem}{suffix}", 1
    while path.exists():
        n += 1
        path = folder / f"{stem} ({n}){suffix}"
    return path


def make_report(db, case: Case, template: ReportTemplate, key: bytes, letterhead: str = "firm",
                word: bool = True, folder: Path | None = None) -> dict:
    """Fill the template from the case and save it as a Word file in the reports folder, for him to change as
    he likes; make_final then makes the PDF from it. A copy is kept with the case's documents. word: let Word
    bring the contents and page numbers up to date. letterhead: "firm" (the case's firm code's picture), "none" (for
    pre-printed paper) or "template" (as the template has it)."""
    from . import reports
    data = (case.property.data if case.property else {}) or {}
    settings = get_settings(db)
    if case.status in ("allotted", "site_visit") and not case.report_date:
        case.report_date = date.today()           # the date it gets below, so the report itself shows it
    view = view_for(db, data.get("report_format"))
    result = fields.compute(data, settings, case.report_date)
    name = file_name(case, data)
    values = reports.values_for(case, data, result, settings, view, name)
    values.images = report_pictures(case_photos(db, case, key), key)
    picture: bytes | None | bool = False
    note = ""
    if letterhead == "none":
        picture = None
    elif letterhead == "firm":
        code = data.get("firm", "")
        lh = db.get(Letterhead, code) if code else None
        if lh is not None:
            picture = lh.content
        else:
            note = (f"No letterhead is set for firm {code}, so the template's own was used." if code
                    else "The case has no firm code, so the template's letterhead was used.")
    code = data.get("firm", "")
    stamp = db.get(Stamp, code) if code else None
    if stamp is not None:
        size = reports.image_size(stamp.content) or (1, 1)
        values.images["stamp"] = [reports.Picture(stamp.content, size[0], size[1])]
    filled = reports.fill(template.content, values, picture, stamp.content if stamp is not None else None)
    folder = Path(folder) if folder else reports_folder(settings)
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise Problem(f"The reports folder can't be used ({folder}): {e.strerror or e}.") from e
    stem = re.sub(r"[<>:\"/\\|?*\n\r\t]", "-", name or f"Case {case.ref_no}").strip(" .")[:150]
    docx_path = _free_name(folder, stem, ".docx")
    docx_path.write_bytes(filled.content)
    word_problem = ""
    if word and reports.word_available():
        try:
            reports.finish_in_word(docx_path, None)
        except Exception:  # noqa: BLE001 - Word refusing must not lose the Word file just made
            word_problem = "Word couldn't bring the contents page up to date. Making the final PDF tries again."
    kept = _keep(db, case, [docx_path], key)
    audit(db, "report_made", case.id, template=template.title, file=docx_path.name,
          unknown=filled.unknown[:20])
    if case.status in ("allotted", "site_visit"):
        set_status(db, case, "draft")             # a report made is a report drafted
    draft = db.get(ReportDraft, case.id) or ReportDraft(case_id=case.id)
    draft.path, draft.made_at, draft.base_sha = str(docx_path), datetime.now(), _sha(docx_path)
    draft.edited, draft.details, draft.pdf_path, draft.final_at = False, case_details(db, case), "", None
    db.add(draft)
    db.commit()
    return {"docx": docx_path, "word_problem": word_problem, "unknown": filled.unknown, "note": note, "kept": kept}


def _keep(db, case: Case, paths: list[Path], key: bytes) -> list[str]:
    """Copies in the case's documents; one too big to keep is left out."""
    kept = []
    for path in paths:
        try:
            add_document(db, case, path, "Valuation report", key)
            kept.append(path.name)
        except Problem:
            pass
    return kept


def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def case_details(db, case: Case) -> str:
    """A mark of everything on the case that its report is filled from, to tell when it changes."""
    pics = db.execute(select(ReportPhoto.document_id, ReportPhoto.position, ReportPhoto.caption, ReportPhoto.place,
                             ReportPhoto.rotation).join(Document, Document.id == ReportPhoto.document_id)
                      .where(Document.case_id == case.id).order_by(ReportPhoto.document_id)).all()
    what = [(case.property.data if case.property else {}) or {}, case.report_date, case.inspection_date,
            case.allotment_date, case.purpose, case.allotted_by, case.branch_id, case.client_names,
            [list(p) for p in pics]]
    return hashlib.sha256(json.dumps(what, sort_keys=True, default=str).encode()).hexdigest()


@dataclass
class DraftState:
    """Where a case's Word file stands."""
    path: Path
    made_at: datetime
    missing: bool = False          # moved, renamed or deleted
    edited: bool = False           # he has changed it since the program made it
    outdated: bool = False         # the case has changed since it was made
    pdf: Path | None = None        # the final PDF, when it is there
    final_at: datetime | None = None
    changed_since_final: bool = False

    @property
    def to_finish(self) -> bool:
        return self.final_at is None or self.changed_since_final


def draft_state(db, case: Case) -> DraftState | None:
    d = db.get(ReportDraft, case.id)
    if d is None:
        return None
    st = DraftState(Path(d.path), d.made_at, edited=d.edited, final_at=d.final_at,
                    outdated=d.details != case_details(db, case))
    if d.pdf_path and Path(d.pdf_path).exists():
        st.pdf = Path(d.pdf_path)
    try:
        changed = _sha(st.path) != d.base_sha
    except FileNotFoundError:
        st.missing = True
    except OSError:
        pass                       # Word is saving it this moment
    else:
        st.edited = st.edited or changed
        st.changed_since_final = bool(d.final_at) and changed
    return st


def use_word_file(db, case: Case, path: Path) -> None:
    """Finish the report from another Word file: one he saved under his own name, or moved."""
    path = Path(path)
    if path.suffix.lower() != ".docx" or not zipfile.is_zipfile(path):
        raise Problem("Choose a Word file (.docx). In Word, use Save As and pick Word Document.")
    d = db.get(ReportDraft, case.id)
    if d is None:
        d = ReportDraft(case_id=case.id, details=case_details(db, case))
    d.path, d.base_sha, d.edited, d.pdf_path, d.final_at = str(path), _sha(path), True, "", None
    db.add(d)
    audit(db, "report_file_chosen", case.id, file=path.name)
    db.commit()


def make_final(db, case: Case, key: bytes) -> dict:
    """The final PDF, from the case's Word file as he last saved it. It sits beside the Word file under the same
    name; one made earlier from the same file is replaced. Both are kept with the case's documents."""
    from . import reports
    d = db.get(ReportDraft, case.id)
    if d is None:
        raise Problem("Make the report first.")
    path = Path(d.path)
    if not path.exists():
        raise Problem(f"{path.name} isn't in {path.parent} any more. If you moved or renamed it, choose it with "
                      "Use another Word file.")
    try:
        with open(path, "r+b"):
            pass
    except OSError as e:
        raise Problem("The report is still open in Word. Save it and close it there, then make the final PDF.") from e
    changed = _sha(path) != d.base_sha
    pdf_path = path.with_suffix(".pdf")
    fresh = _free_name(path.parent, path.stem + " (being made)", ".pdf")
    try:
        try:
            reports.finish_in_word(path, fresh, his=True)
        except reports.WordMissing as e:
            raise Problem("The PDF is made by Microsoft Word, which isn't on this computer.") from e
        except Exception as e:  # noqa: BLE001 - said plainly; his Word file is untouched
            raise Problem("Word didn't make the PDF. Your Word file is safe: try once more, or save it as PDF "
                          "from Word.") from e
        try:
            os.replace(fresh, pdf_path)
        except OSError as e:
            raise Problem(f"{pdf_path.name} is open in another program. Close it, then make the final PDF "
                          "again.") from e
    finally:
        fresh.unlink(missing_ok=True)
    d.edited = d.edited or changed
    d.base_sha, d.pdf_path, d.final_at = _sha(path), str(pdf_path), datetime.now()
    wanted = [path, pdf_path] if d.edited else [pdf_path]
    kept = _keep(db, case, wanted, key)
    audit(db, "final_report_made", case.id, file=pdf_path.name, changed_by_hand=d.edited)
    db.commit()
    return {"docx": path, "pdf": pdf_path, "kept_all": len(kept) == len(wanted)}


def open_file(path: Path) -> None:
    os.startfile(str(path))  # noqa: S606 - opens his own file in its program, as a double-click would
