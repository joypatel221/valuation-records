"""Valuation records app: routes and pages. Runs only on this laptop (127.0.0.1)."""

from __future__ import annotations

import hmac
import math
import re
import secrets
import threading
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup
from sqlalchemy import func, or_, select
from starlette.middleware.sessions import SessionMiddleware

from . import backup, fields, storage, vault
from .services import home_city as services_home_city
from .config import BACKUP_DIR, BACKUP_EVERY_HOURS, COOKIE_KEY, MAX_UPLOAD_BYTES
from .db import (DOCUMENT_KINDS, PURPOSES, STATUSES, AuditLog, Bank, Branch, Case, Client, Document, Property,
                 SessionLocal, Setting, audit, get_settings, init_db, next_ref_no, set_setting)

APP_DIR = Path(__file__).resolve().parent
ALLOWED_HOSTS = {"127.0.0.1", "localhost", "testserver"}


@asynccontextmanager
async def lifespan(_app):
    init_db()
    yield


# ---------------------------------------------------------------- CSRF and host checks

async def csrf_protect(request: Request):
    """Any website open in the same browser could try to post to localhost. Every form therefore
    carries a per-session token, and posts from other origins are refused."""
    if request.method != "POST":
        return
    origin = request.headers.get("origin")
    if origin and origin != "null" and urlsplit(origin).netloc != request.headers.get("host"):
        raise HTTPException(403, "Request from another website blocked.")
    form = await request.form()
    expected, sent = request.session.get("csrf"), form.get("csrf_token")
    if not (expected and isinstance(sent, str) and hmac.compare_digest(expected, sent)):
        raise HTTPException(403, "This page was out of date. Go back, refresh and try again.")


app = FastAPI(title="Valuation records", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None,
              dependencies=[Depends(csrf_protect)])

CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; "
       "frame-src 'self'; object-src 'self'; form-action 'self'; frame-ancestors 'self'; base-uri 'none'")


@app.middleware("http")
async def guard(request: Request, call_next):
    # A web page can make the browser talk to 127.0.0.1 under its own domain name (DNS rebinding);
    # answering only to our own host names stops that.
    host = (request.headers.get("host") or "").rsplit(":", 1)[0].strip("[]")
    if host not in ALLOWED_HOSTS:
        return PlainTextResponse("Unknown host.", status_code=400)
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > MAX_UPLOAD_BYTES + 1024 * 1024:
        return PlainTextResponse("That file is too large (25 MB maximum).", status_code=413)
    response = await call_next(request)
    h = response.headers
    h.setdefault("Content-Security-Policy", CSP)
    h["X-Content-Type-Options"] = "nosniff"
    h["Referrer-Policy"] = "no-referrer"
    if not request.url.path.startswith("/static/"):
        h["Cache-Control"] = "no-store"
    return response


app.add_middleware(SessionMiddleware, secret_key=COOKIE_KEY, same_site="strict", session_cookie="valuation",
                   max_age=None)  # cookie ends when the browser closes; the key also locks when idle
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
pages = Jinja2Templates(directory=APP_DIR / "templates")


def _csrf_input(request: Request) -> Markup:
    if "csrf" not in request.session:
        request.session["csrf"] = secrets.token_urlsafe(32)
    return Markup('<input type="hidden" name="csrf_token" value="{}">').format(request.session["csrf"])


def _date(value) -> str:
    if not value:
        return ""
    if isinstance(value, str):
        try:
            value = date.fromisoformat(value[:10])
        except ValueError:
            return value
    return value.strftime("%d-%m-%Y")


pages.env.globals.update(csrf_input=_csrf_input, statuses=STATUSES,
                         asset_version=str(int(max(p.stat().st_mtime for p in (APP_DIR / "static").iterdir()))))
pages.env.globals.update(show_if_attr=fields.show_if_attr, section_show_if=fields.SECTION_SHOW_IF,
                         tables=fields.TABLES, tech_rows=fields.TECH_ROWS, tech_cols=fields.TECH_COLS)
pages.env.filters.update(num=lambda v: fields._num(float(v)), inr=fields.inr, words=fields.in_words, ddmmyyyy=_date)


