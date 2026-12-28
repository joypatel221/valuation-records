"""Putting a backup back: undoable, all or nothing, and never from a bad backup."""

import json
import os
import shutil

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

from app import backup, restore, services, storage, vault  # noqa: E402
from app.config import BACKUP_DIR, DATA_DIR, DB_PATH, FILES_DIR, VAULT_PATH  # noqa: E402
from app.db import Case, Document, SessionLocal, engine, get_settings, set_setting  # noqa: E402
from app.services import Problem  # noqa: E402

from .conftest import FLAT, PASSWORD, _reset  # noqa: E402
from .photo_helpers import jpeg  # noqa: E402
from .test_desktop import _case, key, no_background_backup, qapp  # noqa: E402,F401


@pytest.fixture(autouse=True)
def only_here(monkeypatch):
    monkeypatch.setattr(restore, "places", lambda extra: list(extra))       # not this computer's real folders


def _document(cid, key, tmp_path, name="deed.jpg"):
    f = tmp_path / name
    f.write_bytes(jpeg(400, 300))
    with SessionLocal() as db:
        return services.add_document(db, db.get(Case, cid), f, "Sale deed", key).stored_name


def _cases():
    with SessionLocal() as db:
        return db.query(Case).count()


def _restore(folder, current, secret=""):
    return restore.put_back(restore.prepare(folder, restore.open_with(folder, current, secret)), current)


def test_restore_and_then_undo_it(key, tmp_path):
    cid = _case(FLAT)
    stored = _document(cid, key, tmp_path)
    old = backup.make_backup(key, BACKUP_DIR)
    _case(FLAT)
    with SessionLocal() as db:
        services.delete_document(db, db.query(Document).one())               # its file goes too
        set_setting(db, "extra_backup_dirs", str(tmp_path / "pen"))
        db.commit()
    assert _cases() == 2 and not (FILES_DIR / stored).exists()
    before = _restore(old, key)
    assert _cases() == 1
    assert storage.load(stored, key).startswith(b"\xff\xd8\xff")
    with SessionLocal() as db:
        assert get_settings(db)["extra_backup_dirs"] == str(tmp_path / "pen")  # still backed up to his pen drive
    assert services.unlock(PASSWORD) == key and not restore.ASIDE.exists()
    _restore(before, key)
    assert _cases() == 2


def test_password_changed_since_the_backup_stays_the_new_one(key):
    _case(FLAT)
    old = backup.make_backup(key, BACKUP_DIR)
    services.change_password(key, PASSWORD, "a newer password")
    _restore(old, key)                                                       # not asked for the old one
    assert services.unlock("a newer password") == key


def _pen_drive(key, tmp_path):
    pen = tmp_path / "pen" / "ValuationBackups"
    return backup.make_backup(key, pen)


def test_backup_on_a_new_laptop(key, tmp_path):
    stored = _document(_case(FLAT), key, tmp_path)
    folder = _pen_drive(key, tmp_path)
    _reset()                                                                 # the new laptop: nothing set up
    assert _cases() == 0 and not vault.exists()
    assert [f.folder for f in restore.look_in(tmp_path / "pen")] == [folder]    # one folder above is enough
    assert [f.folder for f in restore.look_in(folder)] == [folder]
    assert restore.open_with(folder, None, "") is None
    with pytest.raises(Problem, match="isn't the password"):
        restore.open_with(folder, None, "wrong password")
    _restore(folder, None, PASSWORD)
    assert _cases() == 1 and services.unlock(PASSWORD) == key
    assert storage.load(stored, key).startswith(b"\xff\xd8\xff")


def test_backup_of_another_laptop_over_records_already_here(key, tmp_path):
    _case(FLAT)
    folder = _pen_drive(key, tmp_path)
    _reset()
    services._failures.clear()
    here, _ = services.setup("New", "V", 1, "another password", "another password")
    assert restore.open_with(folder, here, "") is None                       # asks for that backup's password
    before = _restore(folder, here, PASSWORD)
    assert _cases() == 1 and vault.unlock(PASSWORD) == key and vault.unlock("another password") is None
    _restore(before, key, "another password")
    assert _cases() == 0 and vault.unlock("another password") == here


def test_bad_backups_change_nothing(key, tmp_path):
    cid = _case(FLAT)
    stored = _document(cid, key, tmp_path)
    folder = _pen_drive(key, tmp_path)
    _case(FLAT)
    db_file = folder / "database.enc"
    good = db_file.read_bytes()
    db_file.write_bytes(good[:-50])
    with pytest.raises(Problem):
        _restore(folder, key, PASSWORD)
    db_file.write_bytes(good)
    m = json.loads((folder / "manifest.json").read_text())
    (folder / "manifest.json").write_text(json.dumps({**m, "version": "99.0.0"}))
    with pytest.raises(Problem, match="newer version"):
        restore.prepare(folder, key)
    (folder / "manifest.json").write_text(json.dumps({k: v for k, v in m.items() if k != "version"}))   # an older backup
    # a document damaged on the drive: taken from here while it is here, else named as lost
    (folder.parent / "files" / stored).write_bytes(b"damaged")
    assert restore.prepare(folder, key).lost == []
    (FILES_DIR / stored).unlink()
    assert restore.prepare(folder, key).lost == ["deed.jpg"]
    restore.discard()
    assert _cases() == 2 and not restore.ASIDE.exists()


