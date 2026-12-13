"""直播翻译输出端（Sink）：字幕浮层 / 文件落盘 / 自定义消费者。"""
from __future__ import annotations

import json
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any


class Sink(ABC):
    """直播翻译结果消费端。"""

    def on_status(self, message: str) -> None:
        """管道状态变化（开始/结束/异常）。"""

    def on_error(self, message: str) -> None:
        """单句翻译失败等非致命错误。"""

    @abstractmethod
    def on_segment(self, src_text: str, translated: str, meta: dict[str, Any]) -> None:
        """收到一句双语结果。"""


class FileSink(Sink):
    """把每句双语结果以 JSON Lines 写入文件（当前可用的 Sink）。"""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.count = 0

    def on_segment(self, src_text: str, translated: str, meta: dict[str, Any]) -> None:
        record = {"source": src_text, "translated": translated, **meta}
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        self.count += 1

    def on_status(self, message: str) -> None:
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"status": message}, ensure_ascii=False) + "\n")


class SubtitleOverlaySink(Sink):
    """兼容旧接口的字幕 Sink；真实字幕由 :class:`app.live.subtitle_window.SubtitleWindow` 渲染。

    控制器在 GUI 线程直接更新字幕窗，不经过同步管道，因此这里不再实现
    ``on_segment``。保留类是为了旧版 ``--flow-test``/外部调用方兼容。
    """

    def __init__(self) -> None:
        self._started = False

    def on_status(self, message: str) -> None:
        self._started = message.startswith("开始")

    def on_error(self, message: str) -> None:
        pass

    def on_segment(self, src_text: str, translated: str, meta: dict[str, Any]) -> None:
        raise NotImplementedError(
            "字幕窗由 app.live.controller.LiveController 直接更新；"
            "请使用 LiveController 或 SubtitleWindow"
        )
