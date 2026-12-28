"""Database: one SQLite file on the laptop. No server to install or keep running."""

from __future__ import annotations

import builtins
import json
from datetime import date, datetime

from sqlalchemy import (JSON, Date, DateTime, Float, ForeignKey, Integer, LargeBinary, String, Text, create_engine,
                        event, func, select, update)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

from .config import DB_PATH

STATUSES = [
    ("allotted", "Allotted"),
    ("site_visit", "Site visit done"),
    ("draft", "Report drafted"),
    ("sent", "Sent to bank"),
    ("invoiced", "Invoiced"),
    ("paid", "Paid"),
    ("cancelled", "Cancelled"),
]
STATUS_LABEL = dict(STATUSES)
PURPOSES = ["Housing Loan", "Housing loan Takeover", "Mortgage loan", "Collateral Security", "Financial Review",
            "Auction", "DRT", "Other"]


def now() -> datetime:
    return datetime.now().replace(microsecond=0)


class Base(DeclarativeBase):
    pass


class Bank(Base):
    __tablename__ = "banks"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)       # State Bank of India
    short: Mapped[str] = mapped_column(String(20), default="")          # SBI
    branches: Mapped[list["Branch"]] = relationship(back_populates="bank", order_by="Branch.name")


class Branch(Base):
    __tablename__ = "branches"
    id: Mapped[int] = mapped_column(primary_key=True)
    bank_id: Mapped[int] = mapped_column(ForeignKey("banks.id"))
    name: Mapped[str] = mapped_column(String(120))                      # Bopal
    city: Mapped[str] = mapped_column(String(80), default="")
    bank: Mapped[Bank] = relationship(back_populates="branches")

    @property
    def label(self) -> str:
        return f"{self.bank.short or self.bank.name}, {self.name}"


class Case(Base):
    """One valuation job, from allotment to payment."""
    __tablename__ = "cases"
    id: Mapped[int] = mapped_column(primary_key=True)
    ref_no: Mapped[int] = mapped_column(Integer, unique=True, index=True)
    status: Mapped[str] = mapped_column(String(20), default="allotted", index=True)
    branch_id: Mapped[int | None] = mapped_column(ForeignKey("branches.id"))
    allotted_by: Mapped[str] = mapped_column(String(120), default="")   # bank officer, for reference
    purpose: Mapped[str] = mapped_column(String(60), default="Housing loan")
    allotment_date: Mapped[date | None] = mapped_column(Date)
    inspection_date: Mapped[date | None] = mapped_column(Date)
    report_date: Mapped[date | None] = mapped_column(Date)
    fee: Mapped[float | None] = mapped_column(Float)
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)

    branch: Mapped[Branch | None] = relationship()
    clients: Mapped[list["Client"]] = relationship(back_populates="case", cascade="all, delete-orphan",
                                                   order_by="Client.position")
    property: Mapped["Property | None"] = relationship(back_populates="case", cascade="all, delete-orphan",
                                                       uselist=False)
    documents: Mapped[list["Document"]] = relationship(back_populates="case", cascade="all, delete-orphan",
                                                       order_by="Document.uploaded_at")

    @builtins.property  # `property` here is the relationship below
    def status_label(self) -> str:
        return STATUS_LABEL.get(self.status, self.status)

    @builtins.property  # `property` here is the relationship below
    def client_names(self) -> str:
        return ", ".join(c.name for c in self.clients)


class Client(Base):
    __tablename__ = "clients"
    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id"))
    position: Mapped[int] = mapped_column(Integer, default=0)
    name: Mapped[str] = mapped_column(String(160))
    phone: Mapped[str] = mapped_column(String(30), default="")
    role: Mapped[str] = mapped_column(String(30), default="Owner")     # Owner / Purchaser / Willing purchaser
    case: Mapped[Case] = relationship(back_populates="clients")


