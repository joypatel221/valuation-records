"""The small Google map under Google location on the property form. It is drawn by the web view that comes with
Windows (WebView2), so nothing large is added to the program; where that is missing, a line says so instead."""

from __future__ import annotations

import os
import shutil
import tempfile
import threading
import time
from pathlib import Path

from PySide6.QtCore import QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QWidget

from .. import maps
from . import theme
from .widgets import button, label

_RUNTIME = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
_state: dict = {"ready": None, "folder": None}


def _runtime_installed() -> bool:
    import winreg
    for root, key in ((winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\WOW6432Node\\" + _RUNTIME),
                      (winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\" + _RUNTIME), (winreg.HKEY_CURRENT_USER, "Software\\" + _RUNTIME)):
        try:
            with winreg.OpenKey(root, key) as k:
                if winreg.QueryValueEx(k, "pv")[0] not in ("", "0.0.0.0"):
                    return True
        except OSError:
            pass
    return False


def can_show() -> bool:
    """Whether this laptop can draw the map. What the map keeps while it runs goes in a folder that is removed
    when the program closes, or the next time it starts."""
    if _state["ready"] is None:
        _state["ready"] = False
        if QGuiApplication.platformName() == "windows" and _runtime_installed():
            for old in Path(tempfile.gettempdir()).glob("valuation-map-*"):
                shutil.rmtree(old, ignore_errors=True)
            _state["folder"] = tempfile.TemporaryDirectory(prefix="valuation-map-", ignore_cleanup_errors=True)
            os.environ["WEBVIEW2_USER_DATA_FOLDER"] = _state["folder"].name
            os.environ["QT_WEBVIEW_PLUGIN"] = "webview2"
            try:
                from PySide6.QtWebView import QtWebView
                QtWebView.initialize()
                _state["ready"] = True
            except (ImportError, RuntimeError):
                pass
    return _state["ready"]


def _web_view(parent: QWidget):
    """The map's window and the widget holding it, or None."""
    if not can_show():
        return None
    from PySide6.QtWebView import QWebView
    view = QWebView()
    return view, QWidget.createWindowContainer(view, parent)


class MapPanel(QFrame):
    found = Signal(str, float, float)            # the text typed, and the coordinates its link led to
    _answer = Signal(int, object)

    def __init__(self):
        super().__init__()
        self.setObjectName("panel")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(1, 1, 1, 1)
        lay.setSpacing(0)
        self.holder = QVBoxLayout()
        lay.addLayout(self.holder)
        row = QHBoxLayout()
        row.setContentsMargins(12, 8, 12, 8)
        self.text = label("", "sub", wrap=True)
        row.addWidget(self.text, 1)
        self.again = button("Try again", "link", self.retry)
        row.addWidget(self.again)
        lay.addLayout(row)
        self.web = None                          # (view, widget), made when first needed
        self.asked: tuple | None = None          # (text, coords) now shown or being looked for
        self.place: maps.Place | None = None
        self.turn = 0                            # answers to anything but the latest question are dropped
        self.due = False                         # to be drawn when next on screen
        self.drawn_at = 0.0
        self.wait = QTimer(self, singleShot=True, timeout=self._look)
        self._answer.connect(self._answered)
        self.hide()

    def ask(self, text: str, coords: tuple[float, float] | None):
        """Show this location. Asking again for the one already shown does nothing."""
        text = (text or "").strip()
        if not coords and len(text) < 6:
            self.clear()
            return
        want = ("" if coords else text, coords)
        if want == self.asked:
            return
        self.asked = want
        self.turn += 1
        self._say("Finding the place…")
        if self.web and not coords:
            self.web[1].hide()                   # not the last place under a new name
        self.show()
        self.wait.start(150 if coords or maps.link_in(text) else 1200)    # a name is still being typed

    def clear(self):
        self.asked = self.place = None
        self.due = False
        self.turn += 1
        self.wait.stop()
        self.hide()
        if self.web:
            self.web[0].loadHtml("")
            self.web[1].hide()

    def retry(self):
        asked, self.asked = self.asked, None
        if asked:
            self.ask(*asked)

    def _look(self):
        turn, (text, coords) = self.turn, self.asked

        def tell(answer):
            try:
                self._answer.emit(turn, answer)
            except RuntimeError:
                pass                             # the form was closed meanwhile

        def work():
            try:
                if coords or not maps.is_short(text):
                    maps.check_online()          # the map is loading already; this only notices that it can't
                else:
                    tell(maps.find(text, coords))
            except (maps.Offline, maps.NotFound) as e:
                tell(e)
        if coords or not maps.is_short(text):
            try:
                self._answered(turn, maps.find(text, coords))
            except maps.NotFound as e:
                self._answered(turn, e)
                return
        threading.Thread(target=work, daemon=True).start()

    def _draw(self):
        """A map loaded out of sight comes out without its pin, so it waits until it can be seen."""
        self.due = not self.isVisible()
        if self.web and self.place and not self.due:
            self.drawn_at = time.monotonic()
            self.web[0].loadHtml(maps.page(self.place))

    def hideEvent(self, e):
        super().hideEvent(e)
        if self.place and time.monotonic() - self.drawn_at < 10:
            self.due = True                      # it may not have finished

    def showEvent(self, e):
        super().showEvent(e)
        if self.due:
            QTimer.singleShot(0, self._draw)

    def _say(self, text: str, again: bool = False):
        self.text.setText(text)
        self.again.setVisible(again)

    def _answered(self, turn: int, answer):
        if turn != self.turn or self.asked is None:
            return
        text = self.asked[0]
        if isinstance(answer, Exception):
            self.place, self.due = None, False
            if self.web:
                self.web[1].hide()
            if isinstance(answer, maps.NotFound):
                self._say("This link doesn't lead to a place on Google Maps. Check it, or type the latitude and longitude.")
            elif maps.is_short(text):
                self._say("This short link couldn't be opened. Check the internet; some connections block these links. "
                          "You can type the latitude and longitude instead; until then those two boxes stay as they were.", again=True)
            else:
                self._say("The map can't be shown without the internet. Everything else works.", again=True)
            return
        self.place = answer
        if self.web is None:
            self.web = _web_view(self)
            if self.web:
                theme.sized(self.web[1], lambda w: w.setFixedHeight(theme.px(230)))
                self.holder.addWidget(self.web[1])
        if self.web:
            self.web[1].show()
            self._draw()
        self._say(("" if self.web else "The map can't be shown on this laptop. Use Open in Google Maps. ")
                  + (f"{answer.coords[0]:.6f}, {answer.coords[1]:.6f}" if answer.coords else
                     "Found by its name only, so check that the pin is on the right place."))
        if answer.coords and text:
            self.found.emit(text, *answer.coords)
