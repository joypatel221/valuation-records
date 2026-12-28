"""Putting a backup back, from inside the program.

Nothing he has now is touched until the backup has been opened, checked and copied aside, documents
included. Then a backup of the present records is made, so a restore can itself be undone, and only
then are the records replaced, in one step that a power cut can't leave half done.

    found = find(places)                         backups lying about, newest first
    key = open_with(folder, current_key, "")     None: it needs that backup's password or recovery key
    ready = prepare(folder, key)                 opened, checked and copied aside; says what is in it
    put_back(ready, current_key)                 the replacement itself
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from . import backup, services, vault
from .config import BACKUP_DIR, DATA_DIR, DB_PATH, FILES_DIR, VAULT_PATH
from .db import SessionLocal, audit, engine, get_settings, init_db, set_setting
from .services import Problem
from .updates import parse, places
from .version import VERSION

ASIDE = DATA_DIR / "restoring"          # the backup is laid out here first


@dataclass
class Found:
    folder: Path
    made: datetime
    documents: int


@dataclass
class Ready:
    folder: Path
    key: bytes
    made: datetime
    cases: int
    documents: int
    lost: list[str] = field(default_factory=list)      # documents that can't be read any more, by name


def _manifest(folder: Path) -> dict:
    try:
        m = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        return {**m, "made": datetime.fromisoformat(m["created"]), "files": list(m["files"])}
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise Problem(f"{folder.name} isn't a complete backup.") from e


def look_in(folder: Path) -> list[Found]:
    """The backups in a folder: the folder may be one, hold them, or hold the folder that holds them."""
    folder = Path(folder)
    if (folder / "manifest.json").exists():
        candidates = [folder]
    else:
        candidates = []
        try:
            for d in (folder, *(p for p in folder.iterdir() if p.is_dir())):
                try:
                    candidates += backup.list_backups(d)
                except OSError:
                    continue                    # a folder Windows won't let us into
        except OSError:
            return []
    out = []
    for c in candidates:
        try:
            m = _manifest(c)
        except Problem:
            continue
        out.append(Found(c, m["made"], len(m["files"])))
    return sorted(out, key=lambda f: f.made, reverse=True)


def find() -> list[Found]:
    """Backups on this laptop, in his backup folders and on pen drives, newest first."""
    with SessionLocal() as db:
        folders = places(services.backup_destinations(get_settings(db)))
    found = {f.folder.resolve(): f for d in folders for f in look_in(d)}
    return sorted(found.values(), key=lambda f: f.made, reverse=True)


def open_with(folder: Path, current: bytes | None, secret: str) -> bytes | None:
    """The key that opens a backup: the one in use now, if it was made with that, or else from its password or
    recovery key. None when it needs one and none is given."""
    try:
        if current:
            try:
                Fernet(current).decrypt((folder / "database.enc").read_bytes())
                return current
            except InvalidToken:
                pass
        if not secret.strip():
            return None
        key = vault.unlock(secret, folder / "vault.json") or vault.unlock_with_recovery(secret, folder / "vault.json")
    except (OSError, ValueError, KeyError) as e:
        raise Problem("This backup can't be read. It may be damaged, or its drive was taken out.") from e
    if key is None:
        raise Problem("That isn't the password or recovery key this backup was made with.")
    return key


def _readable(path: Path, key: bytes) -> bool:
    try:
        Fernet(key).decrypt(path.read_bytes())
        return True
    except (OSError, InvalidToken):
        return False


def prepare(folder: Path, key: bytes) -> Ready:
    """Open the backup, check all of it and copy it aside. Nothing in use is touched."""
    folder, m = Path(folder), _manifest(folder)
    made_by = m.get("version", "")
    if made_by and parse(made_by) > parse(VERSION):
        raise Problem(f"This backup was made by version {made_by} of the program and this is {VERSION}. Install the "
                      "newer version first, then restore.")
    discard()
    try:
        ASIDE.mkdir(parents=True)
        (ASIDE / "files").mkdir()
        try:
            if backup._sha(folder / "database.enc") != m["database_sha256"]:
                raise Problem("The records in this backup are damaged. Choose another one.")
            (ASIDE / "valuation.db").write_bytes(Fernet(key).decrypt((folder / "database.enc").read_bytes()))
            con = sqlite3.connect(ASIDE / "valuation.db")
            try:
                if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise Problem("The records in this backup are damaged. Choose another one.")
                cases = con.execute("SELECT COUNT(*) FROM cases").fetchone()[0]
                docs = con.execute("SELECT stored_name, filename FROM documents").fetchall()
            finally:
                con.close()
        except (InvalidToken, KeyError, sqlite3.DatabaseError) as e:
            raise Problem("The records in this backup are damaged. Choose another one.") from e
        shutil.copy2(folder / "vault.json", ASIDE / "vault.json")
        lost = []
        for stored, name in docs:
            if _readable(FILES_DIR / stored, key):
                continue                        # already here, and good: documents never change
            src = folder.parent / "files" / stored
            if _readable(src, key):
                shutil.copy2(src, ASIDE / "files" / stored)
            else:
                lost.append(name)
    except OSError as e:
        discard()
        raise Problem(f"The backup couldn't be copied: {e.strerror or e}. Check that its drive is connected and that "
                      "this laptop has free space.") from e
    except Problem:
        discard()
        raise
    return Ready(folder, key, m["made"], cases, len(docs), lost)


def discard() -> None:
    shutil.rmtree(ASIDE, ignore_errors=True)


def _replace_db(source: Path) -> None:
    """Put source's contents in the live database in one transaction (SQLite's own backup), which works while
    the program has it open and is all or nothing."""
    src, dst = sqlite3.connect(source), sqlite3.connect(DB_PATH)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    engine.dispose()


def put_back(ready: Ready, current: bytes | None) -> Path | None:
    """Replace the records with the prepared backup. current: the key in use, None on a laptop not set up yet.
    Returns the backup made of what was here before."""
    if not services._backup_lock.acquire(timeout=120):
        raise Problem("A backup is still running. Try again in a minute.")
    try:
        before, dirs = None, []
        if current:
            try:
                before = backup.make_backup(current, BACKUP_DIR)
                good = backup.verify(before, current)["ok"]
            except Exception as e:  # noqa: BLE001 - without it, a restore couldn't be undone
                raise Problem(f"Your present records couldn't be backed up first, so nothing was changed ({e}).") from e
            if not good:
                raise Problem("The backup of your present records didn't pass its check, so nothing was changed.")
            with SessionLocal() as db:
                dirs = [d for d in get_settings(db).get("extra_backup_dirs", "").splitlines() if d.strip()]
        elif vault.exists():
            raise Problem("Unlock the program first.")
        old = ASIDE / "before.db"
        old.write_bytes(backup.snapshot_db())
        try:
            for f in (ASIDE / "files").iterdir():
                os.replace(f, FILES_DIR / f.name)
            _replace_db(ASIDE / "valuation.db")
            if ready.key != current:                    # another laptop's: its password comes with it
                os.replace(ASIDE / "vault.json", VAULT_PATH)
        except Exception as e:  # noqa: BLE001 - back to how it was, then said plainly
            _replace_db(old)
            raise Problem(f"The backup couldn't be put back, so your records are as they were ({e}).") from e
        init_db()                                       # tables added since an older backup
        with SessionLocal() as db:
            have = [d for d in get_settings(db).get("extra_backup_dirs", "").splitlines() if d.strip()]
            set_setting(db, "extra_backup_dirs", "\n".join(list(dict.fromkeys(dirs + have))[:5]))
            audit(db, "backup_restored", made=ready.made.isoformat(), cases=ready.cases, documents=ready.documents,
                  documents_lost=len(ready.lost), kept_before=before.name if before else "")
            db.commit()
        return before
    finally:
        services._backup_lock.release()
        discard()


# ---------------------------------------------------------------- a damaged records file

def damaged() -> bool:
    """The records file can't be read (a failing disk, say). Being busy or locked is not damage."""
    if not DB_PATH.exists():
        return False
    con = sqlite3.connect(DB_PATH)
    try:
        return con.execute("PRAGMA quick_check").fetchone()[0] != "ok"
    except sqlite3.OperationalError:
        return False
    except sqlite3.DatabaseError:
        return True
    finally:
        con.close()


def set_aside() -> Path:
    """Move a damaged records file, and the lock that goes with it, into a folder of its own; nothing is
    deleted. The program is then as on a laptop not set up yet, ready for a backup."""
    folder = DATA_DIR / f"damaged-{datetime.now():%Y%m%d-%H%M%S}"
    folder.mkdir()
    engine.dispose()
    # the lock first: stopped half way, the damaged file is still there to be found at the next start
    for p in (VAULT_PATH, DB_PATH, *(DB_PATH.with_name(DB_PATH.name + s) for s in ("-wal", "-shm"))):
        if p.exists():
            os.replace(p, folder / p.name)
    return folder
