"""开机自启（写入 HKCU\\...\\Run）。"""
from __future__ import annotations

import sys
import winreg
from pathlib import Path

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "DaFeiYi"
LEGACY_VALUE_NAME = "SnapTrans"


def _command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{Path(sys.executable).resolve()}"'
    base = Path(__file__).resolve().parent.parent
    python = Path(sys.executable)
    pythonw = python.with_name("pythonw.exe")
    launcher = pythonw if pythonw.exists() else python
    return f'"{launcher}" "{base / "run.py"}"'


def _delete_value(key, name: str) -> None:
    try:
        winreg.DeleteValue(key, name)
    except FileNotFoundError:
        pass


def _value_exists(name: str) -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as key:
            winreg.QueryValueEx(key, name)
        return True
    except OSError:
        return False


def set_enabled(enabled: bool) -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, _command())
            else:
                _delete_value(key, VALUE_NAME)
            # 改名后不再保留旧启动项
            _delete_value(key, LEGACY_VALUE_NAME)
        return True
    except OSError:
        return False


def is_enabled() -> bool:
    return _value_exists(VALUE_NAME) or _value_exists(LEGACY_VALUE_NAME)


def migrate_legacy() -> None:
    """把旧版 SnapTrans 的启动项改写为当前 DaFeiYi 命令。

    仅在旧项存在时执行；如果用户已关闭自启（两项都不存在），不会重新创建。
    """
    if not _value_exists(LEGACY_VALUE_NAME):
        return
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if not _value_exists(VALUE_NAME):
                winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, _command())
            _delete_value(key, LEGACY_VALUE_NAME)
    except OSError:
        pass
