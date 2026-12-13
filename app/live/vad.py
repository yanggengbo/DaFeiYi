"""流式语音活动检测（VAD）与切句。

直播间里持续有背景音乐、笑声和停顿。如果直接把整段音频送进 Whisper，
不仅慢，还会把音乐/静音识别成幻觉文本。本模块用 Silero VAD v6（
faster-whisper 自带 ``assets/silero_vad_v6.onnx``）按 32ms 帧判断是否有人说话，
在停顿 550ms 后切出一句，再交给 ASR。

``VadSegmenter`` 的概率函数是可注入的，因此单元测试不需要加载 ONNX 模型。
"""
from __future__ import annotations

import logging
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

log = logging.getLogger("dafeiyi.live.vad")

SAMPLE_RATE = 16000
FRAME_SAMPLES = 512  # Silero v6：32ms @16k
FRAME_MS = FRAME_SAMPLES / SAMPLE_RATE * 1000.0
CONTEXT_SAMPLES = 64


class VadError(Exception):
    """VAD 模型不可用或推理失败。"""


@dataclass(frozen=True)
class SpeechSegment:
    """一段检测到人声的音频。"""

    samples: np.ndarray
    start_ms: int
    end_ms: int
    speech_end_ms: int

    @property
    def duration(self) -> float:
        return len(self.samples) / float(SAMPLE_RATE)


# ---------------------------------------------------------------------------
# Silero v6 流式推理
# ---------------------------------------------------------------------------
def default_vad_model_path() -> Path:
    """定位 faster-whisper 自带的 Silero VAD 模型。"""
    try:
        import faster_whisper
    except ImportError as exc:  # pragma: no cover - 依赖正常情况下不会走到
        raise VadError("缺少 faster-whisper，无法使用语音活动检测") from exc
    path = Path(faster_whisper.__file__).resolve().parent / "assets" / "silero_vad_v6.onnx"
    if not path.is_file():
        raise VadError(f"找不到 Silero VAD 模型：{path}")
    return path


class SileroVadSession:
    """Silero VAD v6 的流式包装，逐 512 样本帧返回语音概率。"""

    def __init__(self, model_path: str | Path | None = None, *, threads: int = 1):
        path = Path(model_path) if model_path else default_vad_model_path()
        if not path.is_file():
            raise VadError(f"找不到 Silero VAD 模型：{path}")
        try:
            import onnxruntime as ort
        except ImportError as exc:  # pragma: no cover
            raise VadError("缺少 onnxruntime，无法使用语音活动检测") from exc
        options = ort.SessionOptions()
        options.inter_op_num_threads = 1
        options.intra_op_num_threads = max(1, int(threads))
        options.enable_cpu_mem_arena = False
        options.log_severity_level = 4
        try:
            self.session = ort.InferenceSession(
                str(path),
                providers=["CPUExecutionProvider"],
                sess_options=options,
            )
        except Exception as exc:  # noqa: BLE001
            raise VadError(f"加载 Silero VAD 失败：{exc}") from exc
        self.reset()

    def reset(self) -> None:
        self._h = np.zeros((1, 1, 128), dtype=np.float32)
        self._c = np.zeros((1, 1, 128), dtype=np.float32)
        self._context = np.zeros((1, CONTEXT_SAMPLES), dtype=np.float32)

    def probability(self, frame: np.ndarray) -> float:
        data = np.asarray(frame, dtype=np.float32).reshape(-1)
        if data.size != FRAME_SAMPLES:
            if data.size < FRAME_SAMPLES:
                data = np.pad(data, (0, FRAME_SAMPLES - data.size))
            else:
                data = data[:FRAME_SAMPLES]
        model_input = np.concatenate(
            [self._context.reshape(-1), data], dtype=np.float32
        ).reshape(1, FRAME_SAMPLES + CONTEXT_SAMPLES)
        try:
            output, self._h, self._c = self.session.run(
                None,
                {"input": model_input, "h": self._h, "c": self._c},
            )
        except Exception as exc:  # noqa: BLE001
            raise VadError(f"Silero VAD 推理失败：{exc}") from exc
        self._context = data[-CONTEXT_SAMPLES:].reshape(1, CONTEXT_SAMPLES)
        return float(np.asarray(output, dtype=np.float32).reshape(-1)[0])


