"""Uploaded documents, stored encrypted on disk with the vault's data key."""

from __future__ import annotations

import hashlib
import mimetypes
import secrets
from pathlib import Path

from cryptography.fernet import Fernet

from .config import FILES_DIR

# What we accept, checked by the file's first bytes, not just its name.
SIGNATURES = {
    ".pdf": [b"%PDF"],
    ".jpg": [b"\xff\xd8\xff"], ".jpeg": [b"\xff\xd8\xff"],
    ".jfif": [b"\xff\xd8\xff"], ".webp": [b"WEBP"], ".bmp": [b"BM"],
    ".png": [b"\x89PNG\r\n\x1a\n"],
    ".tif": [b"II*\x00", b"MM\x00*"], ".tiff": [b"II*\x00", b"MM\x00*"],
    ".heic": [b"ftypheic", b"ftypheix", b"ftypmif1", b"ftypmsf1", b"ftyphevc"],
    ".docx": [b"PK\x03\x04"], ".xlsx": [b"PK\x03\x04"], ".xls": [b"\xd0\xcf\x11\xe0"], ".doc": [b"\xd0\xcf\x11\xe0"],
}


def allowed(filename: str, data: bytes) -> bool:
    ext = Path(filename).suffix.lower()
    sigs = SIGNATURES.get(ext)
    if not sigs:
        return False
    if ext == ".pdf":
        return b"%PDF-" in data[:1024]        # some scanners write a few bytes before it
    head = data[:16]
    return any(head.startswith(s) or s in head for s in sigs)


def safe_name(filename: str) -> str:
    name = Path(filename or "file").name
    keep = "".join(ch if ch.isalnum() or ch in " ._-()" else "_" for ch in name).strip()
    return (keep or "file")[:150]


def save(data: bytes, key: bytes, files_dir: Path = FILES_DIR) -> tuple[str, str]:
    """Encrypt and store. Returns (stored_name, sha256 of the original)."""
    stored = secrets.token_hex(16) + ".bin"
    tmp = files_dir / (stored + ".tmp")
    tmp.write_bytes(Fernet(key).encrypt(data))
    tmp.replace(files_dir / stored)
    return stored, hashlib.sha256(data).hexdigest()


def load(stored_name: str, key: bytes, files_dir: Path = FILES_DIR) -> bytes:
    return Fernet(key).decrypt((files_dir / stored_name).read_bytes())


def delete(stored_name: str, files_dir: Path = FILES_DIR) -> None:
    (files_dir / stored_name).unlink(missing_ok=True)


def content_type(filename: str) -> str:
    return mimetypes.guess_type(filename)[0] or "application/octet-stream"
