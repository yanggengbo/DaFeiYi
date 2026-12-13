"""电子宠物的对话气泡：无边框、置顶、不抢焦点、不接收鼠标。"""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets


class SpeechBubble(QtWidgets.QWidget):
    """浮在宠物头顶的圆角对话气泡。"""

    TAIL_H = 10
    PAD = 10
    RADIUS = 12
    MAX_WIDTH = 320

    def __init__(self, parent: QtWidgets.QWidget | None = None):
        super().__init__(None)
        self.setWindowFlags(
            QtCore.Qt.WindowType.FramelessWindowHint
            | QtCore.Qt.WindowType.Tool
            | QtCore.Qt.WindowType.WindowStaysOnTopHint
            | QtCore.Qt.WindowType.WindowTransparentForInput
            | QtCore.Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setWindowTitle("DaFeiYiPetBubble")
        self._text = ""
        self._name = ""
        self._anchor = QtCore.QPoint()
        self._tail_dx = 0.0
        self._font = QtGui.QFont(self.font())
        self._font.setPixelSize(13)
        self._name_font = QtGui.QFont(self.font())
        self._name_font.setPixelSize(11)
        self._hide_timer = QtCore.QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide_now)

    # ------------------------------------------------------------------
    def set_name(self, name: str) -> None:
        self._name = (name or "").strip()

    def show_text(
        self,
        text: str,
        anchor: QtCore.QPoint,
        *,
        name: str = "",
        max_width: int = MAX_WIDTH,
        duration_ms: int = 3000,
    ) -> None:
        """在 ``anchor``（宠物头顶的全局坐标）上方显示气泡。"""
        payload = (text or "").strip()
        if not payload:
            return
        if name:
            self._name = name
        self._text = payload
        self._anchor = QtCore.QPoint(anchor)
        width, height, body_height = self._measure(max_width)
        self.resize(width, height)
        self._place()
        self._tail_dx = self._compute_tail_dx()
        self._hide_timer.start(max(800, int(duration_ms)))
        self.show()
        self.raise_()
        self.update()

    def follow(self, anchor: QtCore.QPoint) -> None:
        """宠物移动后跟随（气泡可见时）。"""
        if not self.isVisible():
            return
        self._anchor = QtCore.QPoint(anchor)
        self._place()
        self._tail_dx = self._compute_tail_dx()
        self.update()

    def hide_now(self) -> None:
        self._hide_timer.stop()
        self.hide()

    def is_showing(self) -> bool:
        return self.isVisible()

    # ------------------------------------------------------------------
    def _measure(self, max_width: int) -> tuple[int, int, int]:
        metrics = QtGui.QFontMetrics(self._font)
        inner_max = max(80, max_width - self.PAD * 2)
        flags = int(
            QtCore.Qt.TextFlag.TextWordWrap
            | QtCore.Qt.AlignmentFlag.AlignLeft
            | QtCore.Qt.AlignmentFlag.AlignTop
        )
        rect = metrics.boundingRect(QtCore.QRect(0, 0, inner_max, 10000), flags, self._text)
        text_w = min(inner_max, max(rect.width(), 40))
        text_h = rect.height()
        name_h = 15 if self._name else 0
        body_w = text_w + self.PAD * 2
        body_h = text_h + self.PAD * 2 + name_h
        return max(96, body_w), body_h + self.TAIL_H, body_h

    def _place(self) -> None:
        screen = QtGui.QGuiApplication.screenAt(self._anchor)
        if screen is None:
            screen = QtGui.QGuiApplication.primaryScreen()
        available = screen.availableGeometry() if screen is not None else QtCore.QRect(0, 0, 1920, 1080)
        width, height = self.width(), self.height()
        x = self._anchor.x() - width // 2
        x = max(available.left() + 4, min(x, available.right() - width - 4))
        y = self._anchor.y() - height
        if y < available.top() + 4:
            # 宠物贴着屏幕顶部时改为显示在下方，避免气泡被截断
            y = self._anchor.y() + 8
        self.move(x, y)

    def _compute_tail_dx(self) -> float:
        body_w = self.width()
        dx = self._anchor.x() - self.x()
        return float(max(18, min(body_w - 18, dx)))

    # ------------------------------------------------------------------
    def paintEvent(self, event: QtGui.QPaintEvent) -> None:  # noqa: N802
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QtGui.QPainter.RenderHint.TextAntialiasing, True)
        width = self.width()
        body_h = self.height() - self.TAIL_H
        body = QtCore.QRectF(0.5, 0.5, width - 1.0, body_h - 1.0)
        tail_cx = self._tail_dx
        below = self.y() >= self._anchor.y()

        # 柔和阴影
        painter.save()
        painter.translate(1.5, 2.5)
        shadow = QtGui.QPainterPath()
        shadow.addRoundedRect(body, self.RADIUS, self.RADIUS)
        painter.fillPath(shadow, QtGui.QColor(10, 20, 40, 40))
        painter.restore()

        bubble_fill = QtGui.QColor(250, 252, 255, 246)
        border = QtGui.QPen(QtGui.QColor("#a9bdd9"), 1.2)
        if not below:
            tail = QtGui.QPolygonF(
                [
                    QtCore.QPointF(tail_cx - 9, body_h - 2),
                    QtCore.QPointF(tail_cx + 9, body_h - 2),
                    QtCore.QPointF(tail_cx, body_h + self.TAIL_H),
                ]
            )
            # 先填尾巴，再画气泡主体盖住接缝，最后只描尾巴两侧
            painter.setPen(QtCore.Qt.PenStyle.NoPen)
            painter.setBrush(bubble_fill)
            painter.drawPolygon(tail)

        path = QtGui.QPainterPath()
        path.addRoundedRect(body, self.RADIUS, self.RADIUS)
        painter.setPen(border)
        painter.setBrush(bubble_fill)
        painter.drawPath(path)

        if not below:
            tail_path = QtGui.QPainterPath()
            tail_path.moveTo(tail_cx - 9, body_h - 1.2)
            tail_path.lineTo(tail_cx, body_h + self.TAIL_H)
            tail_path.lineTo(tail_cx + 9, body_h - 1.2)
            painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
            painter.setPen(border)
            painter.drawPath(tail_path)

        # 文本
        text_rect = QtCore.QRectF(
            self.PAD,
            self.PAD,
            width - self.PAD * 2,
            body_h - self.PAD * 2,
        )
        if self._name:
            painter.setFont(self._name_font)
            painter.setPen(QtGui.QColor("#5b7fb8"))
            painter.drawText(
                QtCore.QRectF(self.PAD, self.PAD - 2, width - self.PAD * 2, 15),
                QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter,
                self._name,
            )
            text_rect = text_rect.adjusted(0, 14, 0, 0)
        painter.setFont(self._font)
        painter.setPen(QtGui.QColor("#24314a"))
        text_flags = int(
            QtCore.Qt.TextFlag.TextWordWrap
            | QtCore.Qt.AlignmentFlag.AlignLeft
            | QtCore.Qt.AlignmentFlag.AlignTop
        )
        painter.drawText(text_rect, text_flags, self._text)