# ---------------------------------------------------------------- session, unlock, auto-backup

class Locked(Exception):
    pass


@app.exception_handler(Locked)
async def _to_login(_request, _exc):
    return RedirectResponse("/login" if vault.exists() else "/setup", status_code=303)


def get_db():
    with SessionLocal() as db:
        yield db


def data_key(request: Request) -> bytes:
    key = vault.sessions.key_for(request.session.get("t"))
    if key is None:
        request.session.pop("t", None)
        raise Locked()
    maybe_backup(key)
    return key


def unlock_session(request: Request, key: bytes) -> None:
    csrf = request.session.get("csrf")
    request.session.clear()                     # new session on every unlock
    if csrf:
        request.session["csrf"] = csrf
    request.session["t"] = vault.sessions.start(key)


def flash(request: Request, message: str, kind: str = "ok") -> None:
    request.session.setdefault("flash", []).append([kind, message])


def page(request: Request, name: str, **ctx):
    ctx.setdefault("unlocked", vault.sessions.key_for(request.session.get("t")) is not None)
    ctx["flashes"] = request.session.pop("flash", [])
    if ctx["unlocked"] and "practice_name" not in ctx:
        with SessionLocal() as db:
            ctx["practice_name"] = (db.get(Setting, "practice_name") or Setting(value="")).value
    return pages.TemplateResponse(request, name, ctx)


def back(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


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


def maybe_backup(key: bytes) -> None:
    with SessionLocal() as db:
        last = get_settings(db).get("last_backup_at")
    due = not last or datetime.now() - datetime.fromisoformat(last) > timedelta(hours=BACKUP_EVERY_HOURS)
    if due and not backup_status["running"]:
        threading.Thread(target=run_backup, args=(key,), daemon=True).start()


# ---------------------------------------------------------------- first run, unlock, recovery

@app.get("/setup", response_class=HTMLResponse)
def setup_page(request: Request):
    if vault.exists():
        return back("/login")
    return page(request, "setup.html")


@app.post("/setup")
def setup(request: Request, practice_name: str = Form("", max_length=160), valuer_name: str = Form("", max_length=160),
          password: str = Form(..., max_length=vault.MAX_PASSWORD),
          password2: str = Form(..., max_length=vault.MAX_PASSWORD), first_ref_no: int = Form(1),
          db=Depends(get_db)):
    if vault.exists():
        return back("/login")
    if problem := vault.password_problem(password):
        flash(request, problem, "error")
        return back("/setup")
    if password != password2:
        flash(request, "The two passwords don't match.", "error")
        return back("/setup")
    key, recovery = vault.create(password)
    set_setting(db, "practice_name", practice_name.strip())
    set_setting(db, "valuer_name", valuer_name.strip())
    set_setting(db, "first_ref_no", str(max(1, first_ref_no)))
    audit(db, "setup")
    db.commit()
    unlock_session(request, key)
    return page(request, "recovery_key.html", recovery=recovery)


_failures: list[float] = []


def _too_many_failures() -> bool:
    cutoff = datetime.now().timestamp() - 15 * 60
    _failures[:] = [t for t in _failures if t > cutoff]
    return len(_failures) >= 8


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    if not vault.exists():
        return back("/setup")
    return page(request, "login.html")


@app.post("/login")
def login(request: Request, password: str = Form(..., max_length=vault.MAX_PASSWORD), db=Depends(get_db)):
    if _too_many_failures():
        flash(request, "Too many wrong passwords. Wait 15 minutes, or use your recovery key.", "error")
        return back("/login")
    key = vault.unlock(password)
    if key is None:
        _failures.append(datetime.now().timestamp())
        audit(db, "unlock_failed")
        db.commit()
        flash(request, "Wrong password.", "error")
        return back("/login")
    _failures.clear()
    audit(db, "unlock")
    db.commit()
    unlock_session(request, key)
    return back("/")


@app.post("/logout")
def logout(request: Request):
    vault.sessions.end(request.session.get("t"))
    request.session.clear()
    return back("/login")


@app.get("/recover", response_class=HTMLResponse)
def recover_page(request: Request):
    return page(request, "recover.html")


@app.post("/recover")
def recover(request: Request, recovery_key: str = Form(..., max_length=64),
            new_password: str = Form(..., max_length=vault.MAX_PASSWORD), db=Depends(get_db)):
    if _too_many_failures():
        flash(request, "Too many attempts. Wait 15 minutes.", "error")
        return back("/recover")
    key = vault.unlock_with_recovery(recovery_key)
    if key is None:
        _failures.append(datetime.now().timestamp())
        flash(request, "That recovery key didn't work.", "error")
        return back("/recover")
    if problem := vault.password_problem(new_password):
        flash(request, problem, "error")
        return back("/recover")
    vault.set_password(key, new_password)
    vault.sessions.end_all()
    audit(db, "password_reset_with_recovery_key")
    db.commit()
    unlock_session(request, key)
    flash(request, "New password set. Your recovery key still works; keep it safe.")
    return back("/")


# ---------------------------------------------------------------- dashboard

@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request, key: bytes = Depends(data_key), db=Depends(get_db)):
    counts = dict(db.execute(select(Case.status, func.count()).group_by(Case.status)).all())
    open_cases = db.scalars(select(Case).where(Case.status.in_(["allotted", "site_visit", "draft"]))
                            .order_by(Case.allotment_date.desc(), Case.ref_no.desc()).limit(10)).all()
    unpaid = db.scalars(select(Case).where(Case.status.in_(["sent", "invoiced"]))
                        .order_by(Case.report_date)).all()
    settings = get_settings(db)
    return page(request, "dashboard.html", counts=counts, open_cases=open_cases, unpaid=unpaid,
                unpaid_total=sum(c.fee or 0 for c in unpaid), settings=settings,
                last_backup=settings.get("last_backup_at"), backup_status=backup_status)


