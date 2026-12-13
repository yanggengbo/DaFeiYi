"""直播翻译文本源（离线管道用）。

真实直播场景的数据流已经实现在：

    WASAPI 回环（app/live/audio.py） → Silero VAD（app/live/vad.py）
      → faster-whisper（app/live/asr.py） → 翻译引擎链 → 字幕窗

本模块保留 ``TextSource`` 抽象与 ``NullTextSource``，用于离线验证
``LiveTranslatePipeline``；``WasapiLoopbackSource`` 仅为兼容旧代码保留。
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable


class TextSource(ABC):
    """增量文本源：每次迭代产生一小段新识别的文本。"""

    @abstractmethod
    def text_chunks(self) -> Iterable[str]:
        raise NotImplementedError


class NullTextSource(TextSource):
    """离线测试/自检用文本源，按顺序吐出预设文本后结束。"""

    def __init__(self, phrases: list[str] | None = None):
        self.phrases = list(
            phrases
            if phrases is not None
            else [
                "Hello everyone, welcome to the stream. Today we",
                " are testing live translation! It should handle",
                " multiple sentences. See you next time.",
            ]
        )

    def text_chunks(self) -> Iterable[str]:
        yield from self.phrases


class WasapiLoopbackSource(TextSource):
    """兼容旧接口的占位：真实实现见 :mod:`app.live.audio` / :mod:`app.live.controller`。

    直播字幕不再通过同步 ``text_chunks()`` 拉取文本，而是由控制器把
    VAD 语音段送入 ASR 线程；保留此类是为了不破坏旧版调用方。
    """

    def __init__(self, **options):
        self.options = options

    def text_chunks(self) -> Iterable[str]:
        raise NotImplementedError(
            "请使用 app.live.controller.LiveController（真实 WASAPI 回环 + ASR）"
        )
