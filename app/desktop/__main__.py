"""Start the program: python -m app.desktop (the installed Valuation Records.exe runs this).

Only one copy runs at a time: opening it again (or double-clicking an update file) brings the open
window forward instead, and hands it the update file."""

import sys
from pathlib import Path

from PySide6.QtCore import QSettings
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

SERVER = "ValuationRecords-one-copy"
APP_MODEL = "ValuationRecords.Desktop"        # the same as the Start-menu shortcut's, for the taskbar


def _update_arg(argv: list[str]) -> str:
    return next((a for a in argv[1:] if a.lower().endswith(".vrupdate")), "")


def _hand_to_open_copy(arg: str) -> bool:
    sock = QLocalSocket()
    sock.connectToServer(SERVER)
    if not sock.waitForConnected(500):
        return False
    sock.write((arg or "show").encode("utf-8"))
    sock.waitForBytesWritten(1000)
    sock.disconnectFromServer()
    return True


def _records_ok() -> bool:
    """Before opening: if the records file is damaged, offer to go on from a backup. False closes the program."""
    from PySide6.QtWidgets import QMessageBox

    from .. import restore
    if not restore.damaged():
        return True
    if QMessageBox.question(None, "Valuation Records",
                            "The file holding your records is damaged and can't be opened.\n\nYou can go on from your "
                            "last backup. The damaged file is kept in a folder of its own, not deleted.\n\n"
                            "Restore from a backup now?") != QMessageBox.Yes:
        return False
    restore.set_aside()
    from . import lock
    lock.offer_restore = True
    return True


def main() -> int:
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_MODEL)
    app = QApplication(sys.argv)
    app.setApplicationName("Valuation Records")
    app.setOrganizationName("Valuation Records")
    arg = _update_arg(sys.argv)
    if _hand_to_open_copy(arg):
        return 0
    from . import theme
    prefs = QSettings("Valuation Records", "Valuation Records")
    theme.apply(app, prefs.value("theme", "auto"), str(prefs.value("text_size", theme.DEFAULT_TEXT)))
    if not _records_ok():
        return 1
    from .window import MainWindow
    win = MainWindow()

    server = QLocalServer()
    QLocalServer.removeServer(SERVER)
    server.listen(SERVER)

    def incoming():
        conn = server.nextPendingConnection()
        if conn is None:
            return
        conn.waitForReadyRead(1000)
        msg = bytes(conn.readAll()).decode("utf-8", "replace")
        conn.close()
        if msg.lower().endswith(".vrupdate"):
            win.open_update_file(Path(msg))
        else:
            win.showNormal()
            win.raise_()
            win.activateWindow()

    server.newConnection.connect(incoming)
    if arg:
        win.open_update_file(Path(arg))
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