# ---------------------------------------------------------------- cases

def _search(db, q: str = "", status: str = "", bank_id: int = 0, limit: int = 300):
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
    return db.scalars(stmt.order_by(Case.ref_no.desc()).limit(limit)).unique().all()


@app.get("/cases", response_class=HTMLResponse)
def cases_page(request: Request, q: str = "", status: str = "", bank_id: int = 0,
               key: bytes = Depends(data_key), db=Depends(get_db)):
    banks = db.scalars(select(Bank).order_by(Bank.name)).all()
    return page(request, "cases.html", cases=_search(db, q, status, bank_id), q=q, status=status,
                bank_id=bank_id, banks=banks)


@app.get("/cases/new", response_class=HTMLResponse)
def new_case_page(request: Request, key: bytes = Depends(data_key), db=Depends(get_db)):
    return page(request, "case_new.html", branches=_branches(db), purposes=PURPOSES, next_ref=next_ref_no(db),
                banks=db.scalars(select(Bank).order_by(Bank.name)).all(),
                today=date.today().isoformat())


def _branches(db):
    return db.scalars(select(Branch).join(Bank).order_by(Bank.name, Branch.name)).all()


def _find_or_add_branch(db, bank_text: str, branch_name: str) -> Branch:
    """Quick add from the new-case form. Matches an existing bank by short or full name (any case),
    otherwise creates it with the typed text as both, to be completed later under Banks."""
    low = bank_text.lower()
    bank = db.scalar(select(Bank).where(or_(func.lower(Bank.short) == low, func.lower(Bank.name) == low)))
    if bank is None:
        bank = Bank(name=bank_text, short=bank_text if len(bank_text) <= 20 else "")
        db.add(bank)
        db.flush()
        audit(db, "bank_added", name=bank_text)
    branch = db.scalar(select(Branch).where(Branch.bank_id == bank.id, func.lower(Branch.name) == branch_name.lower()))
    if branch is None:
        branch = Branch(bank_id=bank.id, name=branch_name, city=services_home_city(db))
        db.add(branch)
        db.flush()
        audit(db, "branch_added", bank=bank.short or bank.name, name=branch_name)
    return branch


def _parse_date(value: str) -> date | None:
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


