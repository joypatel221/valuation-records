"""The drawings the screens are headed with, in the manner of the lock screen's survey sheet: a dark band with
the plan behind each heading, the dashboard's plan of the real cases, a sketch of a case's own plot, and the
survey line showing how far a case has got. Each draws itself in once, when its screen is opened."""

from __future__ import annotations

import math
import random
import re

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

from . import icons, theme
from .survey import GROUND, SUBJECT, TILT, ink, part_of, plan, turn


def moving() -> bool:
    """Whether Windows is set to show animations."""
    return QApplication.isEffectEnabled(Qt.UI_AnimateMenu)


def text_font(size: float, serif: bool = False, bold: bool = False) -> QFont:
    f = QFont(theme.SERIF if serif else theme.ui_font())
    f.setPixelSize(theme.px(size))
    f.setWeight(QFont.DemiBold if bold else QFont.Normal)
    return f


def _line(p: QPainter, strength: float, width: float = 1, style=Qt.SolidLine):
    pen = QPen(ink(strength), width, style)
    pen.setCosmetic(True)
    p.setPen(pen)


def hatch(p: QPainter, r: QRectF, color: QColor, gap: float = 6):
    p.save()
    p.setClipRect(r, Qt.IntersectClip)
    p.setPen(QPen(color, 1))
    x = r.left() - r.height()
    while x < r.right():
        p.drawLine(QPointF(x, r.bottom()), QPointF(x + r.height(), r.top()))
        x += gap
    p.restore()


class Drawn(QWidget):
    """A drawing that draws itself: done goes from 0 to 1."""
    TIME = 800

    def __init__(self):
        super().__init__()
        self.done = 1.0
        self.anim = QVariantAnimation(self, startValue=0.0, endValue=1.0, duration=self.TIME)
        self.anim.setEasingCurve(QEasingCurve.OutCubic)
        self.anim.valueChanged.connect(self._step)

    def play(self):
        self.anim.stop()
        if self.isVisible() and moving():
            self.anim.start()
        else:
            self._step(1.0)

    def _step(self, v):
        self.done = float(v)
        self.update()

    def hideEvent(self, e):
        super().hideEvent(e)
        self.anim.stop()
        self.done = 1.0

    def late(self, start: float) -> float:
        """How far a part that begins at `start` has got."""
        return max(0.0, min(1.0, (self.done - start) / (1 - start)))


