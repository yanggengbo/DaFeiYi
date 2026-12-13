"""电子宠物：2D 桌面宠物、互动与形象包扩展。

模块划分：
    pack      形象包解析、校验、安装/导出（不依赖 Qt）
    behavior  行为状态机（不依赖 Qt）
    bubble    对话气泡（Qt）
    widget    宠物窗口：绘制、拖动、点击、右键菜单（Qt）
    manager   把宠物接到主程序，并订阅应用级朗读状态（Qt）

朗读/声线属于应用级功能，见 :mod:`app.voice`；宠物不再拥有声线配置。
"""
from __future__ import annotations

from .behavior import PetBehavior
from .pack import (
    BUILTIN_PACK_ID,
    PET_FORMAT,
    PET_FORMAT_VERSION,
    PackEntry,
    PetClip,
    PetFrame,
    PetPack,
    PetPackError,
    builtin_pack_root,
    export_template,
    find_pack,
    install_pack,
    list_packs,
    load_pack,
    pets_dir,
    preview_image,
    remove_pack,
)

__all__ = [
    "BUILTIN_PACK_ID",
    "PET_FORMAT",
    "PET_FORMAT_VERSION",
    "PackEntry",
    "PetBehavior",
    "PetClip",
    "PetFrame",
    "PetPack",
    "PetPackError",
    "builtin_pack_root",
    "export_template",
    "find_pack",
    "install_pack",
    "list_packs",
    "load_pack",
    "pets_dir",
    "preview_image",
    "remove_pack",
]


def __getattr__(name: str):
    """延迟导入 Qt 相关组件，避免非 GUI 测试被迫初始化 Qt。"""
    if name in {"PetManager", "PetWindow", "SpeechBubble"}:
        from . import manager, bubble, widget

        return {
            "PetManager": manager.PetManager,
            "PetWindow": widget.PetWindow,
            "SpeechBubble": bubble.SpeechBubble,
        }[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