def _save_clients(case: Case, names: list[str], phones: list[str], roles: list[str]) -> None:
    case.clients.clear()
    for i, name in enumerate(names):
        name = " ".join(name.split())[:160]
        if name:
            case.clients.append(Client(position=i, name=name,
                                       phone=(phones[i] if i < len(phones) else "").strip()[:30],
                                       role=(roles[i] if i < len(roles) else "Owner")[:30]))


@app.post("/cases/new")
async def new_case(request: Request, key: bytes = Depends(data_key), db=Depends(get_db)):
    form = await request.form()
    case = Case(ref_no=next_ref_no(db), status="allotted", purpose=str(form.get("purpose", ""))[:60],
                allotted_by=str(form.get("allotted_by", "")).strip()[:120],
                allotment_date=_parse_date(str(form.get("allotment_date", ""))) or date.today())
    branch_id = str(form.get("branch_id", ""))
    case.branch_id = int(branch_id) if branch_id.isdigit() and db.get(Branch, int(branch_id)) else None
    new_bank = " ".join(str(form.get("new_bank", "")).split())[:120]
    new_branch = " ".join(str(form.get("new_branch", "")).split())[:120]
    if new_bank or new_branch:
        if not (new_bank and new_branch):
            flash(request, "To add a branch here, fill in both the bank and the branch.", "error")
            return back("/cases/new")
        case.branch_id = _find_or_add_branch(db, new_bank, new_branch).id
    _save_clients(case, [str(x) for x in form.getlist("client_name")], [str(x) for x in form.getlist("client_phone")],
                  [str(x) for x in form.getlist("client_role")])
    if not case.clients:
        flash(request, "Enter at least one client name.", "error")
        return back("/cases/new")
    settings = get_settings(db)
    firms = [c.strip() for c in settings.get("firm_codes", "").split(",") if c.strip()]
    case.property = Property(data={k: v for k, v in {
        "district": services_home_city(db), "city": services_home_city(db), "area_unit": "sq. m.", "firm": firms[0] if firms else "",
        "total_life": fields.to_number(settings.get("total_life_years")) or 60}.items() if v})
    db.add(case)
    db.flush()
    audit(db, "case_created", case.id, ref_no=case.ref_no)
    db.commit()
    flash(request, f"Case {case.ref_no} created. Fill in the property details next.")
    return back(f"/cases/{case.id}/property")


def _case(db, case_id: int) -> Case:
    case = db.get(Case, case_id)
    if case is None:
        raise HTTPException(404)
    return case


@app.get("/cases/{case_id}", response_class=HTMLResponse)
def case_page(request: Request, case_id: int, doc_kind: str = "", key: bytes = Depends(data_key),
              db=Depends(get_db)):
    case = _case(db, case_id)
    settings = get_settings(db)
    data = case.property.data if case.property else {}
    result = fields.compute(data, settings, case.report_date)
    result["file_name"] = _file_name(case, data)
    history = db.scalars(select(AuditLog).where(AuditLog.case_id == case.id).order_by(AuditLog.at.desc())
                         .limit(20)).all()
    return page(request, "case.html", case=case, branches=_branches(db), purposes=PURPOSES, data=data,
                result=result, checks=fields.checks(data, result, {d.kind for d in case.documents}), kinds=DOCUMENT_KINDS,
                history=history, doc_kind=doc_kind if doc_kind in DOCUMENT_KINDS else "")


@app.post("/cases/{case_id}")
async def case_update(request: Request, case_id: int, key: bytes = Depends(data_key), db=Depends(get_db)):
    case = _case(db, case_id)
    form = await request.form()
    old_status = case.status
    status = str(form.get("status", case.status))
    if status in dict(STATUSES):
        case.status = status
    branch_id = str(form.get("branch_id", ""))
    case.branch_id = int(branch_id) if branch_id.isdigit() and db.get(Branch, int(branch_id)) else None
    case.purpose = str(form.get("purpose", case.purpose))[:60]
    case.allotted_by = str(form.get("allotted_by", "")).strip()[:120]
    for f in ("allotment_date", "inspection_date", "report_date"):
        setattr(case, f, _parse_date(str(form.get(f, ""))))
    case.fee = fields.to_number(form.get("fee", ""))
    case.notes = str(form.get("notes", ""))[:5000]
    _save_clients(case, [str(x) for x in form.getlist("client_name")], [str(x) for x in form.getlist("client_phone")],
                  [str(x) for x in form.getlist("client_role")])
    if case.status == "site_visit" and not case.inspection_date:
        case.inspection_date = date.today()
    if case.status in ("draft", "sent") and not case.report_date:
        case.report_date = date.today()
    audit(db, "case_updated", case.id, **({"status": [old_status, case.status]} if old_status != case.status else {}))
    db.commit()
    flash(request, "Saved.")
    return back(f"/cases/{case.id}")


