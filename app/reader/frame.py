"""阅读模式可视化捕获框：把“正在翻译哪一块画面”直接画在屏幕上。

窗口是一个半透明置顶小窗口，只在四周的“边框环”里绘制像素，捕获区内部
完全透明。Windows 对分层窗口（WS_EX_LAYERED + 逐像素 alpha）的命中测试
是按 alpha 进行的：alpha=0 的像素会让鼠标事件直接落到下面的阅读软件，
所以框内点击、拖选文字、滚动都不会被打断；而边框环和四角不透明，
可以按住拖动 / 缩放捕获区。

交互：
- 拖动边框环：移动捕获区（框内点击穿透）；
- 拖动四条边 / 四个角：缩放捕获区；
- 按住 ``Alt`` 在框内任意位置拖动：同样移动捕获区（此时框内临时变为可交互）；
- 右键边框环：重新框选 / 隐藏捕获框 / 关闭阅读模式。

拖动/缩放时暂停画面检测，松手后自动重新开始，并立即翻译新画面。
"""
from __future__ import annotations

import ctypes
import logging
import sys

from PySide6 import QtCore, QtGui, QtWidgets

log = logging.getLogger("dafeiyi.reader.frame")

#: 边框环宽度：捕获区之外的一圈，所有绘制/交互都发生在这里
FRAME_PAD = 22
#: 交互缩放时允许的最小捕获区（太小 OCR 没有意义）
MIN_FRAME_WIDTH = 80
MIN_FRAME_HEIGHT = 60
#: 绝对下限：和控制器接受的最小监测区域保持一致
MIN_ABS_FRAME_WIDTH = 24
MIN_ABS_FRAME_HEIGHT = 16
#: 四角缩放热区
CORNER_GRIP = 22
#: 四边缩放热区（从外边缘往里数）
EDGE_GRIP = 7

HIT_NONE = 0
HIT_MOVE = 1
HIT_LEFT = 2
HIT_RIGHT = 4
HIT_TOP = 8
HIT_BOTTOM = 16
HIT_RESIZE = HIT_LEFT | HIT_RIGHT | HIT_TOP | HIT_BOTTOM

ACCENT = QtGui.QColor("#5b9dff")
ACCENT_PAUSED = QtGui.QColor("#e2b25c")
RING_FILL = QtGui.QColor(20, 30, 48, 66)
LABEL_BG = QtGui.QColor(13, 19, 30, 214)

_VK_MENU = 0x12
_GWL_EXSTYLE = -20
_WS_EX_NOACTIVATE = 0x08000000
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_LAYERED = 0x00080000
_HWND_TOPMOST = -1
_SWP_NOMOVE = 0x0002
_SWP_NOSIZE = 0x0001
_SWP_NOACTIVATE = 0x0010


# ============================================================================
# 纯几何逻辑（便于单元测试）
# ============================================================================
def virtual_desktop() -> QtCore.QRect:
    """所有显示器拼成的虚拟桌面矩形（逻辑像素）。"""
    union = QtCore.QRect()
    for screen in QtGui.QGuiApplication.screens():
        union = union.united(screen.geometry())
    return union if not union.isEmpty() else QtCore.QRect(0, 0, 1280, 720)


def frame_outer_rect(region: QtCore.QRect, pad: int = FRAME_PAD) -> QtCore.QRect:
    """捕获区 + 边框环 之后，捕获框窗口应占的外接矩形。"""
    rect = QtCore.QRect(region).normalized()
    if rect.isEmpty():
        return QtCore.QRect()
    return rect.adjusted(-pad, -pad, pad, pad)