def test_failure_half_way_puts_everything_back(key, tmp_path, monkeypatch):
    _case(FLAT)
    folder = _pen_drive(key, tmp_path)
    _reset()
    services._failures.clear()
    here, _ = services.setup("New", "V", 1, "another password", "another password")
    _case_count = _cases()
    ready = restore.prepare(folder, restore.open_with(folder, here, PASSWORD))
    real = os.replace

    def refuse(a, b):
        if str(b) == str(VAULT_PATH):
            raise PermissionError("in use")
        return real(a, b)
    monkeypatch.setattr(restore.os, "replace", refuse)
    with pytest.raises(Problem, match="records are as they were"):
        restore.put_back(ready, here)
    assert _cases() == _case_count and vault.unlock("another password") == here


def test_nothing_changes_when_todays_records_cant_be_backed_up(key, monkeypatch):
    _case(FLAT)
    folder = backup.make_backup(key, BACKUP_DIR)
    _case(FLAT)
    ready = restore.prepare(folder, key)

    def full(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(restore.backup, "make_backup", full)
    with pytest.raises(Problem, match="nothing was changed"):
        restore.put_back(ready, key)
    assert _cases() == 2


def test_oldest_backup_survives_the_one_made_before_restoring(key):
    """Keeping only the last 14 may clear away the very backup being restored: it is copied aside first."""
    from datetime import datetime, timedelta
    _case(FLAT)
    made = [backup.make_backup(key, BACKUP_DIR, when=datetime(2026, 3, 1) + timedelta(days=i)) for i in range(14)]
    _case(FLAT)
    _restore(made[0], key)
    assert not made[0].exists() and _cases() == 1


def test_damaged_records_are_set_aside_not_deleted(key):
    _case(FLAT)
    folder = backup.make_backup(key, BACKUP_DIR)
    assert not restore.damaged()
    engine.dispose()
    for s in ("-wal", "-shm"):
        DB_PATH.with_name(DB_PATH.name + s).unlink(missing_ok=True)
    DB_PATH.write_bytes(b"not a database at all" * 500)
    assert restore.damaged()
    aside = restore.set_aside()
    try:
        assert (aside / DB_PATH.name).read_bytes().startswith(b"not a database") and (aside / "vault.json").exists()
        assert not vault.exists() and not restore.damaged()
        from app.db import init_db
        init_db()
        _restore(folder, None, PASSWORD)
        assert _cases() == 1 and services.unlock(PASSWORD) == key
    finally:
        shutil.rmtree(aside, ignore_errors=True)
    assert not list(DATA_DIR.glob("damaged-*"))


# ---------------------------------------------------------------- the windows

def _wait(qapp, d):
    while d.worker is not None:
        d.worker.wait(50)
        qapp.processEvents()


def _press(monkeypatch, text):
    """Answer the question box by pressing the button with this text; returns what was asked."""
    from app.desktop import restore_dialog
    asked = []

    def ex(box):
        asked.append(box.text())
        box._pressed = next(b for b in box.buttons() if b.text() == text)
    monkeypatch.setattr(restore_dialog.QMessageBox, "exec", ex)
    monkeypatch.setattr(restore_dialog.QMessageBox, "clickedButton", lambda box: box._pressed)
    return asked


def test_restoring_from_settings(qapp, key, monkeypatch):
    from app.desktop import restore_dialog
    from app.desktop.window import MainWindow
    cid = _case(FLAT)
    backup.make_backup(key, BACKUP_DIR)
    _case(FLAT)
    w = MainWindow()
    w.unlocked(key)
    w.go("case", case_id=cid + 1)
    w.go("settings")
    d = restore_dialog.RestoreDialog(w, key)
    assert d.table.rowCount() == 1 and d.table.item(0, 2).text() == "This laptop" and d.secret.isHidden()
    asked = _press(monkeypatch, "Cancel")
    d.start()
    _wait(qapp, d)
    assert "has 1 case and 0 documents" in asked[0] and "now have 2 cases" in asked[0]
    assert _cases() == 2 and d.key is None and not restore.ASIDE.exists()
    _press(monkeypatch, "Restore")
    d.start()
    _wait(qapp, d)
    assert d.key == key and _cases() == 1
    w.restored(d.key, d.said())
    assert w.current == "dashboard" and "1 case" in w.flash_label.text()
    w.close()


def test_restoring_on_first_run(qapp, key, tmp_path, monkeypatch):
    from app.desktop import restore_dialog
    from app.desktop.lock import FirstRunWizard
    from app.desktop.window import MainWindow
    _case(FLAT)
    folder = _pen_drive(key, tmp_path)
    _reset()
    w = MainWindow()
    w.lock_screen._wizard_open = True                     # it opens by itself, and would wait for a click
    assert not w.lock_screen.restore_btn.isHidden()
    wiz = FirstRunWizard(w.lock_screen)
    wiz.show()
    assert wiz.button(FirstRunWizard.CustomButton1).isVisible()
    wiz.close()
    d = restore_dialog.RestoreDialog(w, None)
    assert not d.go.isEnabled() and "No backups found" in d.message.text()
    monkeypatch.setattr(restore_dialog.QFileDialog, "getExistingDirectory", lambda *a: str(folder.parent.parent))
    d.pick()
    assert d.table.rowCount() == 1 and not d.secret.isHidden()
    _press(monkeypatch, "Restore")
    d.start()
    _wait(qapp, d)
    assert "Enter this backup's password" in d.message.text()
    d.secret.setText("not it at all")
    d.start()
    _wait(qapp, d)
    assert "isn't the password" in d.message.text()
    d.secret.setText(PASSWORD)
    d.start()
    _wait(qapp, d)
    assert d.key == key
    w.restored(d.key, d.said())
    assert w.current == "dashboard" and _cases() == 1
    w.close()
