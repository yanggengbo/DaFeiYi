"""真实桌面探测：验证可视化捕获框「框内点击穿透、边框环可拖动缩放」。

用于 ``--frame-test``（含打包版）和 ``scripts/test_frame_clickthrough.py``。

做法：在桌面上临时创建一个目标窗口，再在它上面放一个捕获框；用 SendInput
模拟真实鼠标点击/拖动，验证：

1. 捕获区内部点击会穿透到下面的窗口（不会激活捕获框）；
2. 边框环点击由捕获框接收（可拖动）；
3. 拖动边框环后捕获区同步移动，并发出 ``region_changed``；
4. Alt 模式下框内临时变为可交互。

所有点击只落在本模块创建的窗口上，不会点到其它程序；结束后恢复鼠标位置。
"""
from __future__ import annotations

import ctypes
import logging
import sys
import time
from ctypes import wintypes

from PySide6 import QtCore, QtGui, QtWidgets

from .frame import HIT_MOVE, CaptureFrame, frame_outer_rect

log = logging.getLogger("dafeiyi.reader.frame_probe")

_GWL_EXSTYLE = -20
_WS_EX_LAYERED = 0x00080000
_WS_EX_NOACTIVATE = 0x08000000
_WS_EX_TOOLWINDOW = 0x00000080


def _pump(app: QtWidgets.QApplication, ms: int = 120) -> None:
    end = time.monotonic() + ms / 1000.0
    while time.monotonic() < end:
        app.processEvents(QtCore.QEventLoop.ProcessEventsFlag.AllEvents, 20)
        time.sleep(0.004)


def _ex_style(hwnd: int) -> int:
    user32 = ctypes.windll.user32
    if sys.maxsize > 2**32:
        user32.GetWindowLongPtrW.restype = ctypes.c_longlong
        user32.GetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        return int(user32.GetWindowLongPtrW(ctypes.c_void_p(hwnd), _GWL_EXSTYLE))
    user32.GetWindowLongW.restype = ctypes.c_long
    user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
    return int(user32.GetWindowLongW(ctypes.c_void_p(hwnd), _GWL_EXSTYLE))


def _set_noactivate(hwnd: int) -> None:
    user32 = ctypes.windll.user32
    if sys.maxsize > 2**32:
        user32.GetWindowLongPtrW.restype = ctypes.c_longlong
        user32.GetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.SetWindowLongPtrW.restype = ctypes.c_longlong
        user32.SetWindowLongPtrW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_longlong,
        ]
        get_long, set_long = user32.GetWindowLongPtrW, user32.SetWindowLongPtrW
    else:  # pragma: no cover - 32 位 Python 兼容
        user32.GetWindowLongW.restype = ctypes.c_long
        user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.SetWindowLongW.restype = ctypes.c_long
        user32.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
        get_long, set_long = user32.GetWindowLongW, user32.SetWindowLongW
    style = int(get_long(ctypes.c_void_p(hwnd), _GWL_EXSTYLE))
    wanted = style | _WS_EX_NOACTIVATE | _WS_EX_TOOLWINDOW
    if wanted != style:
        set_long(ctypes.c_void_p(hwnd), _GWL_EXSTYLE, wanted)


# ---------------------------------------------------------------------------
# 鼠标模拟
# ---------------------------------------------------------------------------
def _cursor_pos() -> tuple[int, int]:
    point = wintypes.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(point))
    return int(point.x), int(point.y)


def _restore_cursor(pos: tuple[int, int]) -> None:
    try:
        ctypes.windll.user32.SetCursorPos(int(pos[0]), int(pos[1]))
    except Exception:  # noqa: BLE001
        pass


def _move_to(point: QtCore.QPoint) -> None:
    ctypes.windll.user32.SetCursorPos(int(point.x()), int(point.y()))
    time.sleep(0.04)


def _left_down() -> None:
    ctypes.windll.user32.mouse_event(0x0002, 0, 0, 0, 0)  # LEFTDOWN


def _left_up() -> None:
    ctypes.windll.user32.mouse_event(0x0004, 0, 0, 0, 0)  # LEFTUP


def _click(point: QtCore.QPoint) -> None:
    _move_to(point)
    _left_down()
    time.sleep(0.04)
    _left_up()


