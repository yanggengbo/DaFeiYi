"""本地语音识别（faster-whisper）与识别文本清理。

直播字幕的 ASR 直接吃 VAD 切出的 16k float32 语音段，不再让 Whisper 做
整段 VAD（``vad_filter=False``），这样切句时机可控、延迟更低。

默认使用 CPU int8 + beam=1；如果配置了 ``live.asr_device=auto/cuda`` 会尝试
GPU，失败自动回退 CPU。模型目录由 :mod:`app.live.models` 管理，识别时只从
本地目录加载，不会联网。
"""
from __future__ import annotations

import difflib
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

log = logging.getLogger("dafeiyi.live.asr")

#: Whisper 的日语提示词：帮助它输出标点，减少连续无标点的长句。
JAPANESE_INITIAL_PROMPT = (
    "以下は日本語のライブ配信です。句読点を付けて、聞こえた内容を正確に文字起こししてください。"
)

#: 这些只是音效/背景声，不应占用字幕。
NON_SPEECH_TAGS = {
    "音楽",
    "音乐",
    "拍手",
    "鼓掌",
    "笑",
    "笑声",
    "無音",
    "静か",
    "沈黙",
    "効果音",
    "效果音",
    "bgm",
    "music",
    "applause",
    "laughter",
    "silence",
}

_WHISPER_LANG = {
    "ja": "ja",
    "en": "en",
    "zh-CN": "zh",
    "zh-TW": "zh",
    "ko": "ko",
    "fr": "fr",
    "de": "de",
    "es": "es",
    "ru": "ru",
}

_MEANINGFUL_RE = re.compile(
    r"[0-9A-Za-z\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]"
)
_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200d\ufeff]")
_BRACKET_TAG_RE = re.compile(r"^[\[\(（【]\s*([^\[\]\(\)（）【】]{1,24})\s*[\]\)）】]$")
_WS_RE = re.compile(r"\s+")


class AsrError(Exception):
    """识别模型加载或推理失败。"""


@dataclass(frozen=True)
class AsrResult:
    text: str
    no_speech_prob: float = 0.0
    avg_logprob: float = 0.0
    compression_ratio: float = 0.0
    duration: float = 0.0
    language: str = ""

    @property
    def chars(self) -> int:
        return len(clean_asr_text(self.text))


def whisper_language(code: str) -> str:
    """把应用语言代码转成 Whisper 语言代码。"""
    return _WHISPER_LANG.get(code, code)


def clean_asr_text(text: str) -> str:
    """清理 Whisper 输出：去空白/零宽字符，过滤纯音效标签。"""
    value = _ZERO_WIDTH_RE.sub("", str(text or ""))
    value = _WS_RE.sub(" ", value).strip()
    if not value:
        return ""
    match = _BRACKET_TAG_RE.match(value)
    if match:
        tag = match.group(1).strip().lower()
        if tag in NON_SPEECH_TAGS:
            return ""
    if not _MEANINGFUL_RE.search(value):
        return ""
    return value


def _dedupe_key(text: str) -> str:
    return re.sub(r"[\s\W_]+", "", text.lower(), flags=re.UNICODE)


class LiveTextFilter:
    """过滤空识别、Whisper 幻觉和短时间内的重复句。"""

    def __init__(self, *, window_seconds: float = 10.0, similarity: float = 0.92):
        self.window_seconds = max(1.0, float(window_seconds))
        self.similarity = max(0.5, min(1.0, float(similarity)))
        self._recent: list[tuple[str, float]] = []

    def reset(self) -> None:
        self._recent.clear()

    def evaluate(
        self, result: AsrResult, *, now: float | None = None
    ) -> tuple[str, str]:
        """返回 ``(可显示文本, 拒绝原因)``；通过时原因为空。"""
        import time

        stamp = time.monotonic() if now is None else float(now)
        text = clean_asr_text(result.text)
        if not text:
            return "", "empty"
        if result.no_speech_prob >= 0.6 and len(text) < 10:
            return "", "no_speech"
        if result.compression_ratio > 2.4:
            return "", "compression"
        if result.avg_logprob < -1.5 and len(text) < 8:
            return "", "low_logprob"

        key = _dedupe_key(text)
        if key:
            self._recent = [
                (old, ts)
                for old, ts in self._recent
                if stamp - ts <= self.window_seconds
            ]
            for old, _ts in self._recent:
                if old == key:
                    return "", "duplicate"
                if min(len(old), len(key)) >= 4:
                    ratio = difflib.SequenceMatcher(None, old, key).ratio()
                    if ratio >= self.similarity:
                        return "", "duplicate"
            self._recent.append((key, stamp))
        return text, ""


