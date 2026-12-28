"""Offline updates.

An update is one file, "Valuation Records 1.2.0.vrupdate", made by packaging\\build.ps1. It is a zip of
the setup wizard and a manifest (version, notes, the wizard's SHA-256), signed with Ed25519. The
private key stays on the computer that builds the program; the program carries only the public key
(app/update_key.pub). So an update can come by pen drive, a shared folder or WhatsApp, and the program
installs only one that was made by that computer and is newer than itself.

Installing: a backup is made first, the wizard is unpacked and checked again, then run silently (it
closes the program, replaces it and opens it again). His records are not touched by installing."""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import string
import subprocess
import sys
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import load_pem_public_key

from .config import BASE_DIR
from .version import VERSION

SUFFIX = ".vrupdate"
APP = "Valuation Records"
KEY_FILE = BASE_DIR / "app" / "update_key.pub"
MAX_SIZE = 400 * 1024 * 1024


class UpdateProblem(Exception):
    """Why an update file can't be used, in words for the valuer."""


@dataclass
class Update:
    path: Path
    version: str
    notes: str
    built: str
    sha256: str

    @property
    def newer(self) -> bool:
        return parse(self.version) > parse(VERSION)


def parse(version: str) -> tuple[int, ...]:
    try:
        return tuple(int(x) for x in version.strip().split("."))
    except ValueError:
        return (0,)


def public_key(pem: bytes | None = None) -> Ed25519PublicKey | None:
    try:
        data = pem if pem is not None else KEY_FILE.read_bytes()
    except OSError:
        return None
    key = load_pem_public_key(data)
    return key if isinstance(key, Ed25519PublicKey) else None


def read(path: Path, key: Ed25519PublicKey | None = None) -> Update:
    """The update in this file, once its signature and contents check out."""
    path = Path(path)
    key = key or public_key()
    if key is None:
        raise UpdateProblem("This copy of the program has no update key, so it can't check updates.")
    try:
        if path.stat().st_size > MAX_SIZE:
            raise UpdateProblem("That file is too big to be an update.")
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            if not {"manifest.json", "manifest.sig", "setup.exe"} <= names:
                raise UpdateProblem("That isn't an update file for this program.")
            manifest, sig = z.read("manifest.json"), z.read("manifest.sig")
            try:
                key.verify(sig, manifest)
            except InvalidSignature:
                raise UpdateProblem("This update wasn't made for this program (its signature doesn't match), "
                                    "so it won't be installed.") from None
            m = json.loads(manifest)
            if m.get("app") != APP:
                raise UpdateProblem("That update is for another program.")
            h = hashlib.sha256()
            with z.open("setup.exe") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
            if h.hexdigest() != m.get("sha256"):
                raise UpdateProblem("The update file is damaged (it may not have copied fully). Copy it again.")
    except (OSError, zipfile.BadZipFile, ValueError, KeyError):
        raise UpdateProblem("The update file can't be read. It may be damaged or not fully copied.") from None
    return Update(path, str(m.get("version", "")), str(m.get("notes", "")), str(m.get("built", "")), m["sha256"])


def _removable_drives() -> list[Path]:
    if sys.platform != "win32":
        return []
    out = []
    mask = ctypes.windll.kernel32.GetLogicalDrives()
    for i, letter in enumerate(string.ascii_uppercase):
        if mask >> i & 1:
            root = f"{letter}:\\"
            if ctypes.windll.kernel32.GetDriveTypeW(root) == 2:        # DRIVE_REMOVABLE: pen drives, cards
                out.append(Path(root))
    return out


def places(extra: list[Path] = ()) -> list[Path]:
    """Where an update is looked for: pen drives, Downloads (WhatsApp and browsers save there), the
    desktop, Documents and his backup folders. Only the top of each folder is looked at."""
    home = Path.home()
    return [*_removable_drives(), home / "Downloads", home / "Desktop", home / "Documents", *extra]


def find(extra: list[Path] = (), key: Ed25519PublicKey | None = None) -> Update | None:
    """The newest good update newer than this program, if one is lying about."""
    best = None
    for folder in places(extra):
        try:
            files = [p for p in Path(folder).iterdir() if p.suffix.lower() == SUFFIX and p.is_file()]
        except OSError:
            continue
        for p in files:
            try:
                u = read(p, key)
            except UpdateProblem:
                continue
            if u.newer and (best is None or parse(u.version) > parse(best.version)):
                best = u
    return best


def unpack(update: Update) -> Path:
    """The setup wizard, unpacked to a fresh folder and checked once more."""
    folder = Path(tempfile.mkdtemp(prefix="valuation-update-"))
    target = folder / f"{APP} Setup {update.version}.exe"
    h = hashlib.sha256()
    with zipfile.ZipFile(update.path) as z, z.open("setup.exe") as src, open(target, "wb") as out:
        for chunk in iter(lambda: src.read(1 << 20), b""):
            h.update(chunk)
            out.write(chunk)
    if h.hexdigest() != update.sha256:
        raise UpdateProblem("The update changed while it was being unpacked. Try again.")
    return target


def launch(setup: Path) -> None:
    """Run the wizard on its own: it waits for this program to close, replaces it, and opens it again."""
    log = setup.with_suffix(".log")
    flags = 0x00000008 | 0x00000200 if sys.platform == "win32" else 0    # DETACHED_PROCESS | NEW_PROCESS_GROUP
    subprocess.Popen([str(setup), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS",
                      f"/LOG={log}"], creationflags=flags, close_fds=True, cwd=str(setup.parent),
                     env={**os.environ})
