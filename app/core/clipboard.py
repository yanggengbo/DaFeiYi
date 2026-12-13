"""剪贴板：读取、写入、快照/恢复，以及模拟 Ctrl+C 复制选中文本。"""
from __future__ import annotations

import ctypes
import logging
import time
from ctypes import wintypes

from PySide6 import QtCore, QtGui, QtWidgets

_log = logging.getLogger("dafeiyi.clipboard")

user32 = ctypes.WinDLL("user32", use_last_error=True)

VK_CONTROL = 0x11
VK_C = 0x43
VK_MENU = 0x12  # Alt
VK_SHIFT = 0x10
VK_LWIN = 0x5B
VK_RWIN = 0x5C

KEYEVENTF_KEYUP = 0x0002
INPUT_KEYBOARD = 1

_MODIFIER_VKS = (VK_CONTROL, VK_MENU, VK_SHIFT, VK_LWIN, VK_RWIN)


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]


class _INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


user32.SendInput.argtypes = [
    wintypes.UINT,
    ctypes.POINTER(_INPUT),
    ctypes.c_int,
]
user32.SendInput.restype = wintypes.UINT


def _send_key(vk: int, keyup: bool = False) -> bool:
    event = _INPUT(type=INPUT_KEYBOARD)
    event.ki = _KEYBDINPUT(
        wVk=vk,
        wScan=0,
        dwFlags=KEYEVENTF_KEYUP if keyup else 0,
        time=0,
        dwExtraInfo=None,
    )
    sent = user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(_INPUT))
    return sent == 1


def modifiers_released() -> bool:
    """检查 Ctrl/Alt/Shift/Win 是否都已松开（热键按下时这些键可能仍被按住）。"""
    for vk in _MODIFIER_VKS:
        if user32.GetAsyncKeyState(vk) & 0x8000:
            return False
    return True


def wait_modifiers_released(timeout_ms: int = 1200, poll_ms: int = 20) -> bool:
    """等待修饰键松开，避免把 Ctrl+C 模拟成 Ctrl+Alt+C。"""
    deadline = time.monotonic() + max(timeout_ms, 50) / 1000.0
    app = QtCore.QCoreApplication.instance()
    while time.monotonic() < deadline:
        if modifiers_released():
            return True
        if app is not None:
            app.processEvents(QtCore.QEventLoop.ProcessEventsFlag.AllEvents, 10)
        time.sleep(max(poll_ms, 5) / 1000.0)
    return modifiers_released()


def simulate_copy() -> bool:
    """向当前前台窗口发送 Ctrl+C。"""
    try:
        if not _send_key(VK_CONTROL):
            return False
        time.sleep(0.02)
        if not _send_key(VK_C):
            return False
        time.sleep(0.03)
        _send_key(VK_C, keyup=True)
        time.sleep(0.02)
        _send_key(VK_CONTROL, keyup=True)
        return True
    except OSError:
        return False


def clipboard() -> QtGui.QClipboard:
    return QtWidgets.QApplication.clipboard()


def read_text() -> str:
    data = clipboard().mimeData()
    return data.text() if data and data.hasText() else ""


def write_text(text: str) -> None:
    clipboard().setText(text or "")


def clone_clipboard() -> QtCore.QMimeData | None:
    """克隆当前剪贴板内容（含图片/HTML 等格式），用于之后恢复。"""
    source = clipboard().mimeData()
    if source is None:
        return None
    clone = QtCore.QMimeData()
    for fmt in source.formats():
        clone.setData(fmt, source.data(fmt))
    return clone


def restore_clipboard(snapshot: QtCore.QMimeData | None) -> None:
    if snapshot is None:
        return
    try:
        clipboard().setMimeData(snapshot)
    except RuntimeError:
        pass


def copy_selection(
    timeout_ms: int = 700, poll_ms: int = 40
) -> tuple[str | None, QtCore.QMimeData | None]:
    """模拟 Ctrl+C 获取当前选中文本。

    返回 (选中文本 或 None, 复制前剪贴板快照)。调用方应在用完后调用
    restore_clipboard() 恢复原剪贴板。
    """
    # 热键触发时 Ctrl/Alt 等按键可能还处于按下状态，先等待松开，
    # 否则模拟出来的是 Ctrl+Alt+C 而不是 Ctrl+C。
    released = wait_modifiers_released()
    snapshot = clone_clipboard()
    previous_text = read_text()
    _log.debug("copy_selection: modifiers_released=%s prev=%r", released, previous_text[:80])
    if not simulate_copy():
        return None, snapshot

    deadline = time.monotonic() + max(timeout_ms, 100) / 1000.0
    app = QtCore.QCoreApplication.instance()
    while time.monotonic() < deadline:
        # 处理剪贴板相关消息，保证拿到最新内容
        if app is not None:
            app.processEvents(QtCore.QEventLoop.ProcessEventsFlag.AllEvents, 10)
        current = read_text()
        if current and current != previous_text:
            _log.debug("copy_selection: got %d chars", len(current))
            return current.strip(), snapshot
        time.sleep(max(poll_ms, 10) / 1000.0)

    current = read_text()
    if current and current != previous_text:
        return current.strip(), snapshot
    _log.debug("copy_selection: no new text (current=%r)", current[:80])
    return None, snapshot