class Property(Base):
    """The property being valued. Every form field lives in `data` (see fields.py), so a new field
    or a regulation change means editing the field list, not migrating the database. A few fields
    are copied into columns so they can be searched and compared quickly."""
    __tablename__ = "properties"
    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id"), unique=True)
    data: Mapped[dict] = mapped_column(JSON, default=dict)

    # searchable copies, refreshed on every save
    property_type: Mapped[str] = mapped_column(String(40), default="", index=True)
    locality: Mapped[str] = mapped_column(String(120), default="", index=True)
    building: Mapped[str] = mapped_column(String(160), default="", index=True)
    tp_scheme: Mapped[str] = mapped_column(String(40), default="", index=True)
    fp_no: Mapped[str] = mapped_column(String(40), default="")
    method: Mapped[str] = mapped_column(String(20), default="")          # L&B or Composite
    area_sqm: Mapped[float | None] = mapped_column(Float)               # construction area as per document
    rate_sqm: Mapped[float | None] = mapped_column(Float)               # adopted rate per sq. m.: composite or land
    market_value: Mapped[float | None] = mapped_column(Float)
    latitude: Mapped[float | None] = mapped_column(Float)
    longitude: Mapped[float | None] = mapped_column(Float)

    case: Mapped[Case] = relationship(back_populates="property")


DOCUMENT_KINDS = ["Village form 7/12 (VF-7&12)", "Village form 8-A (VF-8A)", "Village form 6 (VF-6)", "Sale deed", "Index copy", "Agreement to sell",
                  "NA order", "Building permission", "BU permission", "Approved plan", "Property tax bill",
                  "Allotment / share certificate", "RERA certificate",
                  # documents Form 170 asks to be uploaded
                  "Site plan (dimensioned)", "Plans and elevations", "Technical details sheet", "Contract agreement",
                  "Material and labour rate proof", "Covenant / easement document",
                  "TP scheme / development plan document", "Development contribution document",
                  "Acquisition notification", "Owner-occupied portion document", "Machinery invoice / quotation",
                  "Valuation report", "Photo", "Location map", "Jantri screenshot", "Other"]
PHOTO_KINDS = ("Photo", "Location map", "Jantri screenshot")     # the pictures that can be printed in the report


class Document(Base):
    """An uploaded file. The bytes are stored encrypted in FILES_DIR/<stored_name>, never in the DB."""
    __tablename__ = "documents"
    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id"), index=True)
    kind: Mapped[str] = mapped_column(String(60), default="Other")
    filename: Mapped[str] = mapped_column(String(200))
    content_type: Mapped[str] = mapped_column(String(80))
    size: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    stored_name: Mapped[str] = mapped_column(String(80), unique=True)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    case: Mapped[Case] = relationship(back_populates="documents")
    photo: Mapped["ReportPhoto | None"] = relationship(back_populates="document", cascade="all, delete-orphan",
                                                       passive_deletes=True)


PHOTO_PLACES = {"photos": "In the report", "cover": "On the cover too", "": "Left out"}


class ReportPhoto(Base):
    """How a photo or location map goes in the report: its place in the order, caption, whether it is left
    out or also shown on the cover, and the turn the valuer gave it. Its geotag and a small copy for the
    screen are kept here so the photo needn't be decrypted each time the case opens."""
    __tablename__ = "report_photos"
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    caption: Mapped[str] = mapped_column(String(200), default="")
    place: Mapped[str] = mapped_column(String(10), default="photos")       # photos / cover / "" (left out)
    rotation: Mapped[int] = mapped_column(Integer, default=0)
    readable: Mapped[bool] = mapped_column(default=True)
    taken_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    thumb: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    document: Mapped[Document] = relationship(back_populates="photo")


class ReportDraft(Base):
    """The Word file a case's report is being finished in. He changes it freely in Word, and the final PDF is
    made from it as he saved it. base_sha is the file as the program last left it, so a different one means
    he has changed it; details is the case as it was when the file was made (services.case_details)."""
    __tablename__ = "report_drafts"
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"), primary_key=True)
    path: Mapped[str] = mapped_column(Text)
    made_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    base_sha: Mapped[str] = mapped_column(String(64), default="")
    edited: Mapped[bool] = mapped_column(default=False)
    details: Mapped[str] = mapped_column(String(64), default="")
    pdf_path: Mapped[str] = mapped_column(Text, default="")
    final_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")