# ---------------------------------------------------------------------------
# 切句状态机
# ---------------------------------------------------------------------------
class VadSegmenter:
    """把连续音频切成“人声句”。

    参数都是毫秒/秒，便于从配置直接构造。``prob_fn`` 接收 512 样本的
    float32 帧并返回 0~1 的语音概率；默认由 :class:`SileroVadSession` 提供。
    """

    def __init__(
        self,
        prob_fn: Callable[[np.ndarray], float] | None = None,
        *,
        threshold: float = 0.5,
        neg_threshold: float = 0.35,
        min_speech_ms: int = 300,
        min_silence_ms: int = 550,
        pre_roll_ms: int = 200,
        pad_ms: int = 200,
        max_segment_sec: float = 8.0,
    ):
        self._prob_fn = prob_fn or self._silero_probability
        self.threshold = max(0.01, min(0.99, float(threshold)))
        self.neg_threshold = max(0.01, min(self.threshold, float(neg_threshold)))
        self.min_speech_frames = max(1, int(round(min_speech_ms / FRAME_MS)))
        self.min_silence_frames = max(1, int(round(min_silence_ms / FRAME_MS)))
        self.pre_roll_frames = max(0, int(round(pre_roll_ms / FRAME_MS)))
        self.pad_samples = max(0, int(round(pad_ms / 1000.0 * SAMPLE_RATE)))
        self.max_samples = max(FRAME_SAMPLES, int(round(max_segment_sec * SAMPLE_RATE)))

        self._silero: SileroVadSession | None = None
        self._pending = np.empty(0, dtype=np.float32)
        self._frame_index = 0
        self._preroll: deque[np.ndarray] = deque(maxlen=self.pre_roll_frames or 1)
        self._active = False
        self._frames: list[np.ndarray] = []
        self._start_sample = 0
        self._last_speech_end = 0
        self._silence_frames = 0

    # ---------- 生命周期 ----------
    def reset(self) -> None:
        self._pending = np.empty(0, dtype=np.float32)
        self._frame_index = 0
        self._preroll.clear()
        self._active = False
        self._frames = []
        self._start_sample = 0
        self._last_speech_end = 0
        self._silence_frames = 0

    def close(self) -> None:
        self._silero = None

    # ---------- 输入 ----------
    def feed(self, samples: np.ndarray) -> list[SpeechSegment]:
        data = np.asarray(samples, dtype=np.float32).reshape(-1)
        if data.size == 0:
            return []
        buffer = np.concatenate([self._pending, data]) if self._pending.size else data
        count = buffer.size // FRAME_SAMPLES
        completed: list[SpeechSegment] = []
        for index in range(count):
            frame = np.array(
                buffer[index * FRAME_SAMPLES : (index + 1) * FRAME_SAMPLES],
                dtype=np.float32,
                copy=True,
            )
            try:
                probability = float(self._prob_fn(frame))
            except Exception as exc:  # noqa: BLE001 - 概率失败按静音处理，继续工作
                log.warning("VAD 概率计算失败：%s", exc)
                probability = 0.0
            completed.extend(self._process_frame(frame, probability))
            self._frame_index += 1
        self._pending = np.array(buffer[count * FRAME_SAMPLES :], dtype=np.float32, copy=True)
        return completed

    def flush(self) -> list[SpeechSegment]:
        """结束采集时把未结束的语音段输出。"""
        if not self._active or not self._frames:
            self.reset()
            return []
        segment = self._finish_segment(self._last_speech_end + self.pad_samples)
        self.reset()
        return [segment] if segment is not None else []

    # ---------- 内部 ----------
    def _silero_probability(self, frame: np.ndarray) -> float:
        if self._silero is None:
            self._silero = SileroVadSession()
        return self._silero.probability(frame)

    def _process_frame(self, frame: np.ndarray, probability: float) -> list[SpeechSegment]:
        frame_start = self._frame_index * FRAME_SAMPLES
        frame_end = frame_start + FRAME_SAMPLES
        completed: list[SpeechSegment] = []

        if not self._active:
            if probability >= self.threshold:
                preroll = list(self._preroll)
                self._active = True
                self._frames = [*preroll, frame]
                self._start_sample = (self._frame_index - len(preroll)) * FRAME_SAMPLES
                self._last_speech_end = frame_end
                self._silence_frames = 0
                self._preroll.clear()
            else:
                if self.pre_roll_frames:
                    self._preroll.append(frame)
            return completed

        self._frames.append(frame)
        if probability >= self.threshold:
            self._last_speech_end = frame_end
            self._silence_frames = 0
        elif probability < self.neg_threshold:
            self._silence_frames += 1
        else:
            # 介于阈值之间：保持当前句，不累计静音
            self._silence_frames = 0

        if self._silence_frames >= self.min_silence_frames:
            segment = self._finish_segment(self._last_speech_end + self.pad_samples)
            self._reset_current()
            if segment is not None:
                completed.append(segment)
            return completed

        if (self._frame_index + 1) * FRAME_SAMPLES - self._start_sample >= self.max_samples:
            segment = self._finish_segment(frame_end)
            self._reset_current()
            if segment is not None:
                completed.append(segment)
        return completed

    def _finish_segment(self, end_sample: int) -> SpeechSegment | None:
        if not self._frames:
            return None
        start = self._start_sample
        end = max(start + FRAME_SAMPLES, min(int(end_sample), start + len(self._frames) * FRAME_SAMPLES))
        speech_end = max(start, self._last_speech_end)
        speech_samples = speech_end - start
        if speech_samples < self.min_speech_frames * FRAME_SAMPLES:
            return None
        data = np.concatenate(self._frames)
        cut = max(0, min(len(data), end - start))
        samples = np.ascontiguousarray(data[:cut], dtype=np.float32)
        if samples.size == 0:
            return None
        return SpeechSegment(
            samples=samples,
            start_ms=int(round(start / SAMPLE_RATE * 1000)),
            end_ms=int(round((start + samples.size) / SAMPLE_RATE * 1000)),
            speech_end_ms=int(round(speech_end / SAMPLE_RATE * 1000)),
        )

    def _reset_current(self) -> None:
        self._active = False
        self._frames = []
        self._start_sample = 0
        self._last_speech_end = 0
        self._silence_frames = 0
        self._preroll.clear()
