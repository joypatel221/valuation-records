"""Make app.ico (the program's icon) and the setup wizard's pictures from the logo: the practice's own in brand/
if it has one, else the program's in app/static/."""
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter

app = QGuiApplication(sys.argv)
root = Path(__file__).resolve().parent.parent
static = root / "brand" if (root / "brand" / "logo-black.png").exists() else root / "app" / "static"
logo = QImage(str(static / "logo-black.png"))
icon = QImage(256, 256, QImage.Format_ARGB32)
icon.fill(Qt.white)
p = QPainter(icon)
scaled = logo.scaled(216, 216, Qt.KeepAspectRatio, Qt.SmoothTransformation)
p.drawImage((256 - scaled.width()) // 2, (256 - scaled.height()) // 2, scaled)
p.end()
print("saved" if icon.save(str(static / "app.ico")) else "failed")

# The setup wizard's pictures, in the program's black and white: the tall one on its first and last
# pages, the small one at the top right of the others. Sizes for 100% and 200% screens.
build = Path(__file__).resolve().parent.parent / "build"
build.mkdir(exist_ok=True)


def wizard(w: int, h: int, name: str, tall: bool):
    img = QImage(w, h, QImage.Format_RGB32)
    img.fill(Qt.white)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    if tall:
        p.fillRect(0, 0, w, h, Qt.black)
        white = QImage(str(static / "logo-white.png"))
        s = white.scaled(int(w * 0.55), int(w * 0.55), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        p.drawImage((w - s.width()) // 2, int(h * 0.18), s)
        p.fillRect(int(w * 0.2), int(h * 0.18) + s.height() + int(h * 0.06), int(w * 0.6), max(1, h // 300), Qt.white)
    else:
        s = logo.scaled(int(w * 0.8), int(h * 0.8), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        p.drawImage((w - s.width()) // 2, (h - s.height()) // 2, s)
    p.end()
    img.save(str(build / name), "BMP")


for scale, suffix in ((1, "100"), (2, "200")):
    wizard(164 * scale, 314 * scale, f"wizard-large-{suffix}.bmp", True)
    wizard(55 * scale, 55 * scale, f"wizard-small-{suffix}.bmp", False)
print("wizard pictures saved")