@app.post("/cases/{case_id}/delete")
def case_delete(request: Request, case_id: int, confirm: str = Form("", max_length=20),
                key: bytes = Depends(data_key), db=Depends(get_db)):
    case = _case(db, case_id)
    if confirm.strip() != str(case.ref_no):
        flash(request, f"Type the reference number {case.ref_no} to confirm deleting.", "error")
        return back(f"/cases/{case.id}")
    stored = [d.stored_name for d in case.documents]
    ref = case.ref_no
    db.delete(case)
    audit(db, "case_deleted", case_id, ref_no=ref)
    db.commit()
    for name in stored:   # backups keep their own copies, so a deleted case can still be restored
        storage.delete(name)
    flash(request, f"Case {ref} deleted. It is still in backups made before today.")
    return back("/cases")


# ---------------------------------------------------------------- property form

def _file_name(case: Case, data: dict) -> str:
    branch = case.branch
    return fields.file_name(data, branch.bank.short if branch else "", branch.name if branch else "",
                            case.report_date)


NEARBY_KM = 1.0


def _comparables(db, case: Case, prop: Property, limit: int = 8):
    """His own past valuations by the same method within NEARBY_KM. Only when one of the two cases has no
    map location does the same area or TP scheme count instead."""
    if not prop or not (prop.locality or prop.tp_scheme or prop.latitude):
        return []
    stmt = (select(Property).join(Case).where(Property.id != prop.id, Property.rate_sqm.is_not(None),
                                              Property.method == prop.method, Case.status != "cancelled"))
    candidates = db.scalars(stmt).all()
    scored = []
    for p in candidates:
        dist = None
        if prop.latitude and p.latitude:
            dist = _km(prop.latitude, prop.longitude, p.latitude, p.longitude)
        same_area = (prop.locality and p.locality.lower() == prop.locality.lower()) or \
                    (prop.tp_scheme and p.tp_scheme == prop.tp_scheme)
        if (dist <= NEARBY_KM) if dist is not None else same_area:
            same_type = p.property_type == prop.property_type
            scored.append((not same_type, dist if dist is not None else 99, p))
    scored.sort(key=lambda t: (t[0], t[1], -(t[2].case.report_date or t[2].case.allotment_date or date.min).toordinal()))
    return [(p, d) for _, d, p in scored[:limit]]


def _km(lat1, lon1, lat2, lon2) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


@app.get("/cases/{case_id}/property", response_class=HTMLResponse)
def property_page(request: Request, case_id: int, key: bytes = Depends(data_key), db=Depends(get_db)):
    case = _case(db, case_id)
    if case.property is None:
        case.property = Property(data={})
        db.commit()
    settings = get_settings(db)
    data = dict(case.property.data)
    result = fields.compute(data, settings, case.report_date)
    result["file_name"] = _file_name(case, data)
    auto_method = "report_type" not in data
    data.setdefault("report_type", result["method"])   # so the right fields show from the start
    if data.get("tp_scheme"):
        data.setdefault("ip_tp_scheme", "Yes")           # Form 170: in a TP scheme, unless switched off
    firms = [c.strip() for c in settings.get("firm_codes", "").split(",") if c.strip()]
    return page(request, "property.html", case=case, sections=fields.SECTIONS, data=data, result=result,
                doc_kinds={d.kind for d in case.documents},
                checks=fields.checks(data, result, {d.kind for d in case.documents}), settings=settings, firms=firms,
                LB=fields.LB, auto_method=auto_method,
                comparables=_comparables(db, case, case.property))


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


