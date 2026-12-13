"""截图翻译遮罩：冻结多屏画面、暗化、拖拽框选、放大镜、输出裁剪图像。"""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

ACCENT = QtGui.QColor(88, 156, 255)
HINT_STYLE = "color: #e8eefc; background: rgba(22, 28, 42, 220); border-radius: 8px; padding: 8px 16px;"


class RegionOverlay(QtWidgets.QWidget):
    """全屏截图选框。选中后发出 region_selected(QImage, QRect)。"""

    region_selected = QtCore.Signal(object, object)  # (QImage, 全局逻辑 QRect)
    cancelled = QtCore.Signal()

    def __init__(self, parent=None, *, hint_text: str | None = None, title: str | None = None):
        super().__init__(None)
        self.setWindowFlags(
            QtCore.Qt.WindowType.FramelessWindowHint
            | QtCore.Qt.WindowType.WindowStaysOnTopHint
            | QtCore.Qt.WindowType.Tool
        )
        self.setCursor(QtCore.Qt.CursorShape.CrossCursor)
        self.setMouseTracking(True)
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
        self.setWindowTitle(title or "大肥译 截图翻译")
        self._hint_text = hint_text or "拖动框选要翻译的区域    Enter 确认    Esc 取消"
        self._shots: list[tuple[QtGui.QScreen, QtGui.QPixmap]] = []
        self._start: QtCore.QPoint | None = None
        self._end: QtCore.QPoint | None = None
        self._mouse: QtCore.QPoint | None = None
        self._finished = False
        self._grab_screens()
        union = QtCore.QRect()
        for screen, _pixmap in self._shots:
            union = union.united(screen.geometry())
        if union.isEmpty():
            union = QtCore.QRect(0, 0, 1280, 720)
        self.setGeometry(union)

    # ---------- 截图与绘制 ----------
    def _grab_screens(self) -> None:
        for screen in QtGui.QGuiApplication.screens():
            pixmap = screen.grabWindow(0)
            if pixmap.isNull():
                continue
            geo = screen.geometry()
            real_dpr = screen.devicePixelRatio()
            if (
                abs(pixmap.devicePixelRatio() - real_dpr) > 1e-6
                and pixmap.width() >= geo.width() * real_dpr * 0.99
            ):
                pixmap.setDevicePixelRatio(real_dpr)
            self._shots.append((screen, pixmap))

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:  # noqa: N802
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        origin = self.geometry().topLeft()
        for screen, pixmap in self._shots:
            target = screen.geometry().translated(-origin)
            painter.drawPixmap(target, pixmap)
            painter.fillRect(target, QtGui.QColor(8, 10, 16, 150))

        selection = self._selection()
        if selection is not None and selection.width() > 1 and selection.height() > 1:
            widget_sel = selection.translated(-origin)
            painter.save()
            painter.setClipRect(widget_sel)
            for screen, pixmap in self._shots:
                target = screen.geometry().translated(-origin)
                if target.intersects(widget_sel):
                    painter.drawPixmap(target, pixmap)
            painter.restore()
            painter.setPen(QtGui.QPen(ACCENT, 2))
            painter.drawRect(widget_sel.adjusted(1, 1, -1, -1))
            self._draw_size_badge(painter, widget_sel, selection.size())
        else:
            self._draw_crosshair(painter)
            self._draw_hint(painter)

        self._draw_magnifier(painter)

    def _draw_crosshair(self, painter: QtGui.QPainter) -> None:
        if self._mouse is None or not self._shots:
            return
        screen = self._screen_at(self._mouse)
        if screen is None:
            return
        origin = self.geometry().topLeft()
        local = self._mouse - origin
        geo = screen.geometry().translated(-origin)
        pen = QtGui.QPen(QtGui.QColor(255, 255, 255, 120), 1)
        pen.setStyle(QtCore.Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.drawLine(geo.left(), local.y(), geo.right(), local.y())
        painter.drawLine(local.x(), geo.top(), local.x(), geo.bottom())

    def _draw_hint(self, painter: QtGui.QPainter) -> None:
        text = self._hint_text
        font = QtGui.QFont("Microsoft YaHei UI", 10)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        width = metrics.horizontalAdvance(text) + 40
        height = metrics.height() + 18
        rect = QtCore.QRect((self.width() - width) // 2, 28, width, height)
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(QtGui.QColor(22, 28, 42, 220))
        painter.drawRoundedRect(rect, 8, 8)
        painter.setPen(QtGui.QColor("#e8eefc"))
        painter.drawText(rect, QtCore.Qt.AlignmentFlag.AlignCenter, text)

    def _draw_size_badge(
        self,
        painter: QtGui.QPainter,
        widget_selection: QtCore.QRect,
        size: QtCore.QSize,
    ) -> None:
        text = f"{size.width()} × {size.height()}"
        font = QtGui.QFont("Microsoft YaHei UI", 9)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        width = metrics.horizontalAdvance(text) + 16
        height = metrics.height() + 10
        x = widget_selection.right() - width
        y = widget_selection.bottom() + 8
        if y + height > self.height():
            y = widget_selection.bottom() - height - 8
        if x < 0:
            x = 0
        rect = QtCore.QRect(x, y, width, height)
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(QtGui.QColor(22, 28, 42, 230))
        painter.drawRoundedRect(rect, 6, 6)
        painter.setPen(QtGui.QColor("#e8eefc"))
        painter.drawText(rect, QtCore.Qt.AlignmentFlag.AlignCenter, text)

    def _draw_magnifier(self, painter: QtGui.QPainter) -> None:
        if self._mouse is None:
            return
        matched = self._screen_at(self._mouse)
        if matched is None:
            return
        screen, pixmap = matched
        geo = screen.geometry()
        if geo.width() <= 0 or geo.height() <= 0:
            return
        origin = self.geometry().topLeft()
        local = self._mouse - origin
        scale_x = pixmap.width() / geo.width()
        scale_y = pixmap.height() / geo.height()
        src_w, src_h = 70.0, 48.0
        cursor_on_screen = self._mouse - geo.topLeft()
        src = QtCore.QRectF(
            (cursor_on_screen.x() - src_w / 2) * scale_x,
            (cursor_on_screen.y() - src_h / 2) * scale_y,
            src_w * scale_x,
            src_h * scale_y,
        )
        src = src.intersected(QtCore.QRectF(0, 0, pixmap.width(), pixmap.height()))
        if src.width() < 2 or src.height() < 2:
            return
        target = QtCore.QRect(local + QtCore.QPoint(20, 20), QtCore.QSize(168, 116))
        if target.right() > self.width() - 8:
            target.moveRight(local.x() - 20)
        if target.bottom() > self.height() - 8:
            target.moveBottom(local.y() - 20)
        if target.left() < 8:
            target.moveLeft(8)
        if target.top() < 8:
            target.moveTop(8)

        painter.save()
        clip = QtGui.QPainterPath()
        clip.addRoundedRect(QtCore.QRectF(target), 6, 6)
        painter.setClipPath(clip)
        painter.drawPixmap(QtCore.QRectF(target), pixmap, src)
        painter.restore()
        painter.setPen(QtGui.QPen(ACCENT, 2))
        painter.drawRoundedRect(QtCore.QRectF(target).adjusted(1, 1, -1, -1), 6, 6)
        center = target.center()
        painter.setPen(QtGui.QPen(QtGui.QColor(255, 80, 80, 220), 1))
        painter.drawLine(center.x() - 10, center.y(), center.x() + 10, center.y())
        painter.drawLine(center.x(), center.y() - 10, center.x(), center.y() + 10)

    # ---------- 交互 ----------
    def _selection(self) -> QtCore.QRect | None:
        if self._start is None or self._end is None:
            return None
        rect = QtCore.QRect(self._start, self._end).normalized()
        return rect if rect.width() >= 2 and rect.height() >= 2 else None

    def _screen_at(self, global_pos: QtCore.QPoint) -> tuple[QtGui.QScreen, QtGui.QPixmap] | None:
        for screen, pixmap in self._shots:
            if screen.geometry().contains(global_pos):
                return screen, pixmap
        return None

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self._start = event.globalPosition().toPoint()
            self._end = self._start
            self._mouse = self._start
            self.update()

    def mouseMoveEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        self._mouse = event.globalPosition().toPoint()
        if self._start is not None:
            self._end = self._mouse
        self.update()

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        if event.button() != QtCore.Qt.MouseButton.LeftButton or self._start is None:
            return
        self._end = event.globalPosition().toPoint()
        selection = self._selection()
        if selection is not None and selection.width() >= 6 and selection.height() >= 6:
            self._finish(selection)
        else:
            self._start = None
            self._end = None
            self.update()

    def keyPressEvent(self, event: QtGui.QKeyEvent) -> None:  # noqa: N802
        key = event.key()
        if key == QtCore.Qt.Key.Key_Escape:
            self._cancel()
            return
        if key in (QtCore.Qt.Key.Key_Return, QtCore.Qt.Key.Key_Enter):
            selection = self._selection()
            if selection is not None:
                self._finish(selection)
            return
        step = 10 if event.modifiers() & QtCore.Qt.KeyboardModifier.ShiftModifier else 1
        if key in (
            QtCore.Qt.Key.Key_Left,
            QtCore.Qt.Key.Key_Right,
            QtCore.Qt.Key.Key_Up,
            QtCore.Qt.Key.Key_Down,
        ):
            if self._start is not None:
                if self._end is None:
                    self._end = self._start
                point = QtCore.QPoint(self._end)
                if key == QtCore.Qt.Key.Key_Left:
                    point.setX(point.x() - step)
                elif key == QtCore.Qt.Key.Key_Right:
                    point.setX(point.x() + step)
                elif key == QtCore.Qt.Key.Key_Up:
                    point.setY(point.y() - step)
                else:
                    point.setY(point.y() + step)
                self._end = point
                self.update()
            return
        super().keyPressEvent(event)

    def showEvent(self, event: QtGui.QShowEvent) -> None:  # noqa: N802
        super().showEvent(event)
        self.raise_()
        self.activateWindow()
        self.setFocus(QtCore.Qt.FocusReason.ActiveWindowFocusReason)

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:  # noqa: N802
        if not self._finished:
            self._finished = True
            self.cancelled.emit()
        super().closeEvent(event)

    # ---------- 输出 ----------
    def _finish(self, rect: QtCore.QRect) -> None:
        if self._finished:
            return
        image = self.capture_region(rect)
        self._finished = True
        self.region_selected.emit(image, rect)
        self.close()

    def _cancel(self) -> None:
        if self._finished:
            return
        self._finished = True
        self.cancelled.emit()
        self.close()

    def capture_region(self, rect: QtCore.QRect) -> QtGui.QImage:
        """按全局逻辑坐标裁剪冻结画面，输出带缩放的高清图像。"""
        dpr = 1.0
        for screen, _pixmap in self._shots:
            dpr = max(dpr, screen.devicePixelRatio())
        width = max(1, int(round(rect.width() * dpr)))
        height = max(1, int(round(rect.height() * dpr)))
        canvas = QtGui.QImage(width, height, QtGui.QImage.Format.Format_RGB32)
        canvas.fill(QtGui.QColor("#000000"))
        painter = QtGui.QPainter(canvas)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        for screen, pixmap in self._shots:
            geo = screen.geometry()
            overlap = geo.intersected(rect)
            if overlap.isEmpty():
                continue
            scale_x = pixmap.width() / max(geo.width(), 1)
            scale_y = pixmap.height() / max(geo.height(), 1)
            source = QtCore.QRectF(
                (overlap.x() - geo.x()) * scale_x,
                (overlap.y() - geo.y()) * scale_y,
                overlap.width() * scale_x,
                overlap.height() * scale_y,
            )
            target = QtCore.QRectF(
                (overlap.x() - rect.x()) * dpr,
                (overlap.y() - rect.y()) * dpr,
                overlap.width() * dpr,
                overlap.height() * dpr,
            )
            painter.drawPixmap(target, pixmap, source)
        painter.end()
        return canvas