def frame_hit_test(
    region: QtCore.QRect,
    global_pos: QtCore.QPoint,
    pad: int = FRAME_PAD,
    corner: int = CORNER_GRIP,
    edge: int = EDGE_GRIP,
) -> int:
    """判断屏幕坐标 ``global_pos`` 落在捕获框的哪个交互区域。

    返回 ``HIT_MOVE`` / ``HIT_LEFT|HIT_TOP`` 之类的位掩码；捕获区内部与框外
    都返回 ``HIT_NONE``（内部要穿透给下面的窗口）。
    """
    region = QtCore.QRect(region)
    if region.isEmpty():
        return HIT_NONE
    outer = frame_outer_rect(region, pad)
    if not outer.contains(global_pos) or region.contains(global_pos):
        return HIT_NONE
    left = global_pos.x() - outer.left()
    right = outer.right() - global_pos.x()
    top = global_pos.y() - outer.top()
    bottom = outer.bottom() - global_pos.y()
    corner = max(1, int(corner))
    edge = max(1, int(edge))
    if left <= corner and top <= corner:
        return HIT_LEFT | HIT_TOP
    if right <= corner and top <= corner:
        return HIT_RIGHT | HIT_TOP
    if right <= corner and bottom <= corner:
        return HIT_RIGHT | HIT_BOTTOM
    if left <= corner and bottom <= corner:
        return HIT_LEFT | HIT_BOTTOM
    flags = HIT_NONE
    if left <= edge:
        flags |= HIT_LEFT
    if right <= edge:
        flags |= HIT_RIGHT
    if top <= edge:
        flags |= HIT_TOP
    if bottom <= edge:
        flags |= HIT_BOTTOM
    return flags or HIT_MOVE


def cursor_for_flags(flags: int) -> QtCore.Qt.CursorShape:
    """交互区域对应的鼠标指针形状。"""
    flags = int(flags)
    if flags == HIT_NONE:
        return QtCore.Qt.CursorShape.ArrowCursor
    if flags == HIT_MOVE:
        return QtCore.Qt.CursorShape.SizeAllCursor
    horizontal = bool(flags & (HIT_LEFT | HIT_RIGHT))
    vertical = bool(flags & (HIT_TOP | HIT_BOTTOM))
    if horizontal and vertical:
        corner = flags & HIT_RESIZE
        # 左上/右下用 ↘↖ 对角，右上/左下用 ↗↙ 对角
        if corner in (HIT_LEFT | HIT_TOP, HIT_RIGHT | HIT_BOTTOM):
            return QtCore.Qt.CursorShape.SizeFDiagCursor
        return QtCore.Qt.CursorShape.SizeBDiagCursor
    if horizontal:
        return QtCore.Qt.CursorShape.SizeHorCursor
    if vertical:
        return QtCore.Qt.CursorShape.SizeVerCursor
    return QtCore.Qt.CursorShape.ArrowCursor


def clamp_region_inside(region: QtCore.QRect, desktop: QtCore.QRect) -> QtCore.QRect:
    """整体平移捕获区，保证它完整落在桌面范围内。"""
    rect = QtCore.QRect(region).normalized()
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
    # 屏幕比捕获区还小时（极端情况），至少让左上角可见
    if rect.left() < desktop.left():
        rect.moveLeft(desktop.left())
    if rect.top() < desktop.top():
        rect.moveTop(desktop.top())
    return rect


def move_region(
    region: QtCore.QRect, delta: QtCore.QPoint, desktop: QtCore.QRect
) -> QtCore.QRect:
    rect = QtCore.QRect(region).translated(int(delta.x()), int(delta.y()))
    return clamp_region_inside(rect, desktop)


def resize_region(
    region: QtCore.QRect,
    flags: int,
    delta: QtCore.QPoint,
    desktop: QtCore.QRect,
    *,
    min_width: int = MIN_FRAME_WIDTH,
    min_height: int = MIN_FRAME_HEIGHT,
) -> QtCore.QRect:
    """按拖动的边/角缩放捕获区，并限制在桌面内、不小于最小尺寸。"""
    rect = QtCore.QRect(region)
    flags = int(flags) & HIT_RESIZE
    if rect.isEmpty() or not flags:
        return rect
    dx = int(delta.x())
    dy = int(delta.y())
    min_w = max(8, min(int(min_width), max(desktop.width(), 8)))
    min_h = max(8, min(int(min_height), max(desktop.height(), 8)))
    # 已经比“推荐最小尺寸”还小的区域允许继续缩小到绝对下限，避免拖不动
    keep_w = min_w if rect.width() >= min_w else min(MIN_ABS_FRAME_WIDTH, rect.width())
    keep_h = min_h if rect.height() >= min_h else min(MIN_ABS_FRAME_HEIGHT, rect.height())
    keep_w = max(8, keep_w)
    keep_h = max(8, keep_h)
    if flags & HIT_LEFT:
        rect.setLeft(
            max(desktop.left(), min(rect.left() + dx, rect.right() - (keep_w - 1)))
        )
    if flags & HIT_RIGHT:
        rect.setRight(
            min(desktop.right(), max(rect.right() + dx, rect.left() + (keep_w - 1)))
        )
    if flags & HIT_TOP:
        rect.setTop(
            max(desktop.top(), min(rect.top() + dy, rect.bottom() - (keep_h - 1)))
        )
    if flags & HIT_BOTTOM:
        rect.setBottom(
            min(desktop.bottom(), max(rect.bottom() + dy, rect.top() + (keep_h - 1)))
        )
    return rect