@app.post("/cases/{case_id}/property")
async def property_save(request: Request, case_id: int, key: bytes = Depends(data_key), db=Depends(get_db)):
    case = _case(db, case_id)
    form = await request.form()
    data = fields.clean({k: v for k, v in form.items() if isinstance(v, str)})
    items = fields.clean_items(*([str(x) for x in form.getlist(f"shed_{c}")] for c in ("desc", "area", "rate", "lump")))
    if items:
        data["shed_items"] = items
    excluded = fields.clean_excluded([str(x) for x in form.getlist("shedx_desc")],
                                     [str(x) for x in form.getlist("shedx_area")])
    if excluded:
        data["shed_excluded"] = excluded
    for name, table in fields.TABLES.items():     # Form 170's repeating groups
        rows = fields.clean_table(name, {c.name: [str(x) for x in form.getlist(f"{name}__{c.name}")]
                                         for c in table.cols})
        if rows:
            data[name] = rows
    tech = fields.clean_tech({k: v for k, v in form.items() if k.startswith("tech__") and isinstance(v, str)})
    if tech:
        data["tech"] = tech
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
    flash(request, "Property details saved.")
    section = str(form.get("_section", ""))
    return back(f"/cases/{case.id}/property" + (f"#{section}" if re.fullmatch(r"[a-z]+", section) else ""))


# ---------------------------------------------------------------- documents

@app.post("/cases/{case_id}/documents")
async def document_upload(request: Request, case_id: int, file: UploadFile, kind: str = Form("Other"),
                          key: bytes = Depends(data_key), db=Depends(get_db)):
    case = _case(db, case_id)
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    name = storage.safe_name(file.filename or "")
    if len(data) > MAX_UPLOAD_BYTES:
        flash(request, "That file is over 25 MB.", "error")
    elif not data or not storage.allowed(name, data):
        flash(request, "Upload a PDF, photo (JPG, PNG, HEIC, TIFF) or Word/Excel file.", "error")
    else:
        stored, sha = storage.save(data, key)
        doc = Document(case_id=case.id, kind=kind if kind in DOCUMENT_KINDS else "Other", filename=name,
                       content_type=storage.content_type(name), size=len(data), sha256=sha, stored_name=stored)
        db.add(doc)
        audit(db, "document_added", case.id, filename=name, kind=doc.kind)
        db.commit()
        flash(request, f"Added {name}.")
    return back(f"/cases/{case.id}#documents")


@app.get("/documents/{doc_id}")
def document_open(doc_id: int, download: int = 0, key: bytes = Depends(data_key), db=Depends(get_db)):
    doc = db.get(Document, doc_id)
    if doc is None:
        raise HTTPException(404)
    data = storage.load(doc.stored_name, key)
    inline = doc.content_type in ("application/pdf", "image/jpeg", "image/png") and not download
    disposition = "inline" if inline else "attachment"
    headers = {"Content-Disposition": f'{disposition}; filename="{doc.filename}"'}
    if doc.content_type != "application/pdf":   # the browser's PDF viewer doesn't work inside a sandbox
        headers["Content-Security-Policy"] = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; sandbox"
    return Response(data, media_type=doc.content_type, headers=headers)


@app.post("/documents/{doc_id}/delete")
def document_delete(request: Request, doc_id: int, key: bytes = Depends(data_key), db=Depends(get_db)):
    doc = db.get(Document, doc_id)
    if doc is None:
        raise HTTPException(404)
    case_id, stored = doc.case_id, doc.stored_name
    audit(db, "document_deleted", case_id, filename=doc.filename)
    db.delete(doc)
    db.commit()
    storage.delete(stored)
    flash(request, "Document removed.")
    return back(f"/cases/{case_id}#documents")


# ---------------------------------------------------------------- banks

@app.get("/banks", response_class=HTMLResponse)
def banks_page(request: Request, key: bytes = Depends(data_key), db=Depends(get_db)):
    return page(request, "banks.html", banks=db.scalars(select(Bank).order_by(Bank.name)).all())


