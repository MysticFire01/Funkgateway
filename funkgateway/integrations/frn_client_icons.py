"""FRN participant icons based on FunkGateway Mobile."""

from PySide6.QtCore import Qt, QRectF, QPointF
from PySide6.QtGui import (
    QColor, QIcon, QPainter, QPainterPath,
    QPen, QPixmap,
)


def normalize_client_type(value):
    """Match the FRN CL field and the Android fallback."""
    return {"0": 0, "1": 1, "2": 2}.get(
        str(value).strip(), 1
    )


def participant_icon(client_type, color):
    """Render a participant symbol using Android coordinates."""
    kind = normalize_client_type(client_type)

    pm = QPixmap(48, 72)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.transparent)

    p = QPainter(pm)

    try:
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(24 / 64, 36 / 96)

        c = QColor(color)
        dark = QColor(23, 33, 43)

        def stroke(color, width):
            pen = QPen(color)
            pen.setWidthF(width)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)

        def rectangle(x, y, w, h, radius, color):
            p.setPen(Qt.NoPen)
            p.setBrush(color)
            p.drawRoundedRect(
                QRectF(x, y, w, h), radius, radius
            )

        def circle(x, y, radius, color):
            p.setPen(Qt.NoPen)
            p.setBrush(color)
            p.drawEllipse(QPointF(x, y), radius, radius)

        if kind == 0:
            stroke(c, 5)
            p.drawLine(QPointF(8, 25), QPointF(56, 71))
            p.drawLine(QPointF(8, 71), QPointF(56, 25))

            for y, direction in ((25, 1), (71, -1)):
                path = QPainterPath()
                path.moveTo(43, y)
                path.lineTo(56, y)
                path.lineTo(56, y + 13 * direction)
                p.drawPath(path)

        elif kind == 2:
            stroke(c, 5)
            p.drawArc(QRectF(10, 19, 44, 50), 0, 180 * 16)

            rectangle(6, 48, 12, 24, 4, c)
            rectangle(46, 48, 12, 24, 4, c)

            stroke(c, 5)
            p.drawArc(
                QRectF(25, 62, 29, 21),
                0, -100 * 16,
            )
            circle(32, 82, 4, c)

        else:
            rectangle(16, 2, 6, 36, 3, c)
            rectangle(23, 21, 19, 7, 2, c)
            rectangle(12, 28, 40, 64, 7, c)
            rectangle(18, 38, 28, 19, 3, dark)
            circle(32, 68, 5, dark)

            stroke(dark, 2)
            p.drawLine(QPointF(22, 80), QPointF(42, 80))
            p.drawLine(QPointF(22, 84), QPointF(42, 84))

    finally:
        p.end()

    return QIcon(pm)