class ReportFormat(Base):
    """A report format and the fields its form asks for (fields.FormatView). The standard four are added on
    first use; the valuer edits them and copies them into new formats. base is the standard format whose
    rules (Form 170 schedules, CBDT annexure) a format follows."""
    __tablename__ = "report_formats"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    base: Mapped[str] = mapped_column(String(40))
    position: Mapped[int] = mapped_column(Integer, default=0)
    layout: Mapped[dict] = mapped_column(JSON, default=dict)
    notes: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class ReportTemplate(Base):
    """A Word template for a report format. method limits it to L&B or Composite cases ("" = any). Kept in
    the database (not loose files) so the daily backup carries it."""
    __tablename__ = "report_templates"
    id: Mapped[int] = mapped_column(primary_key=True)
    format_name: Mapped[str] = mapped_column(String(80), index=True)
    method: Mapped[str] = mapped_column(String(20), default="")
    title: Mapped[str] = mapped_column(String(120))
    filename: Mapped[str] = mapped_column(String(200), default="")
    content: Mapped[bytes] = mapped_column(LargeBinary)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class Stamp(Base):
    """The round stamp of one firm code, put on its reports wherever the template has the stamp."""
    __tablename__ = "stamps"
    code: Mapped[str] = mapped_column(String(10), primary_key=True)
    filename: Mapped[str] = mapped_column(String(200), default="")
    content: Mapped[bytes] = mapped_column(LargeBinary)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class Letterhead(Base):
    """The letterhead picture of one firm code (N, BA ...), printed at the top of its reports."""
    __tablename__ = "letterheads"
    code: Mapped[str] = mapped_column(String(10), primary_key=True)
    filename: Mapped[str] = mapped_column(String(200), default="")
    content: Mapped[bytes] = mapped_column(LargeBinary)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class AuditLog(Base):
    """What was done and when, so mistakes can be traced and nothing changes silently."""
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    action: Mapped[str] = mapped_column(String(60))
    case_id: Mapped[int | None] = mapped_column(Integer, index=True)
    detail: Mapped[str] = mapped_column(Text, default="")


engine = create_engine(f"sqlite:///{DB_PATH.as_posix()}", connect_args={"check_same_thread": False})


@event.listens_for(engine, "connect")
def _sqlite_pragmas(conn, _record):
    cur = conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL")   # safe if the laptop loses power mid-save
    cur.execute("PRAGMA foreign_keys=ON")
    cur.execute("PRAGMA synchronous=FULL")
    cur.close()


SessionLocal = sessionmaker(engine, expire_on_commit=False)

DEFAULT_SETTINGS = {
    "practice_name": "", "valuer_name": "", "registration_no": "", "practice_address": "", "phone": "",
    "email": "", "valuer_pan": "", "valuer_mobile": "", "valuer_capacity": "Registered Valuer",
    "valuer_place": "", "first_ref_no": "1", "realisable_pct": "90", "distress_pct": "80", "total_life_years": "60",
    "jantri_dep_rate": "1.2", "firm_codes": "", "extra_backup_dirs": "", "last_backup_at": "",
    "reports_folder": "", "formulas": "[]", "getting_started": "",
}


# Older names for the village forms, renamed so all three read as village forms.
RENAMED_KINDS = {"7/12 extract": "Village form 7/12 (VF-7&12)", "8-A": "Village form 8-A (VF-8A)",
                 "Village form 6": "Village form 6 (VF-6)"}


def init_db() -> None:
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        for old, new in RENAMED_KINDS.items():
            db.execute(update(Document).where(Document.kind == old).values(kind=new))
        for k, v in DEFAULT_SETTINGS.items():
            if db.get(Setting, k) is None:
                db.add(Setting(key=k, value=v))
        db.commit()


def get_settings(db) -> dict[str, str]:
    return {s.key: s.value for s in db.scalars(select(Setting))}


def set_setting(db, key: str, value: str) -> None:
    s = db.get(Setting, key) or Setting(key=key)
    s.value = value
    db.add(s)


def next_ref_no(db) -> int:
    last = db.scalar(select(func.max(Case.ref_no)))
    first = int(get_settings(db).get("first_ref_no") or 1)
    return max(first, (last or 0) + 1)


def audit(db, action: str, case_id: int | None = None, **detail) -> None:
    db.add(AuditLog(action=action, case_id=case_id, detail=json.dumps(detail, default=str) if detail else ""))