@app.post("/banks")
def bank_add(request: Request, name: str = Form(..., max_length=120), short: str = Form("", max_length=20),
             key: bytes = Depends(data_key), db=Depends(get_db)):
    name = " ".join(name.split())
    if db.scalar(select(Bank).where(func.lower(Bank.name) == name.lower())):
        flash(request, "That bank is already in the list.", "error")
    else:
        db.add(Bank(name=name, short=short.strip()))
        db.commit()
        flash(request, f"Added {name}.")
    return back("/banks")


@app.post("/banks/{bank_id}/branches")
def branch_add(request: Request, bank_id: int, name: str = Form(..., max_length=120),
               city: str = Form("", max_length=80), key: bytes = Depends(data_key), db=Depends(get_db)):
    bank = db.get(Bank, bank_id)
    if bank is None:
        raise HTTPException(404)
    db.add(Branch(bank_id=bank.id, name=" ".join(name.split()), city=city.strip()))
    db.commit()
    flash(request, f"Added branch {name} to {bank.short or bank.name}.")
    return back("/banks")


# ---------------------------------------------------------------- settings, backups, activity

@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, key: bytes = Depends(data_key), db=Depends(get_db)):
    settings = get_settings(db)
    destinations = [(str(d), d == BACKUP_DIR or d.exists(), backup.list_backups(d)[:1])
                    for d in backup_destinations(settings)]
    return page(request, "settings.html", settings=settings, destinations=destinations,
                backup_status=backup_status, backup_dir=str(BACKUP_DIR))


SETTING_FIELDS = {"practice_name": 160, "valuer_name": 160, "registration_no": 80, "practice_address": 400,
                  "phone": 30, "email": 120, "valuer_pan": 10, "valuer_mobile": 30, "valuer_capacity": 80,
                  "valuer_place": 80, "first_ref_no": 10, "realisable_pct": 6, "distress_pct": 6,
                  "total_life_years": 6, "jantri_dep_rate": 6, "firm_codes": 60}


@app.post("/settings")
async def settings_save(request: Request, key: bytes = Depends(data_key), db=Depends(get_db)):
    form = await request.form()
    for k, limit in SETTING_FIELDS.items():
        if k in form:
            set_setting(db, k, str(form[k]).strip()[:limit])
    if "extra_backup_dirs" in form:
        dirs = [p.strip() for p in str(form["extra_backup_dirs"]).splitlines() if p.strip()]
        set_setting(db, "extra_backup_dirs", "\n".join(dirs[:5]))
    audit(db, "settings_saved")
    db.commit()
    flash(request, "Settings saved.")
    return back("/settings")


@app.post("/settings/password")
def change_password(request: Request, current_password: str = Form(..., max_length=vault.MAX_PASSWORD),
                    new_password: str = Form(..., max_length=vault.MAX_PASSWORD),
                    key: bytes = Depends(data_key), db=Depends(get_db)):
    if vault.unlock(current_password) is None:
        flash(request, "Your current password was wrong.", "error")
        return back("/settings")
    if problem := vault.password_problem(new_password):
        flash(request, problem, "error")
        return back("/settings")
    vault.set_password(key, new_password)
    audit(db, "password_changed")
    db.commit()
    flash(request, "Password changed. Backups made from now on open with the new password; older ones "
                   "still open with the old password or the recovery key.")
    return back("/settings")


@app.post("/backup-now")
def backup_now(request: Request, key: bytes = Depends(data_key)):
    for dest, result in run_backup(key):
        flash(request, f"Backup to {dest or 'all'}: {result}", "ok" if result.startswith("ok") else "error")
    return back("/settings")


@app.get("/activity", response_class=HTMLResponse)
def activity_page(request: Request, key: bytes = Depends(data_key), db=Depends(get_db)):
    rows = db.scalars(select(AuditLog).order_by(AuditLog.at.desc()).limit(300)).all()
    refs = dict(db.execute(select(Case.id, Case.ref_no)).all())
    return page(request, "activity.html", rows=rows, refs=refs)
