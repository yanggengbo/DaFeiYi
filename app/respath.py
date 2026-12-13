"""资源路径解析：兼容源码运行与 PyInstaller 打包运行。"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from . import APP_NAME, LEGACY_APP_NAME


def app_base_dir() -> Path:
    """源码目录（app/）或 PyInstaller 解包根目录。"""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent


def resource_path(*parts: str) -> Path:
    """应用内置资源（QSS、图标、OCR 模型）的绝对路径。"""
    if getattr(sys, "frozen", False):
        base = app_base_dir() / "app" / "resources"
    else:
        base = Path(__file__).resolve().parent / "resources"
    return base.joinpath(*parts)


def _appdata_dir() -> Path:
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata)
    # 极端情况下回退到用户主目录
    return Path.home() / "AppData" / "Roaming"


def _copy_legacy_data(legacy: Path, target: Path) -> None:
    """把旧版 SnapTrans 数据目录复制到新目录（不覆盖已存在文件）。

    迁移包括 config.json、history.db、用户导入的 pets/、日志与演示输出。
    复制失败时静默跳过，绝不阻塞新目录使用。
    """
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError:
        return
    try:
        entries = list(legacy.iterdir())
    except OSError:
        return
    for entry in entries:
        destination = target / entry.name
        if destination.exists():
            continue
        try:
            if entry.is_dir():
                shutil.copytree(entry, destination)
            else:
                shutil.copy2(entry, destination)
        except OSError:
            continue


def user_data_dir() -> Path:
    """用户数据目录：%APPDATA%\\DaFeiYi。

    首次升级时若检测到旧版 ``%APPDATA%\\SnapTrans``，会先复制配置、历史、
    电子宠物形象包等数据，保证改名不丢用户数据。
    """
    base = _appdata_dir()
    path = base / APP_NAME
    legacy = base / LEGACY_APP_NAME
    if not path.exists() and legacy.is_dir():
        _copy_legacy_data(legacy, path)
    path.mkdir(parents=True, exist_ok=True)
    return path


def default_config_path() -> Path:
    return user_data_dir() / "config.json"


def default_history_path() -> Path:
    return user_data_dir() / "history.db"


def logs_dir() -> Path:
    path = user_data_dir() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def voices_dir() -> Path:
    """用户导入的声线包目录：%APPDATA%\\DaFeiYi\\voices。"""
    path = user_data_dir() / "voices"
    path.mkdir(parents=True, exist_ok=True)
    return path
