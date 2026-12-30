# PyInstaller recipe for the Windows program. Build with:  packaging\build.ps1
from pathlib import Path

import PySide6
from PyInstaller.utils.hooks import collect_data_files

ROOT = Path(SPECPATH).parent

PICTURES = ("logo-black.png", "logo-white.png", "app.ico")       # brand/ holds the practice's own, if it has any
ICON = ROOT / "brand" / "app.ico"
ICON = ICON if ICON.exists() else ROOT / "app" / "static" / "app.ico"

a = Analysis(
    [str(ROOT / "packaging" / "launcher.py")],
    pathex=[str(ROOT)],
    datas=[*[(str(ROOT / d / n), d) for d in ("app/static", "brand") for n in PICTURES if (ROOT / d / n).exists()],
           (str(ROOT / "app" / "update_key.pub"), "app"),        # checks update files
           (str(Path(PySide6.__file__).parent / "plugins" / "webview" / "qtwebview_webview2.dll"), "PySide6/plugins/webview"),
           *collect_data_files("docx")],          # python-docx's blank document, for starting templates
    hiddenimports=["PySide6.QtWebView", "sqlalchemy.dialects.sqlite", "win32com.client", "pythoncom", "pywintypes"],
    excludes=["fastapi", "uvicorn", "starlette", "jinja2", "tkinter", "pytest", "httpx",
              "PySide6.QtWebEngineCore", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.Qt3DCore"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Valuation Records", console=False,
          icon=str(ICON), version=None)
coll = COLLECT(exe, a.binaries, a.datas, name="Valuation Records")
