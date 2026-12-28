"""Site photos and location maps: their geotags, and copies sized for the report and for the screen."""

from __future__ import annotations

import struct
from dataclasses import dataclass
from datetime import datetime

REPORT_PX = 1600          # long side of a photo in the report: sharp when printed 9 cm wide, small file
THUMB_PX = 240
SHAPE = (4, 3)            # every site photo in the report: 4 wide by 3 tall, as in his reports


@dataclass
class Geotag:
    taken_at: datetime | None = None
    latitude: float | None = None
    longitude: float | None = None


# ---------------------------------------------------------------- EXIF (the camera's record in a JPEG)

def geotag(data: bytes) -> Geotag:
    """When and where a phone photo was taken, from its EXIF. Nothing is guessed: a photo without them
    (a screenshot, an edited copy) gives an empty Geotag."""
    try:
        tiff = _exif_block(data)
        return _read_tiff(tiff) if tiff else Geotag()
    except (struct.error, ValueError, IndexError, ZeroDivisionError):
        return Geotag()


def _exif_block(data: bytes) -> bytes | None:
    if data[:2] != b"\xff\xd8":
        return data if data[:4] in (b"II*\x00", b"MM\x00*") else None     # a TIFF is its own EXIF
    i = 2
    while i + 4 <= len(data) and data[i] == 0xFF:
        marker, size = data[i + 1], struct.unpack(">H", data[i + 2:i + 4])[0]
        if marker == 0xE1 and data[i + 4:i + 10] == b"Exif\x00\x00":
            return data[i + 10:i + 2 + size]
        if marker in (0xDA, 0xD9):          # the picture itself starts: no EXIF before it
            return None
        i += 2 + size
    return None


def _read_tiff(t: bytes) -> Geotag:
    end = "<" if t[:2] == b"II" else ">"

    def u16(o): return struct.unpack(end + "H", t[o:o + 2])[0]
    def u32(o): return struct.unpack(end + "I", t[o:o + 4])[0]

    def ifd(offset) -> dict[int, tuple[int, int, int]]:
        out = {}
        for k in range(u16(offset)):
            e = offset + 2 + 12 * k
            out[u16(e)] = (u16(e + 2), u32(e + 4), e + 8)         # type, count, where the value is
        return out

    def rationals(entry, n=3):
        _, _, at = entry
        o = u32(at)
        return [u32(o + 8 * k) / u32(o + 8 * k + 4) for k in range(n)]

    def text(entry):
        _, count, at = entry
        o = at if count <= 4 else u32(at)
        return t[o:o + count].split(b"\x00")[0].decode("ascii", "ignore")

    main = ifd(u32(4))
    g = Geotag()
    stamp = None
    if 0x8769 in main:                                      # the Exif IFD: DateTimeOriginal
        sub = ifd(u32(main[0x8769][2]))
        if 0x9003 in sub:
            stamp = text(sub[0x9003])
    if not stamp and 0x0132 in main:
        stamp = text(main[0x0132])
    if stamp:
        try:
            g.taken_at = datetime.strptime(stamp.strip(), "%Y:%m:%d %H:%M:%S")
        except ValueError:
            pass
    if 0x8825 in main:                                      # the GPS IFD
        gps = ifd(u32(main[0x8825][2]))
        if all(k in gps for k in (1, 2, 3, 4)):
            lat_ref, lon_ref = text(gps[1]).upper(), text(gps[3]).upper()
            d, m, s = rationals(gps[2])
            lat = d + m / 60 + s / 3600
            d, m, s = rationals(gps[4])
            lon = d + m / 60 + s / 3600
            if lat or lon:
                g.latitude = round(-lat if lat_ref == "S" else lat, 6)
                g.longitude = round(-lon if lon_ref == "W" else lon, 6)
    return g


# ---------------------------------------------------------------- copies for the report and the screen

_app = None


def _qt():
    """Qt reads and writes the pictures. It needs an application object, which the program has; scripts
    and tests get one here (a full one, so windows can still be opened after)."""
    global _app
    from PySide6.QtCore import QCoreApplication
    if QCoreApplication.instance() is None:
        from PySide6.QtWidgets import QApplication
        _app = QApplication([])


def _image(data: bytes, rotation: int = 0):
    """The picture the right way up: the camera's orientation first, then the valuer's own turn."""
    _qt()
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QImageReader, QTransform
    raw = QByteArray(data)
    buf = QBuffer(raw)
    buf.open(QIODevice.ReadOnly)
    reader = QImageReader(buf)
    reader.setAutoTransform(True)
    img = reader.read()
    buf.close()
    if img.isNull():
        return None
    if rotation % 360:
        img = img.transformed(QTransform().rotate(rotation % 360))
    return img


def _jpeg(img, quality: int) -> bytes:
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QImage
    if img.hasAlphaChannel():
        flat = QImage(img.size(), QImage.Format_RGB32)
        flat.fill(0xFFFFFF)
        from PySide6.QtGui import QPainter
        p = QPainter(flat)
        p.drawImage(0, 0, img)
        p.end()
        img = flat
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "JPEG", quality)
    return bytes(buf.data())


def _scaled(img, px: int):
    from PySide6.QtCore import Qt
    if max(img.width(), img.height()) <= px:
        return img
    return img.scaled(px, px, Qt.KeepAspectRatio, Qt.SmoothTransformation)


def _shaped(img):
    """The middle of the picture, cut to SHAPE. Nothing is squeezed: what doesn't fit is trimmed equally
    from both sides, or from the top and bottom."""
    w, h = img.width(), img.height()
    unit = min(w / SHAPE[0], h / SHAPE[1])
    cw, ch = max(1, round(unit * SHAPE[0])), max(1, round(unit * SHAPE[1]))
    return img if (cw, ch) == (w, h) else img.copy((w - cw) // 2, (h - ch) // 2, cw, ch)


def for_report(data: bytes, rotation: int = 0, shape: bool = False) -> tuple[bytes, int, int] | None:
    """A JPEG for the report, at most REPORT_PX on its long side, and its width and height. shape: cut it
    to 4 by 3 (site photos; a map or Jantri screenshot stays whole). None when the picture can't be read
    (an iPhone HEIC photo, say)."""
    img = _image(data, rotation)
    if img is None:
        return None
    img = _scaled(_shaped(img) if shape else img, REPORT_PX)
    return _jpeg(img, 85), img.width(), img.height()


def thumbnail(data: bytes, rotation: int = 0, shape: bool = False) -> bytes | None:
    """The small picture on the screen, cut the same way as it will print."""
    img = _image(data, rotation)
    if img is None:
        return None
    return _jpeg(_scaled(_shaped(img) if shape else img, THUMB_PX), 80)
