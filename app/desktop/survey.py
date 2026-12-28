"""The lock screen's picture: a town-planning sheet that draws itself, with one plot marked out and measured.

Everything on it is invented and drawn here from lines; it shows nothing from the records."""

from __future__ import annotations

import math
import random
from datetime import datetime

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QApplication, QWidget

from ..config import picture
from . import theme

TILT = math.radians(-13)
BLOCK_W, BLOCK_H, LANE, ROAD = 330, 196, 26, 50           # a block holds two rows of plots, back to back
SUBJECT = QRectF(-62, 0, 124, 98)                          # the plot being valued, in the middle block
GROUND, INK = QColor("#101010"), QColor("#ffffff")


def _turn(u: float, v: float) -> QPointF:
    return QPointF(u * math.cos(TILT) - v * math.sin(TILT), u * math.sin(TILT) + v * math.cos(TILT))


def _ink(strength: float) -> QColor:
    c = QColor(INK)
    c.setAlphaF(max(0.0, min(1.0, strength)))
    return c


class SurveySheet(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumWidth(1)
        self.practice = ""
        self.lines: list[tuple[list[QPointF], float, float, float]] = []   # points, strength, width, when it starts
        self.numbers: list[tuple[QPointF, str]] = []
        self._plan()
        self.done = 1.0
        self.logo = QPixmap(str(picture("logo-white.png")))
        self.anim = QVariantAnimation(self, startValue=0.0, endValue=1.0, duration=1500)
        self.anim.setEasingCurve(QEasingCurve.OutCubic)
        self.anim.valueChanged.connect(self._step)
        self.clock = QTimer(self, interval=5000, timeout=self.update)

    # ---------------------------------------------------------------- the plan, worked out once
    def _plan(self):
        rnd = random.Random(77)
        no = 41
        for col in range(-3, 4):
            for row in range(-4, 5):
                x = col * (BLOCK_W + LANE) + (ROAD - LANE if col > 0 else 0) - BLOCK_W / 2
                y = row * (BLOCK_H + LANE) + (ROAD - LANE if row > 0 else 0) - BLOCK_H / 2
                start = min(0.55, math.hypot(x + BLOCK_W / 2, y + BLOCK_H / 2) / 1900)
                self._line([(x, y), (x + BLOCK_W, y), (x + BLOCK_W, y + BLOCK_H), (x, y + BLOCK_H), (x, y)], .42, 1.3, start)
                self._line([(x, y + BLOCK_H / 2), (x + BLOCK_W, y + BLOCK_H / 2)], .24, 1, start + .08)
                for half in (0, 1):
                    middle = col == 0 and row == 0 and half == 1
                    cuts = [x, *([-62, 62] if middle else []), x + BLOCK_W]
                    if not middle:
                        at = x
                        while (at := at + rnd.randint(44, 88)) < x + BLOCK_W - 40:
                            cuts.insert(-1, at)
                    top = y + half * BLOCK_H / 2
                    for c in cuts[1:-1]:
                        self._line([(c, top), (c, top + BLOCK_H / 2)], .24, 1, start + .12)
                    for a, b in zip(cuts, cuts[1:]):
                        no += 1
                        if not (middle and a == -62):
                            self.numbers.append((_turn((a + b) / 2, top + BLOCK_H / 4), str(no % 260 + 11)))
                            if rnd.random() < .5 and b - a > 54:        # the building standing on it
                                inset = rnd.randint(9, 14)
                                self._line([(a + inset, top + 14), (b - inset, top + 14), (b - inset, top + 34),
                                            (a + inset, top + 34), (a + inset, top + 14)], .13, 1, start + .2)

    def _line(self, pts, strength: float, width: float, start: float):
        self.lines.append(([_turn(*p) for p in pts], strength, width, start))

    # ---------------------------------------------------------------- drawing it
    def play(self):
        self.clock.start()
        if self.isVisible() and QApplication.isEffectEnabled(Qt.UI_AnimateMenu):
            self.anim.stop()
            self.anim.start()
        else:
            self._step(1.0)

    def rest(self):
        self.clock.stop()
        self.anim.stop()
        self.done = 1.0

    def _step(self, v):
        self.done = float(v)
        self.update()

    def _pen(self, p, strength: float, width: float):
        pen = QPen(_ink(strength), width)
        pen.setCosmetic(True)
        p.setPen(pen)

    @staticmethod
    def _part(pts: list[QPointF], t: float) -> QPolygonF:
        """The first part of a line, as far as the pen has got."""
        if t >= 1:
            return QPolygonF(pts)
        lengths = [math.hypot(b.x() - a.x(), b.y() - a.y()) for a, b in zip(pts, pts[1:])]
        left, out = sum(lengths) * t, [pts[0]]
        for a, b, n in zip(pts, pts[1:], lengths):
            if left < n:
                out.append(a + (b - a) * (left / n if n else 0))
                break
            out.append(b)
            left -= n
        return QPolygonF(out)

    def _font(self, size: float, serif: bool = False, weight=QFont.Normal) -> QFont:
        f = QFont(theme.SERIF if serif else theme.ui_font())
        f.setPointSizeF(size * theme.px(100) / 100)
        f.setWeight(weight)
        return f

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h, t = self.width(), self.height(), self.done
        p.fillRect(self.rect(), GROUND)
        block = theme.px(104)                                # the title block along the bottom
        scale = max(w / 760, (h - block) / 760, 0.6)
        p.save()
        p.setClipRect(0, 0, w, h - block)
        p.translate(w * .5, (h - block) * .47)
        p.scale(scale, scale)
        for pts, strength, width, start in self.lines:
            part = (t - start) / .4
            if part > 0:
                self._pen(p, strength, width)
                p.drawPolyline(self._part(pts, part))
        self._river(p, t)
        late = max(0.0, min(1.0, (t - .72) / .28))
        if late:
            f = QFont(theme.ui_font())
            f.setPixelSize(11)
            p.setFont(f)
            p.setPen(_ink(.34 * late))
            for at, text in self.numbers:
                if not self._wet(at):
                    p.drawText(QRectF(at.x() - 20, at.y() - 1, 40, 16), Qt.AlignCenter, text)
        self._subject(p, max(0.0, min(1.0, (t - .55) / .45)))
        p.restore()
        self._north(p, w, late)
        self._title_block(p, w, h, block)
        p.end()

    # a river across one corner, over the plots
    @staticmethod
    def _bank(offset: float) -> QPainterPath:
        path = QPainterPath(QPointF(-620, 150 + offset))
        path.cubicTo(-380, 130 + offset, -330, 330 + offset, -130, 330 + offset)
        path.cubicTo(60, 330 + offset, 90, 470 + offset, 420, 480 + offset)
        return path

    def _wet(self, at: QPointF) -> bool:
        return self._water().contains(at)

    def _water(self) -> QPainterPath:
        if not hasattr(self, "_water_path"):
            far = self._bank(112)
            path = self._bank(-14)
            path.connectPath(far.toReversed())
            path.closeSubpath()
            self._water_path = path
        return self._water_path

    def _river(self, p, t: float):
        p.setPen(Qt.NoPen)
        p.setBrush(GROUND)
        p.drawPath(self._water())
        p.setBrush(Qt.NoBrush)
        for offset, strength in ((0, .55), (18, .1), (36, .1), (56, .1), (76, .1), (98, .55)):
            self._pen(p, strength * min(1.0, t * 1.6), 1.4 if strength > .2 else 1)
            p.drawPath(self._bank(offset))

    def _subject(self, p, t: float):
        """The plot in question: filled in, its building hatched, its sides measured."""
        if not t:
            return
        p.save()
        p.rotate(math.degrees(TILT))
        s = SUBJECT
        p.fillRect(s, _ink(t))
        dark = QColor(GROUND)
        dark.setAlphaF(t)
        house = QRectF(s.x() + 26, s.y() + 18, 72, 44)
        p.setPen(QPen(dark, 1.6))
        p.drawRect(house)
        p.save()
        p.setClipRect(house)
        p.setPen(QPen(dark, .8))
        for i in range(-50, 80, 7):
            p.drawLine(QPointF(house.x() + i, house.bottom()), QPointF(house.x() + i + 44, house.top()))
        p.restore()
        f = QFont(theme.SERIF)
        f.setPixelSize(15)
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        p.drawText(QRectF(s.x(), house.bottom() + 5, s.width(), 24), Qt.AlignCenter, "F.P. 77")
        self._pen(p, .9 * t, 1.2)
        f = QFont(theme.ui_font())
        f.setPixelSize(12)
        p.setFont(f)
        y, x = s.bottom() + 13, s.right() + 13
        grow_w, grow_h = s.width() / 2 * t, s.height() / 2 * t
        p.drawLine(QPointF(-grow_w, y), QPointF(grow_w, y))
        p.drawLine(QPointF(x, s.center().y() - grow_h), QPointF(x, s.center().y() + grow_h))
        for end in (-grow_w, grow_w):
            p.drawLine(QPointF(end - 4, y + 4), QPointF(end + 4, y - 4))
        for end in (-grow_h, grow_h):
            p.drawLine(QPointF(x - 4, s.center().y() + end + 4), QPointF(x + 4, s.center().y() + end - 4))
        for at, turn, text in ((QPointF(0, y), 0, "18.40 m"), (QPointF(x, s.center().y()), -90, "14.60 m")):
            p.save()
            p.translate(at)
            p.rotate(turn)
            p.fillRect(QRectF(-26, -8, 52, 16), GROUND)
            p.drawText(QRectF(-30, -9, 60, 18), Qt.AlignCenter, text)
            p.restore()
        p.restore()

    def _north(self, p, w: int, t: float):
        if not t:
            return
        r, box = theme.px(17), theme.px(92)                  # in a box of its own, clear of the plots
        p.save()
        p.setOpacity(t)
        p.fillRect(w - box, 0, box, box, GROUND)
        p.setPen(QPen(_ink(.55), 1))
        p.drawPolyline(QPolygonF([QPointF(w - box, 0), QPointF(w - box, box), QPointF(w, box)]))
        p.translate(w - box / 2, box * .6)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(_ink(.8 * t), 1.2))
        p.drawEllipse(QPointF(0, 0), r, r)
        p.setBrush(_ink(t))
        p.drawPolygon(QPolygonF([QPointF(0, -r * 1.25), QPointF(r * .42, r * .6), QPointF(0, r * .25)]))
        p.setBrush(GROUND)
        p.drawPolygon(QPolygonF([QPointF(0, -r * 1.25), QPointF(-r * .42, r * .6), QPointF(0, r * .25)]))
        p.setFont(self._font(9, True, QFont.DemiBold))
        p.drawText(QRectF(-r, -r * 2.35, 2 * r, r), Qt.AlignCenter, "N")
        p.restore()

    def _title_block(self, p, w: int, h: int, block: int):
        """As on a drawing sheet: whose it is, the day and the time."""
        top, edge, gap = h - block, theme.px(28), theme.px(18)
        p.fillRect(0, top, w, block, GROUND)
        p.setPen(QPen(_ink(.55), 1))
        p.drawLine(0, top, w, top)
        now = datetime.now()
        day = f"{now.day} {now:%B %Y}"
        x = w
        cells = [("TIME", f"{now:%I:%M %p}".lstrip("0")), (now.strftime("%A").upper(), day)]
        big, small = self._font(14, True, QFont.DemiBold), self._font(8, False, QFont.DemiBold)
        for head, text in cells:
            p.setFont(big)
            width = p.fontMetrics().horizontalAdvance(text) + 2 * gap
            if x - width < w * .42:                          # a narrow window keeps the name instead
                break
            x -= width
            p.setPen(QPen(_ink(.55), 1))
            p.drawLine(x, top, x, h)
            p.setPen(_ink(.62))
            p.setFont(small)
            p.drawText(QRectF(x + gap, top + block * .24, width, block * .22), Qt.AlignLeft | Qt.AlignVCenter, head)
            p.setPen(_ink(1))
            p.setFont(big)
            p.drawText(QRectF(x + gap, top + block * .46, width, block * .34), Qt.AlignLeft | Qt.AlignVCenter, text)
        left = edge
        if not self.logo.isNull():
            size = theme.px(46)
            ratio = self.devicePixelRatioF()
            logo = self.logo.scaledToHeight(int(size * ratio), Qt.SmoothTransformation)
            logo.setDevicePixelRatio(ratio)
            p.drawPixmap(QPointF(left, top + (block - size) / 2), logo)
            left += int(logo.width() / ratio) + theme.px(14)
        p.setFont(self._font(14, True, QFont.DemiBold))
        name = p.fontMetrics().elidedText(self.practice or "Valuation Records", Qt.ElideRight, x - left - gap)
        p.setPen(_ink(1))
        p.drawText(QRectF(left, top, x - left, block), Qt.AlignLeft | Qt.AlignVCenter, name)