class Band(Drawn):
    """The dark heading of a screen. With a mark (a name in icons.py) the plan runs behind it, and the plot
    marked out on it carries that screen's icon."""
    TIME = 700

    def __init__(self, mark: str = ""):
        super().__init__()
        self.setObjectName("band")
        self.mark = mark
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(40, 18, 40, 20)
        self.lay.setSpacing(12)
        self._kept: tuple | None = None         # the finished picture, so typing and scrolling don't redraw it

    def paintEvent(self, _e):
        p = QPainter(self)
        if not self.mark:
            p.fillRect(self.rect(), GROUND)
        elif self.done < 1:
            self._draw(p)
        else:
            ratio = self.devicePixelRatioF()
            want = (self.width(), self.height(), ratio, theme.px(100), self.mark)
            if self._kept is None or self._kept[0] != want:
                pix = QPixmap(round(self.width() * ratio), round(self.height() * ratio))
                pix.setDevicePixelRatio(ratio)
                q = QPainter(pix)
                self._draw(q)
                q.end()
                self._kept = (want, pix)
            p.drawPixmap(0, 0, self._kept[1])
        if theme.colors() is theme.DARK:
            p.fillRect(0, self.height() - 1, self.width(), 1, ink(.2))
        p.end()

    def _draw(self, p: QPainter):
        w, h = self.width(), self.height()
        p.fillRect(0, 0, w, h, GROUND)
        p.setRenderHint(QPainter.Antialiasing)
        scale = h * .6 / SUBJECT.height()
        middle = QPointF(w * .64, h * .5) - turn(SUBJECT.center().x(), SUBJECT.center().y()) * scale
        p.save()
        p.translate(middle)
        p.scale(scale, scale)
        seen = QRectF(-middle.x() / scale, -middle.y() / scale, w / scale, h / scale)
        lines, numbers = plan()
        for pts, strength, width, start in lines:
            if not QPolygonF(pts).boundingRect().adjusted(-1, -1, 1, 1).intersects(seen):
                continue
            t = (self.done - start) / .4
            if t > 0:
                _line(p, strength * .8, width)
                p.drawPolyline(part_of(pts, t))
        t = self.late(.45)
        f = QFont(theme.ui_font())
        f.setPixelSize(12)
        p.setFont(f)
        p.setPen(ink(.3 * t))
        for at, text in numbers:
            if seen.contains(at):
                p.drawText(QRectF(at.x() - 20, at.y() - 1, 40, 16), Qt.AlignCenter, text)
        p.rotate(math.degrees(TILT))
        p.fillRect(SUBJECT, ink(t))
        size = 52
        pix = icons.pixmap(self.mark, 104, GROUND.name())
        p.setOpacity(t)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.drawPixmap(QRectF(SUBJECT.center().x() - size / 2, SUBJECT.center().y() - size / 2, size, size), pix,
                     QRectF(pix.rect()))
        p.restore()
        for a, b, x, wide in ((1.0, 0.0, w * .3, w * .2), (0.0, .75, w * .78, w * .22)):    # clear behind the words
            fade = QLinearGradient(x, 0, x + wide, 0)
            for stop, alpha in ((0, a), (1, b)):
                c = QColor(GROUND)
                c.setAlphaF(alpha)
                fade.setColorAt(stop, c)
            p.fillRect(QRectF(x, 0, wide, h), fade)
        p.fillRect(QRectF(0, 0, w * .3 + 1, h), GROUND)