def region_after_drag(
    region: QtCore.QRect,
    flags: int,
    delta: QtCore.QPoint,
    desktop: QtCore.QRect,
    *,
    min_width: int = MIN_FRAME_WIDTH,
    min_height: int = MIN_FRAME_HEIGHT,
) -> QtCore.QRect:
    """拖动过程中根据起始区域 + 总位移计算新的捕获区。"""
    if int(flags) & HIT_RESIZE:
        return resize_region(
            region,
            flags,
            delta,
            desktop,
            min_width=min_width,
            min_height=min_height,
        )
    if int(flags) & HIT_MOVE:
        return move_region(region, delta, desktop)
    return QtCore.QRect(region)


# ============================================================================
# 窗口
# ============================================================================
def native_window_platform() -> bool:
    """是否运行在真实 Windows 窗口系统（离屏测试时不碰 Win32 API）。"""
    try:
        return sys.platform == "win32" and QtGui.QGuiApplication.platformName() == "windows"
    except Exception:  # noqa: BLE001 - 平台判断失败按非原生处理
        return False


class CaptureFrame(QtWidgets.QWidget):
    """阅读模式的可视化捕获框（框内点击穿透）。"""

    region_changed = QtCore.Signal(QtCore.QRect)
    adjusting_changed = QtCore.Signal(bool)
    visibility_changed = QtCore.Signal(bool)
    reselect_requested = QtCore.Signal()
    close_requested = QtCore.Signal()

    def __init__(self, *, pad: int = FRAME_PAD, parent=None):
        super().__init__(parent)
        self.setObjectName("captureFrame")
        self._pad = max(12, int(pad))
        self._region = QtCore.QRect()
        self._status = "监测中：等待画面变化…"
        self._count = 0
        self._paused = False
        self._active = False
        self._hover_flags = HIT_NONE
        self._drag_flags = HIT_NONE
        self._drag_origin_region: QtCore.QRect | None = None
        self._drag_origin_global: QtCore.QPoint | None = None
        self._dragging = False
        self._drag_started = False
        self._alt_mode = False
        self._dash_offset = 0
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
        self.setWindowTitle("大肥译 捕获框")
        self.setToolTip(
            "蓝框就是正在翻译的屏幕区域（框内点击会直接穿透给下面的软件）。\n"
            "拖动边框环移动，拖动四边/四角缩放；按住 Alt 可在框内任意位置拖动。\n"
            "右键边框环可重新框选、隐藏捕获框或关闭阅读模式。"
        )

        self._ants_timer = QtCore.QTimer(self)
        self._ants_timer.setInterval(110)
        self._ants_timer.setTimerType(QtCore.Qt.TimerType.CoarseTimer)
        self._ants_timer.timeout.connect(self._advance_ants)
        self._alt_timer = QtCore.QTimer(self)
        self._alt_timer.setInterval(110)
        self._alt_timer.timeout.connect(self._poll_alt)

    # ------------------------------------------------------------------
    # 属性 / 状态
    # ------------------------------------------------------------------
    @property
    def region(self) -> QtCore.QRect:
        return QtCore.QRect(self._region)

    @property
    def paused(self) -> bool:
        return self._paused

    @property
    def adjusting(self) -> bool:
        return self._dragging

    @property
    def alt_mode(self) -> bool:
        return self._alt_mode

    @property
    def status_text(self) -> str:
        return self._status

    @property
    def count(self) -> int:
        return self._count

    def set_region(self, region: QtCore.QRect) -> None:
        rect = QtCore.QRect(region).normalized()
        if rect.isEmpty():
            return
        geometry = frame_outer_rect(rect, self._pad)
        changed = rect != self._region
        self._region = rect
        if self.geometry() != geometry:
            self.setGeometry(geometry)
        if changed:
            self.update()

    def set_active(self, active: bool) -> None:
        active = bool(active)
        if active == self._active:
            self._sync_animation()
            return
        self._active = active
        self._sync_animation()
        self.update()

    def set_paused(self, paused: bool) -> None:
        paused = bool(paused)
        if paused == self._paused:
            return
        self._paused = paused
        self._sync_animation()
        self.update()

    def set_status(self, text: str) -> None:
        text = str(text or "")
        if text == self._status:
            return
        self._status = text
        self.update()

    def set_count(self, count: int) -> None:
        count = max(0, int(count))
        if count == self._count:
            return
        self._count = count
        self.update()

    def set_alt_mode(self, active: bool) -> None:
        """按住 Alt 时把框内也变成可交互（否则框内点击会穿透）。"""
        active = bool(active)
        if active == self._alt_mode:
            return
        self._alt_mode = active
        self.update()

    def refresh(self) -> None:
        """重新显示/置顶（面板切换显示、区域变化后调用）。"""
        if not self.isVisible():
            return
        self._apply_native_styles()
        self.raise_()
        self.update()

    # ------------------------------------------------------------------
    # 显示 / 隐藏
    # ------------------------------------------------------------------
    def showEvent(self, event: QtGui.QShowEvent) -> None:  # noqa: N802
        super().showEvent(event)
        self._apply_native_styles()
        self._sync_animation()
        if native_window_platform():
            self._alt_timer.start()
        self.raise_()

    def hideEvent(self, event: QtGui.QHideEvent) -> None:  # noqa: N802
        super().hideEvent(event)
        self._ants_timer.stop()
        self._alt_timer.stop()
        self.set_alt_mode(False)
        self._reset_drag()

    def _sync_animation(self) -> None:
        if not self.isVisible() or not self._active or self._paused:
            self._ants_timer.stop()
        elif not self._ants_timer.isActive():
            self._ants_timer.start()

    def _advance_ants(self) -> None:
        if self._paused or not self._active:
            return
        self._dash_offset = (self._dash_offset + 1) % 16
        self.update()

    def _apply_native_styles(self) -> None:
        """确保窗口不抢焦点、不占任务栏、始终置顶。"""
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
            if wanted != style:
                set_long(ctypes.c_void_p(hwnd), _GWL_EXSTYLE, wanted)
            user32.SetWindowPos(
                ctypes.c_void_p(hwnd),
                ctypes.c_void_p(_HWND_TOPMOST),
                0,
                0,
                0,
                0,
                _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE,
            )
            self._native_applied = True
        except Exception:  # noqa: BLE001 - 原生样式失败不影响基本显示
            log.debug("设置捕获框原生窗口样式失败", exc_info=True)

    # ------------------------------------------------------------------
    # 绘制
    # ------------------------------------------------------------------
    def _inner_local(self) -> QtCore.QRect:
        return self._region.translated(-self.geometry().topLeft())

    def _accent(self) -> QtGui.QColor:
        return ACCENT_PAUSED if self._paused else ACCENT

    def _label_text(self) -> str:
        if self._dragging:
            state = "调整捕获区"
        elif self._paused:
            state = "已暂停"
        else:
            state = "阅读捕获区"
        parts = [state, f"{self._region.width()} × {self._region.height()}"]
        if self._count > 0:
            parts.append(f"第 {self._count} 段")
        status = " ".join(str(self._status or "").split())
        if status and status not in ("已暂停",):
            parts.append(status)
        return "  ·  ".join(parts)

    def _label_rect(
        self, painter: QtGui.QPainter, text: str
    ) -> tuple[QtCore.QRect, str]:
        metrics = painter.fontMetrics()
        max_width = max(80, self.width() - 12)
        text = metrics.elidedText(text, QtCore.Qt.TextElideMode.ElideRight, max_width - 16)
        width = min(max_width, metrics.horizontalAdvance(text) + 18)
        height = min(metrics.height() + 5, max(14, self._pad - 3))
        global_top = self.geometry().top()
        if global_top >= 0:
            y = max(1, (self._pad - height) // 2)
        else:  # 捕获区贴着屏幕顶部时，标签放到下方边框环
            y = self.height() - self._pad + max(1, (self._pad - height) // 2)
        return QtCore.QRect(6, y, width, height), text

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:  # noqa: N802
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        # 先把整块窗口清成完全透明：保证捕获区内 alpha=0，鼠标事件能穿透
        painter.setCompositionMode(QtGui.QPainter.CompositionMode.CompositionMode_Source)
        painter.fillRect(self.rect(), QtCore.Qt.GlobalColor.transparent)
        painter.setCompositionMode(
            QtGui.QPainter.CompositionMode.CompositionMode_SourceOver
        )
        if self._region.isEmpty() or self.width() <= 0 or self.height() <= 0:
            return

        inner = self._inner_local()
        accent = self._accent()
        ring = QtGui.QPainterPath()
        ring.setFillRule(QtCore.Qt.FillRule.OddEvenFill)
        ring.addRect(QtCore.QRectF(self.rect()))
        ring.addRect(QtCore.QRectF(inner))
        painter.fillPath(ring, RING_FILL)
        if self._hover_flags & HIT_MOVE and not self._dragging:
            painter.fillPath(ring, QtGui.QColor(accent.red(), accent.green(), accent.blue(), 26))
        if self._alt_mode and not self._dragging:
            # 按住 Alt：框内临时变成可交互层，并给出提示
            painter.fillRect(inner, QtGui.QColor(accent.red(), accent.green(), accent.blue(), 16))
            self._draw_alt_hint(painter, inner)

        # 内边界线画在捕获区外侧，绝不污染被抓取的一像素
        painter.setPen(QtGui.QPen(accent, 2))
        painter.drawRect(inner.adjusted(-2, -2, 2, 2))

        # 边框环外沿
        outer_border = QtGui.QColor(accent)
        outer_border.setAlpha(210)
        painter.setPen(QtGui.QPen(outer_border, 1))
        painter.drawRect(self.rect().adjusted(0, 0, -1, -1))

        # 四角加粗括号
        self._draw_corner_brackets(painter, inner, accent)
        # 悬停的边高亮
        self._draw_hover_edges(painter, accent)
        # 动态虚线（marching ants）
        self._draw_marching_ants(painter, inner, accent)
        # 左上角状态标签
        self._draw_label(painter, accent)

    def _draw_corner_brackets(
        self, painter: QtGui.QPainter, inner: QtCore.QRect, accent: QtGui.QColor
    ) -> None:
        color = QtGui.QColor(accent)
        color.setAlpha(235)
        pen = QtGui.QPen(color, 3)
        pen.setCapStyle(QtCore.Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        length = 14
        gap = 7
        left_x = inner.left() - gap - length
        right_x = inner.right() + gap
        top_y = inner.top() - gap
        bottom_y = inner.bottom() + gap
        painter.drawLine(left_x, top_y, left_x + length, top_y)
        painter.drawLine(left_x, top_y, left_x, top_y + length)
        painter.drawLine(right_x, top_y, right_x - length, top_y)
        painter.drawLine(right_x, top_y, right_x, top_y + length)
        painter.drawLine(left_x, bottom_y, left_x + length, bottom_y)
        painter.drawLine(left_x, bottom_y, left_x, bottom_y - length)
        painter.drawLine(right_x, bottom_y, right_x - length, bottom_y)
        painter.drawLine(right_x, bottom_y, right_x, bottom_y - length)

    def _draw_hover_edges(self, painter: QtGui.QPainter, accent: QtGui.QColor) -> None:
        if self._dragging:
            flags = self._drag_flags
        else:
            flags = self._hover_flags
        if not flags & HIT_RESIZE:
            return
        color = QtGui.QColor(accent)
        color.setAlpha(200)
        painter.setPen(QtGui.QPen(color, 3))
        rect = self.rect().adjusted(2, 2, -3, -3)
        margin = CORNER_GRIP
        if flags & HIT_LEFT:
            painter.drawLine(rect.left(), rect.top() + margin, rect.left(), rect.bottom() - margin)
        if flags & HIT_RIGHT:
            painter.drawLine(rect.right(), rect.top() + margin, rect.right(), rect.bottom() - margin)
        if flags & HIT_TOP:
            painter.drawLine(rect.left() + margin, rect.top(), rect.right() - margin, rect.top())
        if flags & HIT_BOTTOM:
            painter.drawLine(
                rect.left() + margin, rect.bottom(), rect.right() - margin, rect.bottom()
            )

    def _draw_marching_ants(
        self, painter: QtGui.QPainter, inner: QtCore.QRect, accent: QtGui.QColor
    ) -> None:
        ants = inner.adjusted(-5, -5, 5, 5)
        base = QtGui.QColor(accent)
        base.setAlpha(190)
        painter.setPen(QtGui.QPen(base, 1))
        painter.drawRect(ants)
        if not self._active or self._paused:
            return
        pen = QtGui.QPen(QtGui.QColor(255, 255, 255, 205), 1)
        pen.setStyle(QtCore.Qt.PenStyle.DashLine)
        pen.setDashPattern([3.0, 3.0])
        pen.setDashOffset(float(self._dash_offset))
        painter.setPen(pen)
        painter.drawRect(ants)

    def _draw_label(self, painter: QtGui.QPainter, accent: QtGui.QColor) -> None:
        font = QtGui.QFont("Microsoft YaHei UI")
        font.setPixelSize(11)
        painter.setFont(font)
        rect, text = self._label_rect(painter, self._label_text())
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(LABEL_BG)
        painter.drawRoundedRect(rect, 7, 7)
        border = QtGui.QColor(accent)
        border.setAlpha(170)
        painter.setPen(QtGui.QPen(border, 1))
        painter.drawRoundedRect(rect.adjusted(0, 0, -1, -1), 6, 6)
        painter.setPen(QtGui.QColor("#e8f1ff"))
        painter.drawText(
            rect.adjusted(9, 0, -9, 0),
            QtCore.Qt.AlignmentFlag.AlignVCenter | QtCore.Qt.AlignmentFlag.AlignLeft,
            text,
        )

    def _draw_alt_hint(self, painter: QtGui.QPainter, inner: QtCore.QRect) -> None:
        if not self._alt_mode:
            return
        text = "按住 Alt 拖动：移动捕获框"
        font = QtGui.QFont("Microsoft YaHei UI")
        font.setPixelSize(12)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        width = min(metrics.horizontalAdvance(text) + 24, max(80, inner.width() - 24))
        height = metrics.height() + 10
        rect = QtCore.QRect(0, 0, width, height)
        rect.moveCenter(inner.center())
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(LABEL_BG)
        painter.drawRoundedRect(rect, 8, 8)
        painter.setPen(QtGui.QColor("#dbe9ff"))
        painter.drawText(rect, QtCore.Qt.AlignmentFlag.AlignCenter, text)

    # ------------------------------------------------------------------
    # 命中 / 交互
    # ------------------------------------------------------------------
    def _hit_flags_local(self, local_pos: QtCore.QPoint) -> int:
        if self._region.isEmpty():
            return HIT_NONE
        global_pos = self.mapToGlobal(local_pos)
        flags = frame_hit_test(self._region, global_pos, self._pad)
        if flags == HIT_NONE and self._alt_mode and self._region.contains(global_pos):
            return HIT_MOVE
        return flags

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        if event.button() != QtCore.Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        flags = self._hit_flags_local(event.position().toPoint())
        if flags == HIT_NONE:
            super().mousePressEvent(event)
            return
        self._drag_flags = flags
        self._drag_origin_region = QtCore.QRect(self._region)
        self._drag_origin_global = event.globalPosition().toPoint()
        self._dragging = True
        self._drag_started = False
        event.accept()

    def mouseMoveEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        global_pos = event.globalPosition().toPoint()
        if self._dragging and self._drag_origin_region is not None:
            origin = self._drag_origin_global or global_pos
            delta = global_pos - origin
            if not self._drag_started:
                if delta.manhattanLength() < 2:
                    return
                self._drag_started = True
                self.adjusting_changed.emit(True)
            desktop = virtual_desktop()
            new_region = region_after_drag(
                self._drag_origin_region, self._drag_flags, delta, desktop
            )
            if new_region != self._region:
                self.set_region(new_region)
                self.set_status("正在调整捕获区…")
            event.accept()
            return
        flags = self._hit_flags_local(event.position().toPoint())
        if flags != self._hover_flags:
            self._hover_flags = flags
            self.setCursor(cursor_for_flags(flags))
            self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        if event.button() == QtCore.Qt.MouseButton.LeftButton and self._dragging:
            started = self._drag_started
            origin = self._drag_origin_region
            current = QtCore.QRect(self._region)
            self._reset_drag()
            if started:
                self.adjusting_changed.emit(False)
                if origin is not None and current != origin:
                    self.set_status("捕获区已更新，等待画面稳定…")
                    self.region_changed.emit(QtCore.QRect(current))
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _reset_drag(self) -> None:
        self._dragging = False
        self._drag_started = False
        self._drag_flags = HIT_NONE
        self._drag_origin_region = None
        self._drag_origin_global = None

    def leaveEvent(self, event: QtCore.QEvent) -> None:  # noqa: N802
        if not self._dragging and self._hover_flags != HIT_NONE:
            self._hover_flags = HIT_NONE
            self.setCursor(QtCore.Qt.CursorShape.ArrowCursor)
            self.update()
        super().leaveEvent(event)

    def _build_context_menu(
        self,
    ) -> tuple[QtWidgets.QMenu, QtGui.QAction, QtGui.QAction, QtGui.QAction]:
        menu = QtWidgets.QMenu(self)
        act_reselect = menu.addAction("重新框选捕获区域")
        act_hide = menu.addAction("隐藏捕获框")
        menu.addSeparator()
        act_close = menu.addAction("关闭阅读模式")
        return menu, act_reselect, act_hide, act_close

    def contextMenuEvent(self, event: QtGui.QContextMenuEvent) -> None:  # noqa: N802
        menu, act_reselect, act_hide, act_close = self._build_context_menu()
        chosen = menu.exec(event.globalPos())
        if chosen is act_reselect:
            self.reselect_requested.emit()
        elif chosen is act_hide:
            self.visibility_changed.emit(False)
        elif chosen is act_close:
            self.close_requested.emit()

    # ------------------------------------------------------------------
    # Alt 拖动检测
    # ------------------------------------------------------------------
    def _poll_alt(self) -> None:
        if not self.isVisible():
            return
        try:
            down = bool(ctypes.windll.user32.GetAsyncKeyState(_VK_MENU) & 0x8000)
        except Exception:  # noqa: BLE001 - 读键状态失败按未按下处理
            down = False
        cursor = QtGui.QCursor.pos()
        inside = frame_outer_rect(self._region, self._pad).contains(cursor)
        want = bool(down and inside) or self._dragging
        if want != self._alt_mode:
            self.set_alt_mode(want)

    # ------------------------------------------------------------------
    # 测试辅助
    # ------------------------------------------------------------------
    def simulated_drag(
        self, flags: int, delta: QtCore.QPoint, desktop: QtCore.QRect | None = None
    ) -> QtCore.QRect:
        """离屏测试用：按给定命中区域/位移计算新捕获区（不移动鼠标）。"""
        desktop = desktop or virtual_desktop()
        if self._region.isEmpty():
            return QtCore.QRect()
        return region_after_drag(self._region, flags, delta, desktop)

    def debug_state(self) -> dict:
        """测试/日志用：当前状态快照。"""
        return {
            "region": [self._region.x(), self._region.y(), self._region.width(), self._region.height()],
            "geometry": [self.x(), self.y(), self.width(), self.height()],
            "pad": self._pad,
            "paused": self._paused,
            "active": self._active,
            "alt_mode": self._alt_mode,
            "hover": self._hover_flags,
            "native": self._native_applied,
        }