class _ProbeTarget(QtWidgets.QWidget):
    """被捕获框盖住的“下层窗口”，只统计点击次数。"""

    def __init__(self) -> None:
        super().__init__()
        self.hits = 0
        self.setWindowFlags(
            QtCore.Qt.WindowType.Tool
            | QtCore.Qt.WindowType.FramelessWindowHint
            | QtCore.Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setStyleSheet("background: #eef2f8; border: 3px solid #d05050;")

    def showEvent(self, event: QtGui.QShowEvent) -> None:  # noqa: N802
        super().showEvent(event)
        try:
            _set_noactivate(int(self.winId()))
        except Exception:  # noqa: BLE001
            pass

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self.hits += 1


class _ProbeFrame(CaptureFrame):
    """捕获框 + 点击计数器（仅测试用）。"""

    def __init__(self) -> None:
        super().__init__()
        self.press_count = 0
        self.release_count = 0

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        self.press_count += 1
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        self.release_count += 1
        super().mouseReleaseEvent(event)


def run_frame_probe(app: QtWidgets.QApplication) -> dict:
    """执行真实鼠标点击验证，返回 ``{"pass": bool, "checks": {...}, ...}``。"""
    checks: dict[str, bool] = {}
    details: dict[str, object] = {}
    if sys.platform != "win32":
        return {"pass": False, "checks": checks, "message": "仅支持 Windows 桌面验证"}
    screen = QtGui.QGuiApplication.primaryScreen()
    if screen is None:
        return {"pass": False, "checks": checks, "message": "没有可用屏幕"}
    avail = screen.availableGeometry()
    saved_cursor = _cursor_pos()
    target = _ProbeTarget()
    frame = _ProbeFrame()
    try:
        # 避开屏幕边缘/托盘/宠物默认位置：放在左上方
        width = min(640, max(420, avail.width() // 3))
        height = min(400, max(280, avail.height() // 3))
        target_geo = QtCore.QRect(avail.left() + 100, avail.top() + 120, width, height)
        region = QtCore.QRect(
            target_geo.x() + max(70, width // 5),
            target_geo.y() + max(60, height // 4),
            max(260, width - 220),
            max(140, height - 160),
        )
        target.setGeometry(target_geo)
        target.show()
        target.raise_()
        frame.set_region(region)
        frame.set_active(True)
        frame.set_status("捕获框点击穿透测试")
        frame.set_count(1)
        frame.show()
        frame.refresh()
        changed: list[QtCore.QRect] = []
        frame.region_changed.connect(changed.append)
        _pump(app, 500)
        frame.raise_()
        _pump(app, 250)

        checks["frame_visible"] = frame.isVisible()
        checks["frame_geometry"] = frame.geometry() == frame_outer_rect(region)
        try:
            exstyle = _ex_style(int(frame.winId()))
            details["exstyle"] = hex(exstyle)
            checks["frame_layered"] = bool(exstyle & _WS_EX_LAYERED)
            checks["frame_noactivate"] = bool(exstyle & _WS_EX_NOACTIVATE)
        except Exception:  # noqa: BLE001
            checks["frame_layered"] = False
            checks["frame_noactivate"] = False

        # 1) 捕获区内部点击 → 应穿透给下层窗口
        center = region.center()
        target_before = target.hits
        frame_before = frame.press_count
        _click(center)
        _pump(app, 260)
        checks["inner_click_passes_through"] = target.hits > target_before
        checks["inner_click_not_captured"] = frame.press_count == frame_before

        # 2) 边框环点击 → 应由捕获框接收（用于拖动）
        frame.raise_()
        _pump(app, 150)
        ring_point = QtCore.QPoint(region.center().x(), frame.geometry().top() + 6)
        target_before = target.hits
        frame_before = frame.press_count
        _click(ring_point)
        _pump(app, 220)
        checks["ring_click_captured"] = frame.press_count > frame_before
        checks["ring_click_not_through"] = target.hits == target_before

        # 3) 拖动边框环 → 捕获区跟随移动，并发出 region_changed
        frame.raise_()
        _pump(app, 150)
        # 取边框环“中间”的移动区（避开外沿 7px 的缩放热区）
        drag_start = QtCore.QPoint(region.center().x(), frame.geometry().top() + 14)
        _move_to(drag_start)
        _left_down()
        _pump(app, 120)
        delta = QtCore.QPoint(40, 26)
        _move_to(drag_start + delta)
        _pump(app, 220)
        _left_up()
        _pump(app, 220)
        expected = region.translated(delta)
        details["moved_region"] = [
            frame.region.x(),
            frame.region.y(),
            frame.region.width(),
            frame.region.height(),
        ]
        checks["ring_drag_moves_frame"] = frame.region == expected
        checks["region_change_signal"] = bool(changed)

        # 4) Alt 模式：框内临时可交互（真实按键状态不好模拟，直接切换模式验证）
        frame.raise_()
        _pump(app, 120)
        frame._alt_timer.stop()  # 防止 Alt 轮询把模式改回去（此步只验证交互层）
        frame.set_alt_mode(True)
        _pump(app, 220)
        target_before = target.hits
        frame_before = frame.press_count
        _click(frame.region.center())
        _pump(app, 220)
        checks["alt_inner_click_captured"] = frame.press_count > frame_before
        checks["alt_inner_click_not_through"] = target.hits == target_before
        frame.set_alt_mode(False)
    finally:
        _restore_cursor(saved_cursor)
        try:
            frame.close()
            target.close()
        except RuntimeError:
            pass
        _pump(app, 120)

    passed = bool(checks) and all(checks.values())
    message = "捕获框点击穿透/拖动验证通过" if passed else "捕获框点击穿透/拖动验证失败"
    return {
        "pass": passed,
        "checks": checks,
        "details": details,
        "message": message,
    }
