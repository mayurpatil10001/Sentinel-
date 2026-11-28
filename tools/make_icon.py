"""
Generate desktop/resources/nirikshak.ico and .png (the app/exe icon).

    .venv\\Scripts\\python tools\\make_icon.py

Drawn with QPainter (no image assets or extra dependencies): an eye shape
("nirikshak" = observer) with a magnifier-blue iris on the app's dark tile.
"""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QBrush, QColor, QGuiApplication, QImage, QPainter, QPainterPath, QPen  # noqa: E402

OUT = Path(__file__).resolve().parent.parent / "desktop" / "resources"


def draw(size: int) -> QImage:
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    s = size / 256.0
    p.setBrush(QColor("#14171c"))
    p.setPen(QPen(QColor("#4f9cf9"), 10 * s))
    p.drawRoundedRect(QRectF(8 * s, 8 * s, 240 * s, 240 * s), 48 * s, 48 * s)

    eye = QPainterPath()
    eye.moveTo(QPointF(36 * s, 128 * s))
    eye.quadTo(QPointF(128 * s, 40 * s), QPointF(220 * s, 128 * s))
    eye.quadTo(QPointF(128 * s, 216 * s), QPointF(36 * s, 128 * s))
    p.setBrush(QColor("#d8dde5"))
    p.setPen(Qt.NoPen)
    p.drawPath(eye)
    p.setBrush(QBrush(QColor("#4f9cf9")))
    p.drawEllipse(QPointF(128 * s, 128 * s), 42 * s, 42 * s)
    p.setBrush(QColor("#14171c"))
    p.drawEllipse(QPointF(128 * s, 128 * s), 18 * s, 18 * s)
    p.end()
    return img


def main() -> int:
    QGuiApplication(sys.argv)
    OUT.mkdir(parents=True, exist_ok=True)
    big = draw(256)
    ok_png = big.save(str(OUT / "nirikshak.png"), "PNG")
    ok_ico = big.save(str(OUT / "nirikshak.ico"), "ICO")
    print(f"png={ok_png} ico={ok_ico} -> {OUT}")
    return 0 if ok_png and ok_ico else 1


if __name__ == "__main__":
    sys.exit(main())