class FasterWhisperAsr:
    """faster-whisper 本地识别器（只在 ASR 线程内创建和使用）。"""

    def __init__(
        self,
        model_dir: str | Path,
        *,
        language: str = "ja",
        device: str = "cpu",
        compute_type: str = "",
        cpu_threads: int | None = None,
        initial_prompt: str | None = None,
        beam_size: int = 1,
    ):
        self.model_dir = Path(model_dir)
        self.language = whisper_language(language)
        self.device = device or "cpu"
        self.compute_type = compute_type
        self.cpu_threads = (
            max(2, min(8, (os.cpu_count() or 4) - 2))
            if cpu_threads is None
            else max(1, int(cpu_threads))
        )
        self.initial_prompt = (
            initial_prompt
            if initial_prompt is not None
            else (JAPANESE_INITIAL_PROMPT if self.language == "ja" else None)
        )
        self.beam_size = max(1, min(5, int(beam_size)))
        self._model: Any = None
        self._loaded_device = ""
        self._loaded_compute = ""

    @property
    def loaded(self) -> bool:
        return self._model is not None

    @property
    def loaded_device(self) -> str:
        return self._loaded_device

    def load(self) -> None:
        if self._model is not None:
            return
        if not self.model_dir.is_dir():
            raise AsrError(f"识别模型目录不存在：{self.model_dir}")
        if not (self.model_dir / "model.bin").is_file():
            raise AsrError(f"识别模型不完整：{self.model_dir}")
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:  # pragma: no cover - 依赖正常情况下不会走到
            raise AsrError("缺少 faster-whisper，无法进行语音识别") from exc

        candidates: list[str]
        if self.device == "auto":
            candidates = ["cuda", "cpu"]
        else:
            candidates = [self.device]
        errors: list[str] = []
        for device in candidates:
            compute = self.compute_type or (
                "int8_float16" if device == "cuda" else "int8"
            )
            try:
                model = WhisperModel(
                    str(self.model_dir),
                    device=device,
                    compute_type=compute,
                    cpu_threads=self.cpu_threads,
                    num_workers=1,
                )
            except Exception as exc:  # noqa: BLE001 - GPU 不可用时回退
                errors.append(f"{device}: {exc}")
                log.warning("加载 Whisper 模型（%s/%s）失败：%s", device, compute, exc)
                continue
            self._model = model
            self._loaded_device = device
            self._loaded_compute = compute
            log.info(
                "Whisper 模型已加载：%s（device=%s, compute=%s, threads=%s）",
                self.model_dir,
                device,
                compute,
                self.cpu_threads,
            )
            return
        raise AsrError("加载识别模型失败：" + "；".join(errors))

    def transcribe(self, samples: np.ndarray) -> AsrResult:
        if self._model is None:
            self.load()
        audio = np.ascontiguousarray(np.asarray(samples, dtype=np.float32).reshape(-1))
        if audio.size < 1600:
            raise AsrError("语音片段太短")
        try:
            segments, _info = self._model.transcribe(
                audio,
                language=self.language,
                task="transcribe",
                beam_size=self.beam_size,
                best_of=1,
                temperature=0.0,
                condition_on_previous_text=False,
                without_timestamps=True,
                vad_filter=False,
                initial_prompt=self.initial_prompt,
                no_speech_threshold=0.6,
            )
            texts: list[str] = []
            no_speech = 0.0
            avg_logprob = 0.0
            compression = 0.0
            count = 0
            for segment in segments:
                texts.append(str(segment.text or ""))
                no_speech = max(no_speech, float(getattr(segment, "no_speech_prob", 0.0) or 0.0))
                avg_logprob += float(getattr(segment, "avg_logprob", 0.0) or 0.0)
                compression = max(
                    compression,
                    float(getattr(segment, "compression_ratio", 0.0) or 0.0),
                )
                count += 1
        except Exception as exc:  # noqa: BLE001 - 把底层错误转成可展示信息
            raise AsrError(f"语音识别失败：{exc}") from exc
        if count:
            avg_logprob /= count
        text = "".join(texts)
        return AsrResult(
            text=text,
            no_speech_prob=no_speech,
            avg_logprob=avg_logprob,
            compression_ratio=compression,
            duration=audio.size / 16000.0,
            language=self.language,
        )

    def close(self) -> None:
        self._model = None
        self._loaded_device = ""
        self._loaded_compute = ""


def describe_asr(asr: FasterWhisperAsr | None) -> str:
    if asr is None:
        return "未加载识别模型"
    return (
        f"{asr.model_dir.name} · {asr.loaded_device or asr.device} / "
        f"{asr._loaded_compute or asr.compute_type or 'int8'}"
    )
