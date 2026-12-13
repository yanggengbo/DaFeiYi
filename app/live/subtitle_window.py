"""直播字幕浮层：置顶、透明、锁定点击穿透，可解锁拖动/缩放。

锁定模式（默认）通过 ``WS_EX_TRANSPARENT`` 让整个窗口（包括文字）都不接收
鼠标，直播画面/播放器的点击、拖选、滚动完全不受影响。需要调整位置时，从
托盘或设置页进入编辑模式：窗口边框变为蓝色虚线，可拖动、拖四边/四角缩放；
锁定后恢复点击穿透。
"""
from __future__ import annotations

import ctypes
import logging
import sys
from dataclasses import dataclass

from PySide6 import QtCore, QtGui, QtWidgets

log = logging.getLogger("dafeiyi.live.subtitle")

# Win32 扩展样式
_GWL_EXSTYLE = -20
_WS_EX_NOACTIVATE = 0x08000000
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_LAYERED = 0x00080000
_WS_EX_TRANSPARENT = 0x00000020
_HWND_TOPMOST = -1
_SWP_NOMOVE = 0x0002
_SWP_NOSIZE = 0x0001
_SWP_NOACTIVATE = 0x0010
_SWP_FRAMECHANGED = 0x0020

EDGE_GRIP = 10
MIN_WIDTH = 420
MIN_HEIGHT = 96
MAX_WIDTH = 1600

ACCENT = QtGui.QColor("#5b9dff")
BG = QtGui.QColor(8, 12, 19)
TEXT = QtGui.QColor("#f4f8ff")
TEXT_PREVIOUS = QtGui.QColor("#9fb0c9")
TEXT_SOURCE = QtGui.QColor("#b9c8dd")
TEXT_OUTLINE = QtGui.QColor(0, 0, 0, 190)
STATUS_COLORS = {
    "listening": QtGui.QColor("#66d19e"),
    "loading": QtGui.QColor("#e2b25c"),
    "working": QtGui.QColor("#5b9dff"),
    "paused": QtGui.QColor("#8fa3c0"),
    "error": QtGui.QColor("#ff7b7b"),
    "info": QtGui.QColor("#8fa3c0"),
}

HIT_NONE = 0
HIT_MOVE = 1
HIT_LEFT = 2
HIT_RIGHT = 4
HIT_TOP = 8
HIT_BOTTOM = 16
HIT_RESIZE = HIT_LEFT | HIT_RIGHT | HIT_TOP | HIT_BOTTOM


@dataclass
class SubtitleEntry:
    source: str
    translated: str
    engine: str = ""
    latency: float | None = None


def native_window_platform() -> bool:
    try:
        return sys.platform == "win32" and QtGui.QGuiApplication.platformName() == "windows"
    except Exception:  # noqa: BLE001
        return False


def default_geometry(font_size: int = 26, show_source: bool = True) -> QtCore.QRect:
    """按光标所在屏幕计算默认字幕位置（底部居中）。"""
    app = QtWidgets.QApplication.instance()
    screen = None
    if app is not None:
        try:
            screen = QtGui.QGuiApplication.screenAt(QtGui.QCursor.pos())
        except Exception:  # noqa: BLE001
            screen = None
        if screen is None:
            screen = QtGui.QGuiApplication.primaryScreen()
    if screen is None:
        return QtCore.QRect(320, 720, 960, 168)
    available = screen.availableGeometry()
    width = max(MIN_WIDTH, min(MAX_WIDTH, int(available.width() * 0.72)))
    height = 168 if show_source else 148
    height = max(MIN_HEIGHT, min(260, height))
    x = available.x() + (available.width() - width) // 2
    y = available.bottom() - height - 72
    y = max(available.y() + 16, y)
    return QtCore.QRect(x, y, width, height)


