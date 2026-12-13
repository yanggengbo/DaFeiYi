"""全局热键（Windows RegisterHotKey + Qt 原生事件过滤）。"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from typing import Callable

from PySide6 import QtCore

user32 = ctypes.WinDLL("user32", use_last_error=True)

WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

_MOD_TOKENS = {
    "ctrl": MOD_CONTROL,
    "control": MOD_CONTROL,
    "alt": MOD_ALT,
    "shift": MOD_SHIFT,
    "win": MOD_WIN,
    "meta": MOD_WIN,
    "cmd": MOD_WIN,
}

_NAMED_KEYS = {
    "space": 0x20,
    "enter": 0x0D,
    "return": 0x0D,
    "esc": 0x1B,
    "escape": 0x1B,
    "tab": 0x09,
    "backspace": 0x08,
    "delete": 0x2E,
    "del": 0x2E,
    "insert": 0x2D,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pagedown": 0x22,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "printscreen": 0x2C,
    "pause": 0x13,
    "`": 0xC0,
    "-": 0xBD,
    "=": 0xBB,
    "[": 0xDB,
    "]": 0xDD,
    ";": 0xBA,
    "'": 0xDE,
    ",": 0xBC,
    ".": 0xBE,
    "/": 0xBF,
    "\\": 0xDC,
}
_NAMED_KEYS.update({f"f{i}": 0x6F + i for i in range(1, 25)})
_NAMED_KEYS.update({chr(ord("A") + i): 0x41 + i for i in range(26)})
_NAMED_KEYS.update({str(i): 0x30 + i for i in range(10)})


def parse_hotkey(spec: str) -> tuple[int, int] | None:
    """把 "Ctrl+Alt+S" 解析为 (modifiers, virtual-key)；无法解析返回 None。"""
    if not spec or not isinstance(spec, str):
        return None
    tokens = [token.strip() for token in spec.split("+") if token.strip()]
    if not tokens:
        return None
    mods = 0
    key_token: str | None = None
    for token in tokens:
        low = token.lower()
        if low in _MOD_TOKENS:
            mods |= _MOD_TOKENS[low]
        else:
            if key_token is not None:  # 多个非修饰键，非法
                return None
            key_token = token
    if key_token is None or not mods:
        return None
    vk = _vk_for_token(key_token)
    if vk is None:
        return None
    return mods, vk


def _vk_for_token(token: str) -> int | None:
    low = token.lower()
    if low in _NAMED_KEYS:
        return _NAMED_KEYS[low]
    if len(token) == 1 and token.isalnum():
        return ord(token.upper())
    return None


def format_hotkey(spec: str) -> str:
    """规范化显示：Ctrl+Alt+S。"""
    parsed = parse_hotkey(spec)
    if not parsed:
        return spec
    mods, vk = parsed
    names = []
    if mods & MOD_CONTROL:
        names.append("Ctrl")
    if mods & MOD_ALT:
        names.append("Alt")
    if mods & MOD_SHIFT:
        names.append("Shift")
    if mods & MOD_WIN:
        names.append("Win")
    key_name = next((name for name, value in _NAMED_KEYS.items() if value == vk), None)
    if key_name is None:
        key_name = chr(vk) if 0x30 <= vk <= 0x5A else f"0x{vk:02X}"
    elif len(key_name) == 1:
        key_name = key_name.upper()
    else:
        key_name = key_name.capitalize()
    return "+".join([*names, key_name])


class _HotkeyFilter(QtCore.QAbstractNativeEventFilter):
    def __init__(self, manager: "HotkeyManager"):
        super().__init__()
        self._manager = manager

    def nativeEventFilter(self, event_type, message):  # noqa: N802
        try:
            event_name = bytes(event_type)
        except (TypeError, ValueError):
            return False, 0
        if event_name not in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            return False, 0
        try:
            msg = wintypes.MSG.from_address(int(message))
        except (TypeError, ValueError, OSError):
            return False, 0
        if msg.message == WM_HOTKEY:
            self._manager._dispatch(int(msg.wParam))
        return False, 0


class HotkeyManager(QtCore.QObject):
    """注册系统级热键，WM_HOTKEY 到达时在 GUI 线程回调。"""

    registration_failed = QtCore.Signal(str, str)  # (动作名, 热键文本)

    def __init__(self, app: QtCore.QCoreApplication | None = None):
        super().__init__()
        self._app = app or QtCore.QCoreApplication.instance()
        self._filter = _HotkeyFilter(self)
        if self._app is not None:
            self._app.installNativeEventFilter(self._filter)
        self._next_id = 0x5A50  # 任意非零起始值，避免与其他程序冲突
        self._actions: dict[int, Callable[[], None]] = {}
        self._registered: dict[str, tuple[int, str]] = {}
        self.last_errors: dict[str, str] = {}

    def register_all(
        self,
        hotkeys: dict[str, str],
        callbacks: dict[str, Callable[[], None]],
    ) -> dict[str, bool]:
        self.unregister_all()
        self.last_errors.clear()
        results: dict[str, bool] = {}
        for name, spec in hotkeys.items():
            callback = callbacks.get(name)
            if callback is None or not spec:
                continue
            results[name] = self._register_one(name, spec, callback)
        return results

    def _register_one(self, name: str, spec: str, callback: Callable[[], None]) -> bool:
        parsed = parse_hotkey(spec)
        if parsed is None:
            self.last_errors[name] = f"无法解析热键：{spec}"
            return False
        mods, vk = parsed
        hotkey_id = self._next_id
        self._next_id += 1
        ok = bool(user32.RegisterHotKey(None, hotkey_id, mods | MOD_NOREPEAT, vk))
        if not ok:
            error = ctypes.get_last_error()
            self.last_errors[name] = (
                f"注册失败（错误码 {error}），可能已被其他程序占用：{spec}"
            )
            return False
        self._registered[name] = (hotkey_id, spec)
        self._actions[hotkey_id] = callback
        return True

    def _dispatch(self, hotkey_id: int) -> None:
        callback = self._actions.get(hotkey_id)
        if callback is not None:
            # 延后到事件循环，避免在原生事件过滤器中重入 UI
            QtCore.QTimer.singleShot(0, callback)

    def unregister_all(self) -> None:
        for name in list(self._registered):
            hotkey_id, _ = self._registered.pop(name)
            try:
                user32.UnregisterHotKey(None, hotkey_id)
            except OSError:
                pass
            self._actions.pop(hotkey_id, None)

    def active(self) -> dict[str, str]:
        return {name: spec for name, (_, spec) in self._registered.items()}

    def shutdown(self) -> None:
        self.unregister_all()
        if self._app is not None:
            try:
                self._app.removeNativeEventFilter(self._filter)
            except (RuntimeError, AttributeError):
                pass
