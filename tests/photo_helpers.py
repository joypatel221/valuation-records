"""Made-up photos for tests: plain coloured pictures, with a camera's geotag when asked."""

import struct
from datetime import datetime


def jpeg(w: int = 1200, h: int = 900, color: str = "#4a7a3a", text: str = "") -> bytes:
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QBuffer, QCoreApplication, QIODevice, Qt
    from PySide6.QtGui import QColor, QFont, QImage, QPainter
    from PySide6.QtWidgets import QApplication
    if QCoreApplication.instance() is None:
        jpeg.app = QApplication([])            # drawing text needs fonts, which need a GUI application
    img = QImage(w, h, QImage.Format_RGB32)
    img.fill(QColor(color))
    if text:
        p = QPainter(img)
        p.setPen(QColor("white"))
        f = QFont("Arial")
        f.setPixelSize(h // 5)
        p.setFont(f)
        p.drawText(img.rect(), Qt.AlignCenter, text)
        p.end()
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "JPEG", 90)
    return bytes(buf.data())


def with_geotag(data: bytes, lat: float, lon: float, when: datetime | None = None) -> bytes:
    """The JPEG with an EXIF block holding GPS position and DateTimeOriginal, as a phone writes it."""
    def rat(v: float):
        d = int(v)
        m = int((v - d) * 60)
        s = round(((v - d) * 60 - m) * 60 * 100)
        return [(d, 1), (m, 1), (s, 100)]

    entries0, entries_exif, entries_gps, extra = [], [], [], b""
    # layout: header(8) | IFD0 (2 entries) | Exif IFD (1) | GPS IFD (4) | data
    ifd0_at = 8
    ifd0_len = 2 + 2 * 12 + 4
    exif_at = ifd0_at + ifd0_len
    exif_len = 2 + 1 * 12 + 4
    gps_at = exif_at + exif_len
    gps_len = 2 + 4 * 12 + 4
    data_at = gps_at + gps_len
    stamp = (when or datetime(2026, 12, 1, 10, 30)).strftime("%Y:%m:%d %H:%M:%S").encode() + b"\x00"
    stamp_at = data_at
    lat_at = stamp_at + len(stamp)
    lon_at = lat_at + 24
    extra = stamp + b"".join(struct.pack("<II", *r) for r in rat(abs(lat))) + \
        b"".join(struct.pack("<II", *r) for r in rat(abs(lon)))

    def entry(tag, typ, count, value: bytes):
        return struct.pack("<HHI", tag, typ, count) + value.ljust(4, b"\x00")

    ifd0 = struct.pack("<H", 2) + entry(0x8769, 4, 1, struct.pack("<I", exif_at)) + \
        entry(0x8825, 4, 1, struct.pack("<I", gps_at)) + b"\x00" * 4
    exif = struct.pack("<H", 1) + entry(0x9003, 2, len(stamp), struct.pack("<I", stamp_at)) + b"\x00" * 4
    gps = struct.pack("<H", 4) + entry(1, 2, 2, b"N\x00" if lat >= 0 else b"S\x00") + \
        entry(2, 5, 3, struct.pack("<I", lat_at)) + entry(3, 2, 2, b"E\x00" if lon >= 0 else b"W\x00") + \
        entry(4, 5, 3, struct.pack("<I", lon_at)) + b"\x00" * 4
    tiff = b"II*\x00" + struct.pack("<I", ifd0_at) + ifd0 + exif + gps + extra
    app1 = b"Exif\x00\x00" + tiff
    return data[:2] + b"\xff\xe1" + struct.pack(">H", len(app1) + 2) + app1 + data[2:]
