"""Offline updates: signed update files, finding them, and offering them in the program."""

import json
import os
import zipfile

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app import updates  # noqa: E402
from app.version import VERSION  # noqa: E402
from .packaging_helpers import make_update  # noqa: E402
from .test_desktop import key, no_background_backup, qapp  # noqa: E402,F401


@pytest.fixture
def signer(tmp_path):
    key = Ed25519PrivateKey.generate()
    pem = tmp_path / "key.pem"
    pem.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                      serialization.NoEncryption()))
    pub = updates.public_key(key.public_key().public_bytes(serialization.Encoding.PEM,
                                                            serialization.PublicFormat.SubjectPublicKeyInfo))
    return pem, pub


def _newer():
    major, minor, *_ = updates.parse(VERSION) + (0, 0)
    return f"{major}.{minor + 1}.0"


def test_versions_compare_as_numbers():
    assert updates.parse("1.10.0") > updates.parse("1.9.3")
    assert updates.parse("nonsense") == (0,)


def test_a_signed_update_is_read_and_unpacked(tmp_path, signer):
    pem, pub = signer
    setup = tmp_path / "Valuation Records Setup.exe"
    setup.write_bytes(b"MZ wizard" * 1000)
    path = make_update.pack(setup, tmp_path, "Stamps per firm.\nNew icons.", _newer(), pem)
    u = updates.read(path, pub)
    assert u.version == _newer() and u.newer and u.notes.startswith("Stamps")
    exe = updates.unpack(u)
    assert exe.read_bytes() == setup.read_bytes()


def test_tampered_or_foreign_updates_are_refused(tmp_path, signer):
    pem, pub = signer
    setup = tmp_path / "s.exe"
    setup.write_bytes(b"MZ" * 500)
    good = make_update.pack(setup, tmp_path, "", _newer(), pem)
    # another key: not ours
    other = Ed25519PrivateKey.generate()
    other_pub = updates.public_key(other.public_key().public_bytes(serialization.Encoding.PEM,
                                                                    serialization.PublicFormat.SubjectPublicKeyInfo))
    with pytest.raises(updates.UpdateProblem, match="signature"):
        updates.read(good, other_pub)
    # the wizard swapped inside a genuine manifest
    bad = tmp_path / "bad.vrupdate"
    with zipfile.ZipFile(good) as z, zipfile.ZipFile(bad, "w") as out:
        for n in z.namelist():
            out.writestr(n, b"MZ evil" if n == "setup.exe" else z.read(n))
    with pytest.raises(updates.UpdateProblem, match="damaged"):
        updates.read(bad, pub)
    # the manifest edited to claim a higher version
    edited = tmp_path / "edited.vrupdate"
    with zipfile.ZipFile(good) as z, zipfile.ZipFile(edited, "w") as out:
        for n in z.namelist():
            data = z.read(n)
            if n == "manifest.json":
                m = json.loads(data)
                m["version"] = "99.0.0"
                data = json.dumps(m).encode()
            out.writestr(n, data)
    with pytest.raises(updates.UpdateProblem, match="signature"):
        updates.read(edited, pub)
    half = tmp_path / "half.vrupdate"
    half.write_bytes(good.read_bytes()[: good.stat().st_size // 2])
    with pytest.raises(updates.UpdateProblem):
        updates.read(half, pub)


def test_find_picks_the_newest_good_update(tmp_path, signer, monkeypatch):
    pem, pub = signer
    monkeypatch.setattr(updates, "_removable_drives", lambda: [])
    monkeypatch.setattr(updates.Path, "home", lambda: tmp_path / "nohome")
    setup = tmp_path / "s.exe"
    setup.write_bytes(b"MZ" * 500)
    drive = tmp_path / "pendrive"
    drive.mkdir()
    assert updates.find([drive], pub) is None
    make_update.pack(setup, drive, "", VERSION, pem)                  # the same version: not offered
    assert updates.find([drive], pub) is None
    major, minor, *_ = updates.parse(VERSION) + (0, 0)
    make_update.pack(setup, drive, "", f"{major}.{minor + 1}.0", pem)
    make_update.pack(setup, drive, "", f"{major}.{minor + 2}.0", pem)
    (drive / "Valuation Records 99.0.0.vrupdate").write_bytes(b"junk")
    assert updates.find([drive], pub).version == f"{major}.{minor + 2}.0"


def test_the_program_offers_and_starts_an_update(tmp_path, signer, monkeypatch, qapp, key):
    from PySide6.QtWidgets import QMessageBox
    from app import services
    from app.desktop.window import MainWindow
    pem, pub = signer
    monkeypatch.setattr(updates, "public_key", lambda pem=None: pub)
    setup = tmp_path / "s.exe"
    setup.write_bytes(b"MZ" * 500)
    path = make_update.pack(setup, tmp_path, "Stamps per firm.", _newer(), pem)
    win = MainWindow()
    win.unlocked(key)
    win.updater._found(updates.read(path, pub))
    assert win.updater.bar.isVisibleTo(win) and _newer() in win.updater.bar.title.text()
    launched = []
    monkeypatch.setattr(updates, "launch", lambda exe: launched.append(exe))
    monkeypatch.setattr(services, "run_backup", lambda k: [("x", "ok, checked")])
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    win.updater.install(win.updater.bar.update)
    assert launched and launched[0].read_bytes() == setup.read_bytes()
    assert win.prefs.value("update_from") == VERSION and win.quitting_for_update
    # opened again after the update: it says so once
    win.prefs.setValue("update_from", "0.9.0")
    win.updater.welcome_back()
    assert win.flash_label.text().startswith(f"Updated to version {VERSION}. Stamps")
    assert not win.prefs.value("update_from", "")


def test_an_older_update_file_is_not_installed(tmp_path, signer, monkeypatch, qapp, key):
    from PySide6.QtWidgets import QMessageBox
    from app.desktop.window import MainWindow
    pem, pub = signer
    monkeypatch.setattr(updates, "public_key", lambda pem=None: pub)
    setup = tmp_path / "s.exe"
    setup.write_bytes(b"MZ" * 500)
    path = make_update.pack(setup, tmp_path, "", "0.1.0", pem)
    said = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: said.append(a[2]))
    win = MainWindow()
    win.unlocked(key)
    win.updater.open_file(path)
    assert said and "isn't needed" in said[0]