class CasePlan(Drawn):
    """The dashboard's plan: every plot numbered on it is one of the cases. Filled in, it has work to do;
    hatched, its fee is still to come; in outline, it is finished. Clicking a plot opens its case."""
    TIME = 1100
    opened = Signal(int)

    def __init__(self):
        super().__init__()
        self.setMouseTracking(True)
        self.cases: list[dict] = []             # id, ref, kind (open, unpaid, done), lines (what to say about it)
        self.over: dict | None = None
        self.plots: list[QRectF] = []
        self.setAccessibleName("Plan of your cases. The same cases are in the lists below and under Cases.")

    def set_cases(self, cases: list[dict]):
        self.cases = cases
        self.over = None
        self._place()
        self.update()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._place()

    def _place(self):
        """Lay out the plots for this size, and give the ones nearest the middle to the cases, in order."""
        w, h = self.width(), self.height()
        self.plots, self.given = [], []
        if w < 50 or h < 50:
            return
        rnd = random.Random(12)
        row, lane, road = theme.px(46), theme.px(16), theme.px(30)
        reach = math.hypot(w, h) / 2 + theme.px(80)
        v = -row - (2 * row + lane) * math.ceil(reach / (2 * row + lane))
        while v < reach:
            for half in (0, 1):
                u = -theme.px(170) - (theme.px(340) + road) * math.ceil(reach / (theme.px(340) + road))
                while u < reach:
                    end = u + theme.px(340)
                    at = u
                    while at < end - 1:
                        wide = theme.px(rnd.randint(64, 96))
                        if end - at - wide < theme.px(60):
                            wide = end - at
                        self.plots.append(QRectF(at, v + half * row, wide, row))
                        at += wide
                    u = end + road
            v += 2 * row + lane
        inside = QRectF(w * .1, 2, w * .9 - 2, h - 4)
        whole = [r for r in self.plots if all(inside.contains(self._at(c)) for c in
                                              (r.topLeft(), r.topRight(), r.bottomLeft(), r.bottomRight()))]
        whole.sort(key=lambda r: math.hypot(r.center().x(), r.center().y() * 1.6))
        self.given = list(zip(whole, self.cases))

    def _at(self, c: QPointF) -> QPointF:
        return turn(c.x(), c.y()) + QPointF(self.width() * .55, self.height() * .5)

    def _under(self, pos: QPointF) -> dict | None:
        q = pos - QPointF(self.width() * .55, self.height() * .5)
        at = QPointF(q.x() * math.cos(TILT) + q.y() * math.sin(TILT), -q.x() * math.sin(TILT) + q.y() * math.cos(TILT))
        return next((c for r, c in getattr(self, "given", []) if r.contains(at)), None)

    def mouseMoveEvent(self, e):
        now = self._under(e.position())
        if now is not self.over:
            self.over = now
            self.setCursor(Qt.PointingHandCursor if now else Qt.ArrowCursor)
            self.update()

    def leaveEvent(self, _e):
        self.over = None
        self.update()

    def mousePressEvent(self, e):
        c = self._under(e.position())
        if c and e.button() == Qt.LeftButton:
            self.opened.emit(c["id"])

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        p.save()
        p.translate(w * .55, h * .5)
        p.rotate(math.degrees(TILT))
        far = math.hypot(w, h) / 2
        _line(p, .22)
        for r in self.plots:
            t = min(1.0, (self.done - .5 * min(1, math.hypot(r.center().x(), r.center().y()) / far)) / .4)
            if t > 0:
                p.drawPolyline(part_of([r.topLeft(), r.topRight(), r.bottomRight(), r.bottomLeft(), r.topLeft()], t))
        f = text_font(14, serif=True, bold=True)
        for i, (r, c) in enumerate(self.given):
            t = self.late(min(.8, .35 + i * .015))
            if not t:
                continue
            if c["kind"] == "open":
                p.fillRect(r.adjusted(1, 1, -1, -1), ink(t))
                p.setPen(GROUND)
            else:
                if c["kind"] == "unpaid":
                    hatch(p, r, ink(.5 * t), theme.px(7))
                _line(p, (.9 if c["kind"] == "unpaid" else .5) * t, 1.3)
                p.drawRect(r)
                p.setPen(ink((1 if c["kind"] == "unpaid" else .72) * t))
            p.setFont(f)
            text = str(c["ref"])
            if c["kind"] == "unpaid":
                wide = p.fontMetrics().horizontalAdvance(text) + theme.px(10)
                p.fillRect(QRectF(r.center().x() - wide / 2, r.center().y() - theme.px(10), wide, theme.px(20)), GROUND)
            p.drawText(r, Qt.AlignCenter, text)
            if c is self.over:
                p.setPen(QPen(ink(1), 3))
                p.drawRect(r.adjusted(-3, -3, 3, 3))
        p.restore()
        fade = QLinearGradient(0, 0, w * .16, 0)
        clear = QColor(GROUND)
        clear.setAlphaF(0)
        fade.setColorAt(0, GROUND)
        fade.setColorAt(1, clear)
        p.fillRect(QRectF(0, 0, w * .16, h), fade)
        if self.over:
            self._note(p, next(r for r, c in self.given if c is self.over), self.over["lines"])
        p.end()

    def _note(self, p: QPainter, r: QRectF, lines: list[str]):
        """What the plot is, written in a box with a line to it, as notes are on a drawing."""
        fonts = [text_font(14, True, True)] + [text_font(13)] * (len(lines) - 1)
        pad, step = theme.px(12), theme.px(21)
        room = min(self.width() - 8, theme.px(380))
        wide = 0
        for f, s in zip(fonts, lines):
            p.setFont(f)
            wide = max(wide, p.fontMetrics().horizontalAdvance(s))
        wide = min(room, wide + 2 * pad + 2)
        high = step * len(lines) + 2 * pad
        at = self._at(r.center())
        right = at.x() < self.width() * .5
        x = at.x() + theme.px(76) if right else at.x() - theme.px(76) - wide
        x = max(4, min(self.width() - wide - 4, x))
        y = max(4, min(self.height() - high - 4, at.y() - high / 2))
        box = QRectF(x, y, wide, high)
        p.setPen(QPen(ink(1), 1.5))
        p.drawLine(at, QPointF(box.left() if right else box.right(), box.center().y()))
        p.setBrush(GROUND)
        p.drawRect(box)
        p.setPen(ink(1))
        for i, (f, s) in enumerate(zip(fonts, lines)):
            p.setFont(f)
            p.drawText(QRectF(x + pad, y + pad + i * step, wide - 2 * pad, step), Qt.AlignVCenter | Qt.AlignLeft,
                       p.fontMetrics().elidedText(s, Qt.ElideRight, int(wide - 2 * pad)))