class SubtitleWindow(QtWidgets.QWidget):
    """直播字幕窗。"""

    geometry_changed = QtCore.Signal(QtCore.QRect)
    lock_changed = QtCore.Signal(bool)
    settings_requested = QtCore.Signal()
    close_requested = QtCore.Signal()

    def __init__(
        self,
        *,
        font_size: int = 26,
        opacity: float = 0.72,
        show_source: bool = True,
        show_previous: bool = True,
        locked: bool = True,
        geometry: QtCore.QRect | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.setObjectName("liveSubtitle")
        self._font_size = max(16, min(48, int(font_size)))
        self._opacity = max(0.0, min(1.0, float(opacity)))
        self._show_source = bool(show_source)
        self._show_previous = bool(show_previous)
        self._locked = bool(locked)
        self._status = "正在准备…"
        self._status_level = "loading"
        self._current: SubtitleEntry | None = None
        self._previous: SubtitleEntry | None = None
        self._preview = False
        self._pending_geometry: QtCore.QRect | None = geometry
        self._drag_flags = HIT_NONE
        self._drag_origin_global: QtCore.QPoint | None = None
        self._drag_origin_geometry: QtCore.QRect | None = None
        self._native_applied = False

        self.setWindowFlags(
            QtCore.Qt.WindowType.Tool
            | QtCore.Qt.WindowType.FramelessWindowHint
            | QtCore.Qt.WindowType.WindowStaysOnTopHint
            | QtCore.Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.setMouseTracking(True)
        self.setWindowTitle("大肥译 直播字幕")
        self.setToolTip(
            "直播字幕浮层。锁定后整块区域点击穿透，不挡播放器；"
            "从托盘或设置进入“调整字幕位置”可拖动/缩放。"
        )
        if geometry is not None and not geometry.isEmpty():
            self.setGeometry(self._clamp_geometry(geometry))
        else:
            self.setGeometry(default_geometry(self._font_size, self._show_source))

    # ------------------------------------------------------------------
    # 状态/内容
    # ------------------------------------------------------------------
    @property
    def locked(self) -> bool:
        return self._locked

    @property
    def current(self) -> SubtitleEntry | None:
        return self._current

    @property
    def status_text(self) -> str:
        return self._status

    def trigger_preview(self) -> None:
        """没有字幕内容时展示示例，便于调整位置。"""
        self._preview = True
        if self._current is None:
            self._current = SubtitleEntry(
                source="こんにちは、今日も配信を見てくれてありがとう！",
                translated="大家好，感谢今天也来看直播！",
            )
            self._previous = SubtitleEntry(
                source="このゲーム、本当に面白いですね。",
                translated="这个游戏真的很有意思。",
            )
        self._status = "字幕预览：拖动移动，拖边角缩放，完成后锁定"
        self._status_level = "info"
        self.show()
        self._apply_native_styles()
        self.raise_()
        self.update()

    def push(self, source: str, translated: str, engine: str = "", latency: float | None = None) -> None:
        self._preview = False
        if self._current is not None:
            self._previous = self._current
        self._current = SubtitleEntry(
            source=str(source or ""),
            translated=str(translated or ""),
            engine=str(engine or ""),
            latency=latency,
        )
        self.update()

    def set_status(self, text: str, level: str = "info") -> None:
        self._status = str(text or "")
        self._status_level = level if level in STATUS_COLORS else "info"
        self.update()

    def clear(self) -> None:
        self._current = None
        self._previous = None
        self._preview = False
        self.update()

    def set_style(
        self,
        *,
        font_size: int | None = None,
        opacity: float | None = None,
        show_source: bool | None = None,
        show_previous: bool | None = None,
    ) -> None:
        if font_size is not None:
            self._font_size = max(16, min(48, int(font_size)))
        if opacity is not None:
            self._opacity = max(0.0, min(1.0, float(opacity)))
        if show_source is not None:
            self._show_source = bool(show_source)
        if show_previous is not None:
            self._show_previous = bool(show_previous)
        self.update()

    def set_locked(self, locked: bool, *, emit: bool = True) -> None:
        locked = bool(locked)
        if locked == self._locked:
            self._apply_native_styles()
            self.update()
            return
        self._locked = locked
        self._reset_drag()
        self._apply_native_styles()
        self.setCursor(QtCore.Qt.CursorShape.ArrowCursor)
        self.update()
        if emit:
            self.lock_changed.emit(locked)

    def reset_position(self) -> None:
        self.setGeometry(default_geometry(self._font_size, self._show_source))
        self.geometry_changed.emit(self.geometry())
        self.update()

    # ------------------------------------------------------------------
    # 显示
    # ------------------------------------------------------------------
    def showEvent(self, event: QtGui.QShowEvent) -> None:  # noqa: N802
        super().showEvent(event)
        self._apply_native_styles()
        if not self._on_screen(self.geometry()):
            self.setGeometry(default_geometry(self._font_size, self._show_source))
        self.raise_()

    def _on_screen(self, rect: QtCore.QRect) -> bool:
        for screen in QtGui.QGuiApplication.screens():
            if screen.availableGeometry().intersects(rect):
                return True
        return False

    def _clamp_geometry(self, rect: QtCore.QRect) -> QtCore.QRect:
        result = QtCore.QRect(rect).normalized()
        result.setWidth(max(MIN_WIDTH, min(MAX_WIDTH, result.width())))
        result.setHeight(max(MIN_HEIGHT, min(400, result.height())))
        desktop = self._desktop()
        if desktop.isEmpty():
            return result
        if result.left() < desktop.left():
            result.moveLeft(desktop.left())
        if result.top() < desktop.top():
            result.moveTop(desktop.top())
        if result.right() > desktop.right():
            result.moveRight(desktop.right())
        if result.bottom() > desktop.bottom():
            result.moveBottom(desktop.bottom())
        return result

    @staticmethod
    def _desktop() -> QtCore.QRect:
        union = QtCore.QRect()
        for screen in QtGui.QGuiApplication.screens():
            union = union.united(screen.geometry())
        return union if not union.isEmpty() else QtCore.QRect(0, 0, 1920, 1080)

    # ------------------------------------------------------------------
    # Win32：点击穿透 / 不抢焦点 / 置顶
    # ------------------------------------------------------------------
    def _apply_native_styles(self) -> None:
        if not native_window_platform():
            return
        try:
            user32 = ctypes.windll.user32
            hwnd = int(self.winId())
            if sys.maxsize > 2**32:
                get_long = user32.GetWindowLongPtrW
                set_long = user32.SetWindowLongPtrW
                get_long.restype = ctypes.c_longlong
                set_long.restype = ctypes.c_longlong
                set_long.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_longlong]
            else:  # pragma: no cover - 32 位 Python 兼容
                get_long = user32.GetWindowLongW
                set_long = user32.SetWindowLongW
                get_long.restype = ctypes.c_long
                set_long.restype = ctypes.c_long
                set_long.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
            get_long.argtypes = [ctypes.c_void_p, ctypes.c_int]
            style = int(get_long(ctypes.c_void_p(hwnd), _GWL_EXSTYLE))
            wanted = style | _WS_EX_NOACTIVATE | _WS_EX_TOOLWINDOW | _WS_EX_LAYERED
            if self._locked:
                wanted |= _WS_EX_TRANSPARENT
            else:
                wanted &= ~_WS_EX_TRANSPARENT
            if wanted != style:
                set_long(ctypes.c_void_p(hwnd), _GWL_EXSTYLE, wanted)
            user32.SetWindowPos(
                ctypes.c_void_p(hwnd),
                ctypes.c_void_p(_HWND_TOPMOST),
                0,
                0,
                0,
                0,
                _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE | _SWP_FRAMECHANGED,
            )
            self._native_applied = True
        except Exception:  # noqa: BLE001 - 原生样式失败不影响基本显示
            log.debug("设置直播字幕原生窗口样式失败", exc_info=True)

    # ------------------------------------------------------------------
    # 绘制
    # ------------------------------------------------------------------
    def paintEvent(self, event: QtGui.QPaintEvent) -> None:  # noqa: N802
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QtGui.QPainter.RenderHint.TextAntialiasing)
        painter.setCompositionMode(QtGui.QPainter.CompositionMode.CompositionMode_Source)
        painter.fillRect(self.rect(), QtCore.Qt.GlobalColor.transparent)
        painter.setCompositionMode(
            QtGui.QPainter.CompositionMode.CompositionMode_SourceOver
        )

        rect = QtCore.QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        background = QtGui.QColor(BG)
        background.setAlphaF(self._opacity)
        path = QtGui.QPainterPath()
        path.addRoundedRect(rect, 12, 12)
        painter.fillPath(path, background)

        border = QtGui.QColor(255, 255, 255, 34)
        if not self._locked:
            border = QtGui.QColor(ACCENT)
            border.setAlpha(210)
        pen = QtGui.QPen(border, 1.5 if not self._locked else 1.0)
        if not self._locked:
            pen.setStyle(QtCore.Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.drawRoundedRect(rect, 12, 12)

        # 状态点
        dot = QtCore.QRectF(rect.left() + 12, rect.top() + 12, 7, 7)
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(STATUS_COLORS.get(self._status_level, STATUS_COLORS["info"]))
        painter.drawEllipse(dot)

        content = rect.adjusted(20, 10, -20, -10)
        if self._current is None:
            self._draw_empty(painter, content)
        else:
            self._draw_entry(painter, content, self._current, self._previous)
        if not self._locked:
            self._draw_edit_hint(painter, rect)
        painter.end()

    def _draw_empty(self, painter: QtGui.QPainter, rect: QtCore.QRectF) -> None:
        font = QtGui.QFont("Microsoft YaHei UI")
        font.setPixelSize(15)
        painter.setFont(font)
        painter.setPen(QtGui.QColor("#9fb0c9"))
        status = self._status or "正在准备…"
        metrics = painter.fontMetrics()
        text = metrics.elidedText(status, QtCore.Qt.TextElideMode.ElideRight, int(rect.width()) - 40)
        painter.drawText(
            rect.adjusted(18, 0, 0, 0),
            QtCore.Qt.AlignmentFlag.AlignVCenter | QtCore.Qt.AlignmentFlag.AlignLeft,
            text,
        )

    def _draw_entry(
        self,
        painter: QtGui.QPainter,
        rect: QtCore.QRectF,
        current: SubtitleEntry,
        previous: SubtitleEntry | None,
    ) -> None:
        top = rect.top()
        bottom = rect.bottom()
        # 日文原文（可选，单行）
        if self._show_source and current.source.strip():
            source_font = QtGui.QFont("Microsoft YaHei UI")
            source_font.setPixelSize(13)
            painter.setFont(source_font)
            painter.setPen(TEXT_SOURCE)
            fm = painter.fontMetrics()
            source_text = fm.elidedText(
                current.source.replace("\n", " "),
                QtCore.Qt.TextElideMode.ElideRight,
                int(rect.width()),
            )
            painter.drawText(
                QtCore.QRectF(rect.left(), top, rect.width(), 18),
                QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter,
                source_text,
            )
            top += 20

        # 上一句（可选，单行）
        if self._show_previous and previous is not None and previous.translated.strip():
            prev_font = QtGui.QFont("Microsoft YaHei UI")
            prev_font.setPixelSize(16)
            painter.setFont(prev_font)
            painter.setPen(TEXT_PREVIOUS)
            fm = painter.fontMetrics()
            prev_text = fm.elidedText(
                previous.translated.replace("\n", " "),
                QtCore.Qt.TextElideMode.ElideRight,
                int(rect.width()),
            )
            painter.drawText(
                QtCore.QRectF(rect.left(), top, rect.width(), 22),
                QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter,
                prev_text,
            )
            top += 24

        current_rect = QtCore.QRectF(rect.left(), top, rect.width(), max(24.0, bottom - top))
        size = self._fit_font_size(current.translated, current_rect, self._font_size)
        font = QtGui.QFont("Microsoft YaHei UI")
        font.setPixelSize(size)
        font.setWeight(QtGui.QFont.Weight.DemiBold)
        text = current.translated
        if not text.strip():
            text = "（译文为空）"
        # 极端长句：在最小字号仍放不下时加省略号
        text = self._truncate_to_fit(text, font, current_rect)
        self._draw_outlined_text(painter, current_rect, text, font)

    def _fit_font_size(self, text: str, rect: QtCore.QRectF, maximum: int) -> int:
        minimum = 16
        for size in range(maximum, minimum - 1, -1):
            font = QtGui.QFont("Microsoft YaHei UI")
            font.setPixelSize(size)
            font.setWeight(QtGui.QFont.Weight.DemiBold)
            if self._text_height(text, font, rect.width()) <= rect.height():
                return size
        return minimum

    @staticmethod
    def _text_height(text: str, font: QtGui.QFont, width: float) -> float:
        layout = QtGui.QTextLayout(text, font)
        option = QtGui.QTextOption()
        option.setWrapMode(QtGui.QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(option)
        layout.beginLayout()
        height = 0.0
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(max(10.0, width))
            height += line.height()
        layout.endLayout()
        return height

    def _truncate_to_fit(self, text: str, font: QtGui.QFont, rect: QtCore.QRectF) -> str:
        if self._text_height(text, font, rect.width()) <= rect.height():
            return text
        # 二分查找能放下的长度，末尾加省略号
        low, high = 0, len(text)
        best = "…"
        while low <= high:
            middle = (low + high) // 2
            candidate = text[:middle].rstrip() + "…"
            if self._text_height(candidate, font, rect.width()) <= rect.height():
                best = candidate
                low = middle + 1
            else:
                high = middle - 1
        return best

    def _draw_outlined_text(
        self,
        painter: QtGui.QPainter,
        rect: QtCore.QRectF,
        text: str,
        font: QtGui.QFont,
    ) -> None:
        layout = QtGui.QTextLayout(text, font)
        option = QtGui.QTextOption()
        option.setWrapMode(QtGui.QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(option)
        layout.beginLayout()
        y = 0.0
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(max(10.0, rect.width()))
            line.setPosition(QtCore.QPointF(0.0, y))
            y += line.height()
        layout.endLayout()

        painter.save()
        painter.setClipRect(rect)
        painter.setFont(font)
        origin = rect.topLeft()
        outline = QtGui.QPen(TEXT_OUTLINE, 2.2)
        painter.setPen(outline)
        for dx, dy in ((-1.2, 0), (1.2, 0), (0, -1.2), (0, 1.2)):
            layout.draw(painter, origin + QtCore.QPointF(dx, dy))
        painter.setPen(TEXT)
        layout.draw(painter, origin)
        painter.restore()

    def _draw_edit_hint(self, painter: QtGui.QPainter, rect: QtCore.QRectF) -> None:
        text = "拖动移动 · 拖边/角缩放 · 托盘可锁定"
        font = QtGui.QFont("Microsoft YaHei UI")
        font.setPixelSize(11)
        painter.setFont(font)
        fm = painter.fontMetrics()
        width = min(int(rect.width()) - 30, fm.horizontalAdvance(text) + 18)
        hint = QtCore.QRectF(rect.right() - width - 10, rect.top() + 5, width, 20)
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(QtGui.QColor(13, 19, 30, 220))
        painter.drawRoundedRect(hint, 6, 6)
        painter.setPen(QtGui.QColor("#dbe9ff"))
        painter.drawText(hint, QtCore.Qt.AlignmentFlag.AlignCenter, text)

    # ------------------------------------------------------------------
    # 鼠标：编辑模式移动/缩放
    # ------------------------------------------------------------------
    def _hit_test(self, local: QtCore.QPoint) -> int:
        if self._locked:
            return HIT_NONE
        rect = self.rect()
        x, y = local.x(), local.y()
        flags = HIT_NONE
        if x <= EDGE_GRIP:
            flags |= HIT_LEFT
        if x >= rect.width() - EDGE_GRIP:
            flags |= HIT_RIGHT
        if y <= EDGE_GRIP:
            flags |= HIT_TOP
        if y >= rect.height() - EDGE_GRIP:
            flags |= HIT_BOTTOM
        return flags or HIT_MOVE

    @staticmethod
    def _cursor_for(flags: int) -> QtCore.Qt.CursorShape:
        if flags == HIT_NONE:
            return QtCore.Qt.CursorShape.ArrowCursor
        if flags == HIT_MOVE:
            return QtCore.Qt.CursorShape.SizeAllCursor
        horizontal = bool(flags & (HIT_LEFT | HIT_RIGHT))
        vertical = bool(flags & (HIT_TOP | HIT_BOTTOM))
        if horizontal and vertical:
            if flags in (HIT_LEFT | HIT_TOP, HIT_RIGHT | HIT_BOTTOM):
                return QtCore.Qt.CursorShape.SizeFDiagCursor
            return QtCore.Qt.CursorShape.SizeBDiagCursor
        if horizontal:
            return QtCore.Qt.CursorShape.SizeHorCursor
        return QtCore.Qt.CursorShape.SizeVerCursor

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        if self._locked or event.button() != QtCore.Qt.MouseButton.LeftButton:
            event.ignore()
            return
        flags = self._hit_test(event.position().toPoint())
        if flags == HIT_NONE:
            event.ignore()
            return
        self._drag_flags = flags
        self._drag_origin_global = event.globalPosition().toPoint()
        self._drag_origin_geometry = QtCore.QRect(self.geometry())
        self.setCursor(self._cursor_for(flags))
        event.accept()

    def mouseMoveEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        if self._locked:
            return
        if self._drag_origin_global is None or self._drag_origin_geometry is None:
            self.setCursor(self._cursor_for(self._hit_test(event.position().toPoint())))
            return
        delta = event.globalPosition().toPoint() - self._drag_origin_global
        desktop = self._desktop()
        if self._drag_flags & HIT_RESIZE:
            new_rect = self._resize_rect(self._drag_origin_geometry, self._drag_flags, delta, desktop)
        else:
            new_rect = self._move_rect(self._drag_origin_geometry, delta, desktop)
        if new_rect != self.geometry():
            self.setGeometry(new_rect)
            self.update()
        event.accept()

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        if self._drag_origin_global is not None:
            self.geometry_changed.emit(QtCore.QRect(self.geometry()))
        self._reset_drag()
        if not self._locked:
            self.setCursor(self._cursor_for(self._hit_test(event.position().toPoint())))
        event.accept()

    def _reset_drag(self) -> None:
        self._drag_flags = HIT_NONE
        self._drag_origin_global = None
        self._drag_origin_geometry = None

    @staticmethod
    def _move_rect(origin: QtCore.QRect, delta: QtCore.QPoint, desktop: QtCore.QRect) -> QtCore.QRect:
        rect = QtCore.QRect(origin).translated(delta)
        if desktop.isEmpty():
            return rect
        if rect.left() < desktop.left():
            rect.moveLeft(desktop.left())
        if rect.top() < desktop.top():
            rect.moveTop(desktop.top())
        if rect.right() > desktop.right():
            rect.moveRight(desktop.right())
        if rect.bottom() > desktop.bottom():
            rect.moveBottom(desktop.bottom())
        return rect

    @staticmethod
    def _resize_rect(
        origin: QtCore.QRect,
        flags: int,
        delta: QtCore.QPoint,
        desktop: QtCore.QRect,
    ) -> QtCore.QRect:
        rect = QtCore.QRect(origin)
        dx, dy = delta.x(), delta.y()
        if flags & HIT_LEFT:
            new_left = max(desktop.left(), min(rect.left() + dx, rect.right() - MIN_WIDTH + 1))
            rect.setLeft(new_left)
        if flags & HIT_RIGHT:
            new_right = min(desktop.right(), max(rect.right() + dx, rect.left() + MIN_WIDTH - 1))
            rect.setRight(new_right)
        if flags & HIT_TOP:
            new_top = max(desktop.top(), min(rect.top() + dy, rect.bottom() - MIN_HEIGHT + 1))
            rect.setTop(new_top)
        if flags & HIT_BOTTOM:
            new_bottom = min(desktop.bottom(), max(rect.bottom() + dy, rect.top() + MIN_HEIGHT - 1))
            rect.setBottom(new_bottom)
        rect.setWidth(min(MAX_WIDTH, rect.width()))
        return rect

    def contextMenuEvent(self, event: QtGui.QContextMenuEvent) -> None:  # noqa: N802
        if self._locked:
            event.ignore()
            return
        menu = QtWidgets.QMenu(self)
        lock = menu.addAction("锁定字幕（恢复点击穿透）")
        reset = menu.addAction("重置位置")
        menu.addSeparator()
        settings = menu.addAction("直播字幕设置…")
        close = menu.addAction("关闭字幕")
        chosen = menu.exec(event.globalPos())
        if chosen is lock:
            self.set_locked(True)
        elif chosen is reset:
            self.reset_position()
        elif chosen is settings:
            self.settings_requested.emit()
        elif chosen is close:
            self.close_requested.emit()
        event.accept()
