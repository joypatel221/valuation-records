"""Sign updates.  Run by packaging\\build.ps1:

  make_update.py key     make sure the signing key exists (it is made once, on the first build)
  make_update.py pack    turn dist\\Valuation Records Setup.exe into dist\\Valuation Records <version>.vrupdate

The private key is kept outside the project, in %USERPROFILE%\\.valuation-records\\update-signing-key.pem.
Keep a copy of it somewhere safe (a pen drive): without it, no update can ever be made that the
installed program will accept, and he would have to reinstall from a new setup wizard instead.
The public half goes in the program, as app/update_key.pub."""

from __future__ import annotations

import hashlib
import io
import json
import sys
import zipfile
from datetime import datetime
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.version import VERSION  # noqa: E402

KEY_DIR = Path.home() / ".valuation-records"
PRIVATE = KEY_DIR / "update-signing-key.pem"
PUBLIC = ROOT / "app" / "update_key.pub"
SETUP = ROOT / "dist" / "Valuation Records Setup.exe"
NOTES = ROOT / "packaging" / "whats-new.txt"


def _public_pem(key: Ed25519PrivateKey) -> bytes:
    return key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)


def ensure_key() -> None:
    if PRIVATE.exists():
        key = serialization.load_pem_private_key(PRIVATE.read_bytes(), password=None)
        if not PUBLIC.exists() or PUBLIC.read_bytes() != _public_pem(key):
            PUBLIC.write_bytes(_public_pem(key))
            print("Wrote app/update_key.pub from the signing key.")
        return
    if PUBLIC.exists():
        sys.exit(f"The signing key is missing ({PRIVATE}). Put the saved copy back there. "
                 "(Only if it is truly lost: delete app/update_key.pub to make a new one; the installed "
                 "program will then need one fresh install from the setup wizard.)")
    KEY_DIR.mkdir(parents=True, exist_ok=True)
    key = Ed25519PrivateKey.generate()
    PRIVATE.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()))
    PUBLIC.write_bytes(_public_pem(key))
    print(f"Made a new update signing key: {PRIVATE}")
    print("KEEP A COPY OF IT SOMEWHERE SAFE. Updates can only be made with it.")


def pack(setup: Path = SETUP, out_dir: Path | None = None, notes: str | None = None,
         version: str = VERSION, private: Path = PRIVATE) -> Path:
    key = serialization.load_pem_private_key(private.read_bytes(), password=None)
    data = setup.read_bytes()
    if notes is None:
        notes = NOTES.read_text(encoding="utf-8").strip() if NOTES.exists() else ""
    manifest = json.dumps({"app": "Valuation Records", "version": version, "notes": notes,
                           "built": datetime.now().strftime("%d-%m-%Y"),
                           "sha256": hashlib.sha256(data).hexdigest()}, ensure_ascii=False, indent=1).encode()
    out = (out_dir or setup.parent) / f"Valuation Records {version}.vrupdate"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:       # the wizard is compressed already
        z.writestr("manifest.json", manifest)
        z.writestr("manifest.sig", key.sign(manifest))
        z.writestr("setup.exe", data)
    out.write_bytes(buf.getvalue())
    return out


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else ""
    if what == "key":
        ensure_key()
    elif what == "pack":
        print(f"Update file: {pack()}")
    else:
        sys.exit(__doc__)
