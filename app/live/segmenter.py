"""流式句子切分器：用于直播字幕等增量文本场景。

输入是逐块到达的文本，输出尽可能完整的句子。规则：
    - 中英文句末标点（。！？!?…）总是切分
    - 英文句点仅在后面是空白/引号/结尾时切分，并跳过常见缩写与首字母缩写
    - 换行视为切分点
    - 缓冲区超过 max_len 时在最接近的空格处强制切分，避免字幕无限变长
"""
from __future__ import annotations

_ABBREVIATIONS = {
    "mr",
    "mrs",
    "ms",
    "dr",
    "prof",
    "sr",
    "jr",
    "st",
    "vs",
    "etc",
    "e.g",
    "i.e",
    "u.s",
    "u.k",
    "no",
    "inc",
    "ltd",
    "co",
    "fig",
    "approx",
}


class SentenceSegmenter:
    def __init__(self, max_len: int = 200):
        self.max_len = max(20, int(max_len))
        self._buffer = ""

    @property
    def buffer(self) -> str:
        return self._buffer

    def feed(self, chunk: str) -> list[str]:
        """追加文本块，返回本次可以输出的完整句子列表。"""
        if chunk:
            self._buffer += chunk
        completed: list[str] = []
        while True:
            boundary = self._find_boundary()
            if boundary is None:
                break
            sentence = self._buffer[: boundary + 1].strip()
            self._buffer = self._buffer[boundary + 1 :].lstrip()
            if sentence:
                completed.append(sentence)
        completed.extend(self._flush_oversized())
        return completed

    def flush(self) -> list[str]:
        """管道结束时输出剩余文本。"""
        text = self._buffer.strip()
        self._buffer = ""
        return [text] if text else []

    # ---------- 内部 ----------
    def _find_boundary(self) -> int | None:
        buffer = self._buffer
        for index, char in enumerate(buffer):
            if char in "。！？…":
                return index
            if char in "!?":
                return index
            if char == "\n":
                return index
            if char == ".":
                if self._is_abbreviation(index):
                    continue
                if index + 1 < len(buffer) and buffer[index + 1].isalnum():
                    # 小数（3.14）、域名、版本号等
                    continue
                return index
        return None

    def _is_abbreviation(self, dot_index: int) -> bool:
        buffer = self._buffer
        start = dot_index - 1
        while start >= 0 and (buffer[start].isalnum() or buffer[start] in ".'"):
            start -= 1
        token = buffer[start + 1 : dot_index].strip(".'").lower()
        if not token:
            return False
        if token in _ABBREVIATIONS:
            return True
        # 单个大写字母（人名缩写 J. K. Rowling）或 u.s 这类多段缩写
        if len(token) == 1:
            return True
        if "." in token and all(len(part) == 1 for part in token.split(".")):
            return True
        return False

    def _flush_oversized(self) -> list[str]:
        completed: list[str] = []
        while len(self._buffer) > self.max_len:
            window = self._buffer[: self.max_len]
            cut = window.rfind(" ")
            if cut < self.max_len // 3:
                cut = self.max_len
            piece = self._buffer[:cut].strip()
            self._buffer = self._buffer[cut:].lstrip()
            if piece:
                completed.append(piece)
        return completed
