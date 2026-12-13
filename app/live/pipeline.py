"""直播翻译管道：文本源 -> 句子切分 -> 翻译引擎链 -> 多个 Sink。

当前用 NullTextSource 即可离线验证整条管道；接入真实音频后不变。
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable

from ..core.translate import ChainManager, EngineError
from .segmenter import SentenceSegmenter
from .sinks import Sink
from .sources import TextSource


@dataclass
class LiveSegment:
    src_text: str
    translated: str
    engine: str
    src: str
    dst: str
    timestamp: float


class LiveTranslatePipeline:
    def __init__(
        self,
        source: TextSource,
        chain: ChainManager,
        sinks: list[Sink] | None = None,
        *,
        src: str = "en",
        dst: str = "zh-CN",
        segmenter: SentenceSegmenter | None = None,
        logger: Callable[[str], None] | None = None,
    ):
        self.source = source
        self.chain = chain
        self.sinks = sinks or []
        self.src = src
        self.dst = dst
        self.segmenter = segmenter or SentenceSegmenter()
        self.logger = logger
        self.segments: list[LiveSegment] = []
        self.errors: list[str] = []

    def run(self) -> dict[str, Any]:
        """同步跑完整个文本源，返回统计信息。"""
        stats: dict[str, Any] = {"segments": 0, "errors": 0, "chars": 0}
        self._notify_status("开始直播翻译")
        try:
            for chunk in self.source.text_chunks():
                for sentence in self.segmenter.feed(chunk):
                    self._handle_sentence(sentence, stats)
            for sentence in self.segmenter.flush():
                self._handle_sentence(sentence, stats)
        finally:
            self._notify_status("结束直播翻译")
        return stats

    def _handle_sentence(self, sentence: str, stats: dict[str, Any]) -> None:
        sentence = sentence.strip()
        if not sentence:
            return
        try:
            translated, engine = self.chain.translate(sentence, self.src, self.dst)
        except EngineError as exc:
            message = f"翻译失败：{exc}"
            self.errors.append(message)
            stats["errors"] += 1
            self._notify_error(message)
            return
        segment = LiveSegment(
            src_text=sentence,
            translated=translated,
            engine=engine,
            src=self.src,
            dst=self.dst,
            timestamp=time.time(),
        )
        self.segments.append(segment)
        stats["segments"] += 1
        stats["chars"] += len(sentence)
        self._notify_segment(segment)
        self._log(f"[{engine}] {sentence} -> {translated}")

    # ---------- 通知 ----------
    def _notify_segment(self, segment: LiveSegment) -> None:
        meta = {
            "engine": segment.engine,
            "src": segment.src,
            "dst": segment.dst,
            "timestamp": segment.timestamp,
        }
        for sink in self.sinks:
            try:
                sink.on_segment(segment.src_text, segment.translated, meta)
            except NotImplementedError:
                continue
            except Exception as exc:  # Sink 自身异常不应中断管道
                self._log(f"Sink 异常：{exc}")

    def _notify_status(self, message: str) -> None:
        for sink in self.sinks:
            try:
                sink.on_status(message)
            except Exception:
                continue
        self._log(message)

    def _notify_error(self, message: str) -> None:
        for sink in self.sinks:
            try:
                sink.on_error(message)
            except Exception:
                continue
        self._log(message)

    def _log(self, message: str) -> None:
        if self.logger is not None:
            self.logger(message)
