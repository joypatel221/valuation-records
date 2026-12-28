"""The key that encrypts documents and backups, locked by the user's password.

A random data key encrypts everything. That key is stored only "wrapped" (encrypted) twice:
once with a key derived from the password, once with a recovery key shown at setup. So:
- a stolen laptop or pen-drive backup is unreadable without the password;
- changing the password only re-wraps the data key, nothing is re-encrypted;
- a forgotten password can be replaced using the recovery key.
While the app is unlocked the data key is held in memory only, never on disk or in a cookie.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from .config import IDLE_LOCK_MINUTES, VAULT_PATH

MIN_PASSWORD = 10
MAX_PASSWORD = 256
_SCRYPT = dict(n=2**15, r=8, p=1, dklen=32, maxmem=64 * 1024 * 1024)


class VaultError(Exception):
    pass


def password_problem(password: str) -> str | None:
    if len(password) < MIN_PASSWORD:
        return f"Use a password of at least {MIN_PASSWORD} characters."
    if len(password) > MAX_PASSWORD:
        return "That password is too long."
    return None


def _kdf(secret: str, salt: bytes) -> bytes:
    raw = hashlib.scrypt(secret.encode(), salt=salt, **_SCRYPT)
    return base64.urlsafe_b64encode(raw)


def _wrap(data_key: bytes, secret: str) -> dict:
    salt = os.urandom(16)
    return {"salt": base64.b64encode(salt).decode(),
            "key": Fernet(_kdf(secret, salt)).encrypt(data_key).decode()}


def _unwrap(entry: dict, secret: str) -> bytes | None:
    try:
        return Fernet(_kdf(secret, base64.b64decode(entry["salt"]))).decrypt(entry["key"].encode())
    except (InvalidToken, KeyError, ValueError):
        return None


def _normalise_recovery(code: str) -> str:
    return "".join(ch for ch in code.upper() if ch.isalnum())


def exists(path: Path = VAULT_PATH) -> bool:
    return path.exists()


def create(password: str, path: Path = VAULT_PATH) -> tuple[bytes, str]:
    """First run: make the data key. Returns (data_key, recovery_key to show once)."""
    if path.exists():
        raise VaultError("Already set up.")
    data_key = Fernet.generate_key()
    raw = secrets.token_hex(12).upper()  # 24 hex chars, shown in groups of 4
    recovery = "-".join(raw[i:i + 4] for i in range(0, len(raw), 4))
    _save({"version": 1, "password": _wrap(data_key, password),
           "recovery": _wrap(data_key, _normalise_recovery(recovery))}, path)
    return data_key, recovery


def unlock(password: str, path: Path = VAULT_PATH) -> bytes | None:
    if len(password) > MAX_PASSWORD:
        return None
    return _unwrap(_load(path)["password"], password)


def unlock_with_recovery(code: str, path: Path = VAULT_PATH) -> bytes | None:
    return _unwrap(_load(path)["recovery"], _normalise_recovery(code))


def set_password(data_key: bytes, new_password: str, path: Path = VAULT_PATH) -> None:
    v = _load(path)
    v["password"] = _wrap(data_key, new_password)
    _save(v, path)


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _save(v: dict, path: Path) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(v, indent=1), encoding="utf-8")
    os.replace(tmp, path)  # atomic: a crash never leaves a half-written vault


# ---------------------------------------------------------------- unlocked sessions (memory only)

@dataclass
class _Unlocked:
    key: bytes
    last_seen: float


class Sessions:
    """Maps a random session token (in the signed cookie) to the data key, in memory.
    Restarting the app, logging out, or being idle locks everything again."""

    def __init__(self, idle_minutes: int = IDLE_LOCK_MINUTES):
        self.idle = idle_minutes * 60
        self._s: dict[str, _Unlocked] = {}
        self._lock = threading.Lock()

    def start(self, key: bytes) -> str:
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._s[token] = _Unlocked(key, time.monotonic())
        return token

    def key_for(self, token: str | None) -> bytes | None:
        if not token:
            return None
        with self._lock:
            s = self._s.get(token)
            if s is None:
                return None
            if time.monotonic() - s.last_seen > self.idle:
                del self._s[token]
                return None
            s.last_seen = time.monotonic()
            return s.key

    def end(self, token: str | None) -> None:
        with self._lock:
            self._s.pop(token or "", None)

    def end_all(self) -> None:
        with self._lock:
            self._s.clear()


sessions = Sessions()


def same(a: str, b: str) -> bool:
    return bool(a and b) and hmac.compare_digest(a, b)
