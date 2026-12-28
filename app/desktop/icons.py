"""Line icons, drawn here rather than taken from an icon pack: one stroke weight, square ends, drawn in
the theme's ink so they follow light and dark mode. Each is drawn on a 24-unit grid."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap

from . import theme


def _dashboard(p: QPainter):
    for x, y, w, h in ((3, 3, 8, 10), (13, 3, 8, 6), (13, 11, 8, 10), (3, 15, 8, 6)):
        p.drawRect(QRectF(x, y, w, h))


def _cases(p: QPainter):                         # a register: a ruled book
    p.drawRect(QRectF(4, 3, 16, 18))
    p.drawLine(QPointF(8, 3), QPointF(8, 21))
    for y in (8, 12, 16):
        p.drawLine(QPointF(11, y), QPointF(17, y))


def _new_case(p: QPainter):                      # a sheet with a plus
    path = QPainterPath(QPointF(14, 3))
    for x, y in ((5, 3), (5, 21), (19, 21), (19, 8), (14, 3), (14, 8), (19, 8)):
        path.lineTo(x, y)
    p.drawPath(path)
    p.drawLine(QPointF(12, 11), QPointF(12, 18))
    p.drawLine(QPointF(8.5, 14.5), QPointF(15.5, 14.5))


def _banks(p: QPainter):                         # a pediment on columns
    path = QPainterPath(QPointF(3, 9))
    path.lineTo(12, 3.5)
    path.lineTo(21, 9)
    path.closeSubpath()
    p.drawPath(path)
    for x in (6, 10, 14, 18):
        p.drawLine(QPointF(x, 11), QPointF(x, 18))
    p.drawLine(QPointF(3, 20.5), QPointF(21, 20.5))


def _formats(p: QPainter):                       # a form layout: label lines and fields
    p.drawRect(QRectF(4, 3, 16, 18))
    p.drawLine(QPointF(7, 7.5), QPointF(12, 7.5))
    p.drawRect(QRectF(7, 10, 10, 3))
    p.drawLine(QPointF(7, 16.5), QPointF(17, 16.5))


def _activity(p: QPainter):                      # a clock
    p.drawEllipse(QRectF(3.5, 3.5, 17, 17))
    p.drawLine(QPointF(12, 7.5), QPointF(12, 12))
    p.drawLine(QPointF(12, 12), QPointF(15.5, 14))


def _settings(p: QPainter):                      # three sliders
    for y, x in ((6, 15), (12, 8), (18, 13)):
        p.drawLine(QPointF(3, y), QPointF(21, y))
        p.setBrush(QColor(p.pen().color()))
        p.drawRect(QRectF(x - 1.5, y - 2.5, 3, 5))
        p.setBrush(Qt.NoBrush)


def _search(p: QPainter):
    p.drawEllipse(QRectF(4, 4, 12, 12))
    p.drawLine(QPointF(14.5, 14.5), QPointF(20, 20))


def _lock(p: QPainter):
    p.drawRect(QRectF(5, 11, 14, 10))
    path = QPainterPath(QPointF(8, 11))
    path.lineTo(8, 8)
    path.arcTo(QRectF(8, 4, 8, 8), 180, -180)
    path.lineTo(16, 11)
    p.drawPath(path)
    p.drawLine(QPointF(12, 15), QPointF(12, 17))


def _theme_auto(p: QPainter):                    # half filled: follows Windows
    p.drawEllipse(QRectF(4, 4, 16, 16))
    path = QPainterPath(QPointF(12, 4))
    path.arcTo(QRectF(4, 4, 16, 16), 90, 180)
    path.closeSubpath()
    p.fillPath(path, p.pen().color())


def _theme_light(p: QPainter):                   # a sun
    p.drawEllipse(QRectF(8, 8, 8, 8))
    for i in range(8):
        a = i * math.pi / 4
        p.drawLine(QPointF(12 + 6.5 * math.cos(a), 12 + 6.5 * math.sin(a)),
                   QPointF(12 + 9 * math.cos(a), 12 + 9 * math.sin(a)))


def _theme_dark(p: QPainter):                    # a crescent
    outer = QPainterPath()
    outer.addEllipse(QRectF(4, 4, 16, 16))
    bite = QPainterPath()
    bite.addEllipse(QRectF(9, 1, 15, 15))
    p.drawPath(outer.subtracted(bite))


def _photo(p: QPainter):
    p.drawRect(QRectF(3, 5, 18, 14))
    path = QPainterPath(QPointF(3, 17))
    path.lineTo(9, 11)
    path.lineTo(13, 15)
    path.lineTo(16, 12)
    path.lineTo(21, 17)
    p.drawPath(path)
    p.drawEllipse(QRectF(14.5, 7.5, 3, 3))


def _report(p: QPainter):                        # a page with text and a stamp
    p.drawRect(QRectF(5, 3, 14, 18))
    for y in (7, 10, 13):
        p.drawLine(QPointF(8, y), QPointF(16, y))
    p.drawEllipse(QRectF(12, 15, 4, 4))


def _arrow(p: QPainter):
    p.drawLine(QPointF(4, 12), QPointF(19, 12))
    p.drawLine(QPointF(14, 7), QPointF(19, 12))
    p.drawLine(QPointF(14, 17), QPointF(19, 12))


def _down(p: QPainter):                          # the mark that a box opens a list
    p.drawLine(QPointF(6, 9.5), QPointF(12, 15.5))
    p.drawLine(QPointF(12, 15.5), QPointF(18, 9.5))


def _tick(p: QPainter):
    p.drawLine(QPointF(5, 12.5), QPointF(10, 17.5))
    p.drawLine(QPointF(10, 17.5), QPointF(19, 7))


def _calendar(p: QPainter):
    p.drawRect(QRectF(3.5, 5.5, 17, 15))
    p.drawLine(QPointF(3.5, 10), QPointF(20.5, 10))
    for x in (8, 16):
        p.drawLine(QPointF(x, 3), QPointF(x, 7))
    for x, y in ((8, 13.5), (12, 13.5), (16, 13.5), (8, 17), (12, 17)):
        p.drawPoint(QPointF(x, y))


DRAW = {"dashboard": _dashboard, "cases": _cases, "new_case": _new_case, "banks": _banks,
        "formats": _formats, "activity": _activity, "settings": _settings, "search": _search,
        "lock": _lock, "theme_auto": _theme_auto, "theme_light": _theme_light, "theme_dark": _theme_dark,
        "photo": _photo, "report": _report, "arrow": _arrow, "down": _down, "calendar": _calendar, "tick": _tick}


def pixmap(name: str, size: int = 18, color: str | None = None, ratio: float = 2.0) -> QPixmap:
    px = int(size * ratio)
    pm = QPixmap(px, px)
    pm.fill(Qt.transparent)
    pm.setDevicePixelRatio(ratio)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(size / 24, size / 24)
    pen = QPen(QColor(color or theme.colors()["ink"]), 1.6)
    pen.setCapStyle(Qt.SquareCap)
    pen.setJoinStyle(Qt.MiterJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    DRAW[name](p)
    p.end()
    return pm


def icon(name: str, size: int = 18, checked_color: str | None = None) -> QIcon:
    """The icon in ink; with checked_color, a second colour for the button's checked state."""
    ic = QIcon()
    c = theme.colors()
    ic.addPixmap(pixmap(name, size, c["ink2"]), QIcon.Normal, QIcon.Off)
    ic.addPixmap(pixmap(name, size, c["ink"]), QIcon.Active, QIcon.Off)
    ic.addPixmap(pixmap(name, size, checked_color or c["ink"]), QIcon.Normal, QIcon.On)
    ic.addPixmap(pixmap(name, size, c["ink3"]), QIcon.Disabled, QIcon.Off)
    return ic
