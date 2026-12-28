"""Where the app keeps its data, and its few settings.

Everything lives on this laptop. DATA_DIR holds the database, the encrypted documents and the
key vault; backups go to DATA_DIR/backups plus any extra folders (e.g. a pen drive) set in the app.
"""

from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path

FROZEN = getattr(sys, "frozen", False)          # running as the installed program, not from the source folder
BASE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
# The installed program lives in Program Files, which it can't write to; its records go in the user's own
# application-data folder instead, where Windows keeps each user's program data.
_DEFAULT_DATA = (Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Valuation Records") if FROZEN \
    else BASE_DIR / "instance"
DATA_DIR = Path(os.environ.get("VALUATION_DATA_DIR", _DEFAULT_DATA))
FILES_DIR = DATA_DIR / "files"
BACKUP_DIR = DATA_DIR / "backups"
for _d in (DATA_DIR, FILES_DIR, BACKUP_DIR):
    _d.mkdir(parents=True, exist_ok=True)



def picture(name: str) -> Path:
    """logo-black.png, logo-white.png or app.ico: the practice's own from brand/ if it has any, else the program's.
    brand/ is git-ignored, so a practice's logo is built into its installer but never published."""
    own = BASE_DIR / "brand" / name
    return own if own.exists() and not os.environ.get("VALUATION_PLAIN") else BASE_DIR / "app" / "static" / name


DB_PATH = DATA_DIR / "valuation.db"
VAULT_PATH = DATA_DIR / "vault.json"

HOST = "127.0.0.1"  # only this laptop can reach the app, never the network
PORT = int(os.environ.get("VALUATION_PORT", "8765"))

IDLE_LOCK_MINUTES = int(os.environ.get("IDLE_LOCK_MINUTES", "30"))
MAX_UPLOAD_BYTES = 100 * 1024 * 1024     # a long scanned deed can be large
BACKUP_EVERY_HOURS = 24


def _cookie_key() -> str:
    """Signs the session cookie. It protects nothing secret on its own (the data key is
    never in the cookie), so keeping it in a local file is fine."""
    f = DATA_DIR / "cookie.key"
    if not f.exists():
        f.write_text(secrets.token_urlsafe(48), encoding="utf-8")
    return f.read_text(encoding="utf-8").strip()


COOKIE_KEY = _cookie_key()
