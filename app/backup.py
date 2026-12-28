"""Backups: the one thing that must never fail.

Each backup is a folder `backup-YYYYMMDD-HHMMSS` holding:
  database.enc   a consistent snapshot of the database, encrypted with the data key
  vault.json     the password-locked data key (needed to read anything back)
  manifest.json  what's inside, with checksums
Documents are already encrypted, so they're copied as-is into a shared `files/` folder next to the
backups (they never change once uploaded, so each is copied only once).

Everything in a backup is unreadable without the password or recovery key, so it's safe on a pen
drive, external disk or cloud folder. Old backups are thinned out: the last 14 daily ones plus one per
month are kept.

He restores from Settings, or on a new laptop from the first-run wizard (restore.py). Without the program's
windows: python -m app.backup restore <backup folder> <empty data folder>
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from cryptography.fernet import Fernet

from .config import BACKUP_DIR, DB_PATH, FILES_DIR, VAULT_PATH
from .version import VERSION

KEEP_DAILY = 14


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def snapshot_db(db_path: Path = DB_PATH) -> bytes:
    """A consistent copy even while the app is writing (SQLite's online backup API)."""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "snap.db"
        src, dst = sqlite3.connect(db_path), sqlite3.connect(out)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        return out.read_bytes()


def make_backup(key: bytes, dest_root: Path, db_path: Path = DB_PATH, files_dir: Path = FILES_DIR,
                vault_path: Path = VAULT_PATH, when: datetime | None = None) -> Path:
    when = when or datetime.now()
    dest_root.mkdir(parents=True, exist_ok=True)
    folder = dest_root / f"backup-{when:%Y%m%d-%H%M%S}"
    n = 1
    while folder.exists():                      # two backups in the same second
        n += 1
        folder = dest_root / f"backup-{when:%Y%m%d-%H%M%S}-{n}"
    tmp = dest_root / (folder.name + ".partial")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir()

    (tmp / "database.enc").write_bytes(Fernet(key).encrypt(snapshot_db(db_path)))
    shutil.copy2(vault_path, tmp / "vault.json")

    shared = dest_root / "files"
    shared.mkdir(exist_ok=True)
    files = sorted(p.name for p in files_dir.glob("*.bin"))
    for name in files:
        target = shared / name
        if not target.exists():
            shutil.copy2(files_dir / name, shared / (name + ".tmp"))
            (shared / (name + ".tmp")).replace(target)

    manifest = {"created": when.isoformat(timespec="seconds"), "version": VERSION, "files": files,
                "database_sha256": _sha(tmp / "database.enc")}
    (tmp / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    tmp.replace(folder)   # only a complete backup ever gets the final name
    prune(dest_root)
    return folder


def list_backups(dest_root: Path = BACKUP_DIR) -> list[Path]:
    if not dest_root.exists():
        return []
    return sorted((p for p in dest_root.glob("backup-*") if p.is_dir() and not p.name.endswith(".partial")),
                  reverse=True)


def prune(dest_root: Path) -> None:
    keep: set[Path] = set()
    backups = list_backups(dest_root)
    keep.update(backups[:KEEP_DAILY])
    months: set[str] = set()
    for b in backups:                       # newest first: keep the newest of each month
        month = b.name[7:13]
        if month not in months:
            months.add(month)
            keep.add(b)
    for b in backups:
        if b not in keep:
            shutil.rmtree(b, ignore_errors=True)


def verify(folder: Path, key: bytes) -> dict:
    """Check a backup can really be restored: decrypt it, open it, count records."""
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    if _sha(folder / "database.enc") != manifest["database_sha256"]:
        raise ValueError("The database file in this backup is damaged.")
    raw = Fernet(key).decrypt((folder / "database.enc").read_bytes())
    missing = [f for f in manifest["files"] if not (folder.parent / "files" / f).exists()]
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "check.db"
        p.write_bytes(raw)
        con = sqlite3.connect(p)
        try:
            ok = con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            cases = con.execute("SELECT COUNT(*) FROM cases").fetchone()[0]
        finally:
            con.close()
    return {"ok": ok and not missing, "cases": cases, "documents": len(manifest["files"]),
            "missing_documents": missing, "created": manifest["created"]}


def restore(folder: Path, key: bytes, target_dir: Path) -> None:
    """Rebuild a data folder from a backup. Refuses to overwrite an existing database."""
    target_dir.mkdir(parents=True, exist_ok=True)
    if (target_dir / "valuation.db").exists():
        raise FileExistsError(f"{target_dir} already has a database; restore into an empty folder.")
    info = verify(folder, key)
    if not info["ok"]:
        raise ValueError(f"Backup check failed: {info}")
    (target_dir / "valuation.db").write_bytes(Fernet(key).decrypt((folder / "database.enc").read_bytes()))
    shutil.copy2(folder / "vault.json", target_dir / "vault.json")
    (target_dir / "files").mkdir(exist_ok=True)
    for name in json.loads((folder / "manifest.json").read_text(encoding="utf-8"))["files"]:
        shutil.copy2(folder.parent / "files" / name, target_dir / "files" / name)


if __name__ == "__main__":  # python -m app.backup restore <backup folder> <empty target folder>
    import getpass

    from . import vault
    if len(sys.argv) != 4 or sys.argv[1] != "restore":
        sys.exit(__doc__)
    src, dst = Path(sys.argv[2]), Path(sys.argv[3])
    secret = getpass.getpass("Password (or recovery key): ")
    data_key = vault.unlock(secret, src / "vault.json") or vault.unlock_with_recovery(secret, src / "vault.json")
    if not data_key:
        sys.exit("Wrong password or recovery key.")
    restore(src, data_key, dst)
    print(f"Restored into {dst}. Point VALUATION_DATA_DIR at it, or copy its contents into the data folder.")