SIDES = ("north", "east", "south", "west")


class PlotSketch(Drawn):
    """A sketch of one property from what is typed on its form: its number, its neighbours on the four sides
    (a road is drawn as one), and its area. It is a key to the case, not a measured drawing, and says so."""
    TIME = 900

    def __init__(self, ground: bool = False):
        super().__init__()
        self.ground = ground                    # paints its own dark sheet; otherwise it lies on a band
        self.kind = "none"                      # none, plot, unit, sheds or new
        self.name, self.caption = "", ""
        self.sides = dict.fromkeys(SIDES, "")

    def set_property(self, data: dict, result: dict):
        self.sides = {s: str(data.get(f"{s}_doc") or data.get(f"{s}_site") or "").strip() for s in SIDES}
        unit, area_unit = str(data.get("unit_no") or ""), data.get("area_unit") or ""
        composite = result.get("method") == "Composite"
        area = data.get("area_doc") if composite else data.get("land_area_doc") or data.get("area_doc")
        if composite:
            self.name = re.sub(r"^\D*?no\.?\s*-?\s*", "", unit, flags=re.I).strip() or str(data.get("property_type") or "")
        else:
            found = re.search(r"\d[\w/+-]*", str(data.get("fp_no") or ""))
            self.name = f"F.P. {found[0]}" if found else str(data.get("property_type") or "")
        known = any(self.sides.values()) or self.name or area
        self.kind = "none" if not known else "unit" if composite else "sheds" if result.get("industrial") else "plot"
        shown = f"{area:g} {area_unit}  ·  " if isinstance(area, (int, float)) and area else ""
        self.caption = shown + "sketch, not to scale" if known else ""
        self.setAccessibleName("; ".join(f"{s} {v}" for s, v in self.sides.items() if v))
        self.update()

    def set_new(self, ref, client: str, bank: str):
        self.kind, self.name, self.caption = "new", str(ref), "  ·  ".join(x for x in (client, bank) if x)
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h, t = self.width(), self.height(), self.done
        if self.ground:
            p.fillRect(self.rect(), GROUND)
        cap = theme.px(26)
        body = h - cap
        pw = min(theme.px(150), w * .4)
        ph = min(theme.px(92), body * .46)
        middle = QPointF(w / 2, body / 2)
        lean = TILT / 2
        r = QRectF(-pw / 2, -ph / 2, pw, ph)
        p.save()
        p.translate(middle)
        p.rotate(math.degrees(lean))
        for side, a, b, out in (("north", r.topLeft(), r.topRight(), (0, -1)), ("south", r.bottomLeft(), r.bottomRight(), (0, 1)),
                                ("west", r.topLeft(), r.bottomLeft(), (-1, 0)), ("east", r.topRight(), r.bottomRight(), (1, 0))):
            along = QPointF(out[1], out[0]) * theme.px(24)
            along = QPointF(abs(along.x()), abs(along.y()))
            grow = max(0.0, min(1.0, t * 1.5))
            if self.kind in ("plot", "unit", "sheds") and "road" in self.sides[side].lower():
                d = QPointF(*out)
                _line(p, .7 * grow, 1.3)
                p.drawPolyline(part_of([a - along + d * theme.px(17), b + along + d * theme.px(17)], grow))
                _line(p, .5 * grow, 1.2, Qt.DashLine)
                p.drawPolyline(part_of([a - along + d * theme.px(9), b + along + d * theme.px(9)], grow))
            else:                                # the neighbour's boundary runs on
                _line(p, .3 * grow, 1)
                p.drawPolyline(part_of([a - along, b + along], grow))
        late = self.late(.4)
        if self.kind in ("none", "new"):
            _line(p, .85, 1.6, Qt.DashLine)
            p.drawPolyline(part_of([r.topLeft(), r.topRight(), r.bottomRight(), r.bottomLeft(), r.topLeft()], min(1, t * 1.3)))
            p.setPen(ink(late))
            p.setFont(text_font(26 if self.kind == "new" else 13, True, True))
            p.drawText(r, Qt.AlignCenter | Qt.TextWordWrap, self.name if self.kind == "new" else "Not filled in yet")
        elif self.kind == "unit":                # a building seen in plan, one unit of it the property
            _line(p, .9, 1.5)
            p.drawPolyline(part_of([r.topLeft(), r.topRight(), r.bottomRight(), r.bottomLeft(), r.topLeft()], min(1, t * 1.3)))
            _line(p, .45 * late, 1)
            split = r.left() + pw * .32
            p.drawLine(QPointF(split, r.top()), QPointF(split, r.bottom()))
            p.drawLine(QPointF(r.left(), r.center().y()), QPointF(split, r.center().y()))
            own = QRectF(split, r.top() + ph * .3, r.right() - split, ph * .7)
            p.fillRect(own, ink(late))
            p.drawLine(QPointF(split + (r.right() - split) / 2, r.top()), QPointF(split + (r.right() - split) / 2, own.top()))
            self._name(p, own, late)
        else:
            p.fillRect(r, ink(late))
            dark = QColor(GROUND)
            dark.setAlphaF(late)
            houses = [QRectF(r.left() + pw * .2, r.top() + ph * .14, pw * .6, ph * .42)] if self.kind == "plot" else \
                [QRectF(r.left() + pw * (.08 + i * .3), r.top() + ph * .14, pw * .24, ph * .42) for i in range(3)]
            for house in houses:
                hatch(p, house, dark, theme.px(6))
                p.setPen(QPen(dark, 1.5))
                p.drawRect(house)
            self._name(p, QRectF(r.left(), r.top() + ph * .58, pw, ph * .4), late)
        p.restore()
        if self.kind in ("plot", "unit", "sheds"):
            self._neighbours(p, middle, pw, ph, body, self.late(.5))
        p.setPen(ink(.75 * late))
        p.setFont(text_font(12.5))
        p.drawText(QRectF(4, body, w - 8, cap - 4), Qt.AlignCenter,
                   p.fontMetrics().elidedText(self.caption, Qt.ElideRight, w - 8))
        p.end()

    def _name(self, p, box: QRectF, t: float):
        dark = QColor(GROUND)
        dark.setAlphaF(t)
        p.setPen(dark)
        p.setFont(text_font(14, True, True))
        p.drawText(box, Qt.AlignCenter, p.fontMetrics().elidedText(self.name, Qt.ElideRight, int(box.width() - 6)))

    def _neighbours(self, p, m: QPointF, pw: float, ph: float, body: float, t: float):
        gap = theme.px(27)
        side = m.x() - pw / 2 - gap - 4
        up = m.y() - ph / 2 - gap
        boxes = {"north": (QRectF(m.x() - pw, 0, pw * 2, up), Qt.AlignHCenter | Qt.AlignBottom),
                 "south": (QRectF(m.x() - pw, m.y() + ph / 2 + gap, pw * 2, up), Qt.AlignHCenter | Qt.AlignTop),
                 "west": (QRectF(4, m.y() - ph / 2, side, ph), Qt.AlignRight | Qt.AlignVCenter),
                 "east": (QRectF(m.x() + pw / 2 + gap, m.y() - ph / 2, side, ph), Qt.AlignLeft | Qt.AlignVCenter)}
        f = text_font(12.5)
        p.setFont(f)
        high = p.fontMetrics().height()
        for s, (box, align) in boxes.items():
            said = self.sides[s] or "—"
            words = f"{s[0].upper()}  {said}"
            lines = max(1, int(box.height() // high))
            if lines == 1 or s in ("north", "south"):
                words = p.fontMetrics().elidedText(words, Qt.ElideRight, int(box.width()))
            else:
                words = p.fontMetrics().elidedText(words, Qt.ElideRight, int(box.width() * min(lines, 3) * .8))
            p.setPen(ink((.95 if self.sides[s] else .5) * t))
            p.drawText(box, align | Qt.TextWordWrap, words)


STAGES = [("allotted", "Allotted"), ("site_visit", "Site visit"), ("draft", "Drafted"), ("sent", "Sent"),
          ("invoiced", "Invoiced"), ("paid", "Paid")]


class StageLine(Drawn):
    """How far a case has got, as a survey line with a station for each stage."""
    TIME = 900

    def __init__(self):
        super().__init__()
        self.at = 0
        self.cancelled = False
        theme.sized(self, lambda w: w.setFixedHeight(theme.px(58)))

    def set_status(self, status: str):
        self.cancelled = status == "cancelled"
        self.at = next((i for i, (k, _) in enumerate(STAGES) if k == status), 0)
        self.setAccessibleName("Cancelled" if self.cancelled else f"Stage: {STAGES[self.at][1]}")
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        y, big = theme.px(16), theme.px(8)
        names = [n for _, n in STAGES]
        p.setFont(text_font(13, bold=True))
        first, last = (p.fontMetrics().horizontalAdvance(n) / 2 for n in (names[0], names[-1]))
        left, right = max(first, big) + 2, self.width() - max(last, big) - 2
        step = min((right - left) / (len(names) - 1), theme.px(150))
        fits = max(p.fontMetrics().horizontalAdvance(n) for n in names) + theme.px(10) <= step
        xs = [left + i * step for i in range(len(names))]
        _line(p, .5, 1.3, Qt.DashLine)
        p.drawLine(QPointF(xs[0], y), QPointF(xs[-1], y))
        if self.cancelled:
            p.setPen(ink(1))
            p.drawText(QRectF(0, y + big, self.width(), theme.px(30)), Qt.AlignLeft | Qt.AlignVCenter, "Cancelled")
            return
        reach = xs[0] + (xs[self.at] - xs[0]) * self.done
        p.setPen(QPen(ink(1), 2.5))
        p.drawLine(QPointF(xs[0], y), QPointF(reach, y))
        for i, (x, name) in enumerate(zip(xs, names)):
            passed, here = x <= reach + 1 and i <= self.at, i == self.at
            r = big if here and passed else theme.px(5)
            p.setPen(QPen(ink(1 if passed else .6), 1.6))
            p.setBrush(ink(1) if passed else GROUND)
            p.drawEllipse(QPointF(x, y), r, r)
            if here and passed:
                p.setBrush(GROUND)
                p.drawEllipse(QPointF(x, y), r * .45, r * .45)
            if fits or here:
                p.setPen(ink(1 if here else .8 if passed else .65))
                p.setFont(text_font(13, bold=here))
                wide = max(step, theme.px(130))
                p.drawText(QRectF(x - wide / 2, y + big + theme.px(4), wide, theme.px(26)), Qt.AlignHCenter | Qt.AlignTop, name)
        p.end()


class Slide(QWidget):
    """The lock screen's picture sliding away once it is unlocked, with the records already there behind it."""

    def __init__(self, over: QWidget, picture: QPixmap):
        super().__init__(over)
        self.picture = picture
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setGeometry(over.rect())
        self.gone = 0.0
        self.anim = QVariantAnimation(self, startValue=0.0, endValue=1.0, duration=520)
        self.anim.setEasingCurve(QEasingCurve.InOutCubic)
        self.anim.valueChanged.connect(self._step)
        self.anim.finished.connect(self.deleteLater)
        self.show()
        self.raise_()
        self.anim.start()

    def _step(self, v):
        self.gone = float(v)
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.drawPixmap(QPointF(-self.width() * self.gone, 0), self.picture)
        p.end()
