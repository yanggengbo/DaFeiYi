"""直播字幕控制器：音频 → VAD → ASR → 翻译 → 字幕窗。

线程模型：

    PortAudio 回调线程 → 有界音频队列
      → _VadThread（Silero VAD，切句）→ 语音段队列
        → _AsrThread（faster-whisper，本地）→ GUI 信号
          → QThreadPool(1) 翻译任务 → GUI 线程更新字幕窗

所有界面更新都在 GUI 线程完成；音频/识别/翻译线程只发信号或队列。
"""
from __future__ import annotations

import logging
import queue
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from .. import langs
from ..config import Config
from ..core.translate import ChainManager
from .asr import AsrError, FasterWhisperAsr, LiveTextFilter
from .audio import (
    AudioBackendError,
    AudioCaptureError,
    SystemAudioCapture,
)
from .models import (
    DEFAULT_ENDPOINT,
    DEFAULT_MODEL_ID,
    MODEL_IDS,
    ModelError,
    ModelSpec,
    is_installed,
    model_dir,
    model_spec,
    model_status,
)
from .subtitle_window import SubtitleWindow
from .translator import LiveTranslator, build_live_chain
from .vad import SileroVadSession, SpeechSegment, VadError, VadSegmenter

log = logging.getLogger("dafeiyi.live")

MIN_TEXT_CHARS = 2


def _clamp_int(value, low: int, high: int, default: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def _clamp_float(value, low: float, high: float, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def _rect_from_value(value) -> QtCore.QRect | None:
    if isinstance(value, dict):
        value = [value.get("x"), value.get("y"), value.get("w"), value.get("h")]
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    try:
        x, y, w, h = (int(item) for item in value)
    except (TypeError, ValueError):
        return None
    if w < 200 or h < 60:
        return None
    return QtCore.QRect(x, y, w, h)


def _rect_to_value(rect: QtCore.QRect | None) -> list[int] | None:
    if rect is None or rect.width() <= 0 or rect.height() <= 0:
        return None
    return [rect.x(), rect.y(), rect.width(), rect.height()]


@dataclass(frozen=True)
class LiveSettings:
    """直播字幕配置（从 ``live`` 配置段解析）。"""

    enabled: bool = False
    src: str = "ja"
    dst: str = "zh-CN"
    audio_source: str = "loopback"
    input_device: str = ""
    asr_model: str = DEFAULT_MODEL_ID
    asr_model_dir: str = ""
    asr_endpoint: str = DEFAULT_ENDPOINT
    asr_device: str = "cpu"
    vad_silence_ms: int = 550
    max_segment_sec: float = 8.0
    min_segment_sec: float = 0.35
    max_queue: int = 3
    max_lag_seconds: float = 10.0
    prompt: str = ""
    show_source: bool = True
    show_previous: bool = True
    subtitle_font_size: int = 26
    subtitle_opacity: float = 0.72
    subtitle_locked: bool = True
    subtitle_geometry: QtCore.QRect | None = None

    @classmethod
    def from_config(cls, config: Config) -> "LiveSettings":
        src = str(config.get("live.src", "ja") or "ja")
        if src not in langs.LANGUAGES:
            src = "ja"
        dst = str(config.get("live.dst", "zh-CN") or "zh-CN")
        if dst not in langs.LANGUAGES:
            dst = "zh-CN"
        source = str(config.get("live.audio_source", "loopback") or "loopback").lower()
        if source not in ("loopback", "mic"):
            source = "loopback"
        model_id = str(config.get("live.asr_model", DEFAULT_MODEL_ID) or DEFAULT_MODEL_ID)
        if model_id not in MODEL_IDS:
            model_id = DEFAULT_MODEL_ID
        device = str(config.get("live.asr_device", "cpu") or "cpu").lower()
        if device not in ("cpu", "auto", "cuda"):
            device = "cpu"
        return cls(
            enabled=bool(config.get("live.enabled", False)),
            src=src,
            dst=dst,
            audio_source=source,
            input_device=str(config.get("live.input_device", "") or ""),
            asr_model=model_id,
            asr_model_dir=str(config.get("live.asr_model_dir", "") or ""),
            asr_endpoint=str(
                config.get("live.asr_endpoint", DEFAULT_ENDPOINT) or DEFAULT_ENDPOINT
            ).strip()
            or DEFAULT_ENDPOINT,
            asr_device=device,
            vad_silence_ms=_clamp_int(config.get("live.vad_silence_ms"), 200, 2000, 550),
            max_segment_sec=_clamp_float(
                config.get("live.max_segment_sec"), 2.0, 20.0, 8.0
            ),
            min_segment_sec=_clamp_float(
                config.get("live.min_segment_sec"), 0.15, 2.0, 0.35
            ),
            max_queue=_clamp_int(config.get("live.max_queue"), 1, 10, 3),
            max_lag_seconds=_clamp_float(
                config.get("live.max_lag_seconds"), 3.0, 60.0, 10.0
            ),
            prompt=str(config.get("live.prompt", "") or ""),
            show_source=bool(config.get("live.show_source", True)),
            show_previous=bool(config.get("live.show_previous", True)),
            subtitle_font_size=_clamp_int(
                config.get("live.subtitle_font_size"), 16, 48, 26
            ),
            subtitle_opacity=_clamp_float(
                config.get("live.subtitle_opacity"), 0.2, 1.0, 0.72
            ),
            subtitle_locked=bool(config.get("live.subtitle_locked", True)),
            subtitle_geometry=_rect_from_value(config.get("live.subtitle_geometry")),
        )

    @property
    def model(self) -> ModelSpec:
        return model_spec(self.asr_model)

    @property
    def model_path(self) -> Path:
        return model_dir(self.model, self.asr_model_dir)

    @property
    def model_installed(self) -> bool:
        return is_installed(self.model_path, self.model)


class _VadThread(QtCore.QThread):
    """消费音频队列，运行 Silero VAD，把语音段推给 ASR 队列。"""

    failed = QtCore.Signal(str)
    dropped = QtCore.Signal(int)

    def __init__(
        self,
        settings: LiveSettings,
        audio_queue: queue.Queue,
        segment_queue: queue.Queue,
        parent=None,
    ):
        super().__init__(parent)
        self.settings = settings
        self.audio_queue = audio_queue
        self.segment_queue = segment_queue
        self._stop_event = threading.Event()
        self._session: SileroVadSession | None = None

    def request_stop(self) -> None:
        self._stop_event.set()
        try:
            self.audio_queue.put_nowait(None)
        except queue.Full:
            pass

    def run(self) -> None:  # noqa: D401
        try:
            self._session = SileroVadSession()
            segmenter = VadSegmenter(
                self._session.probability,
                min_speech_ms=max(250, int(self.settings.min_segment_sec * 1000)),
                min_silence_ms=self.settings.vad_silence_ms,
                max_segment_sec=self.settings.max_segment_sec,
            )
        except Exception as exc:  # noqa: BLE001 - VAD 不可用时停止直播
            self.failed.emit(f"VAD 初始化失败：{exc}")
            return

        while not self._stop_event.is_set():
            try:
                item = self.audio_queue.get(timeout=0.2)
            except queue.Empty:
                continue
            if item is None:
                break
            for segment in segmenter.feed(item):
                self._push(segment)
        for segment in segmenter.flush():
            self._push(segment)

    def _push(self, segment: SpeechSegment) -> None:
        if segment.samples.size == 0:
            return
        ended_at = time.monotonic() - max(
            0.0, (segment.end_ms - segment.speech_end_ms) / 1000.0
        )
        item = {
            "samples": segment.samples,
            "start_ms": segment.start_ms,
            "end_ms": segment.end_ms,
            "speech_end_ms": segment.speech_end_ms,
            "captured_at": ended_at,
        }
        try:
            self.segment_queue.put_nowait(item)
        except queue.Full:
            try:
                self.segment_queue.get_nowait()
            except queue.Empty:
                pass
            try:
                self.segment_queue.put_nowait(item)
            except queue.Full:
                pass
            self.dropped.emit(1)


class _AsrThread(QtCore.QThread):
    """加载 faster-whisper，消费语音段，输出清理后的识别文本。"""

    ready = QtCore.Signal()
    recognized = QtCore.Signal(dict)
    failed = QtCore.Signal(str)
    fatal = QtCore.Signal(str)
    status = QtCore.Signal(str, str)

    def __init__(
        self,
        settings: LiveSettings,
        segment_queue: queue.Queue,
        parent=None,
    ):
        super().__init__(parent)
        self.settings = settings
        self.segment_queue = segment_queue
        self._stop_event = threading.Event()
        self._asr: FasterWhisperAsr | None = None

    def request_stop(self) -> None:
        self._stop_event.set()
        try:
            self.segment_queue.put_nowait(None)
        except queue.Full:
            pass

    def run(self) -> None:  # noqa: D401
        try:
            self._asr = FasterWhisperAsr(
                self.settings.model_path,
                language=self.settings.src,
                device=self.settings.asr_device,
            )
            self.status.emit("正在加载识别模型…", "loading")
            self._asr.load()
        except Exception as exc:  # noqa: BLE001 - 模型错误是致命错误
            self.fatal.emit(f"识别模型加载失败：{exc}")
            return
        self.ready.emit()

        text_filter = LiveTextFilter()
        while not self._stop_event.is_set():
            try:
                item = self.segment_queue.get(timeout=0.2)
            except queue.Empty:
                continue
            if item is None:
                break
            self.status.emit("正在识别…", "working")
            try:
                result = self._asr.transcribe(item["samples"])
            except AsrError as exc:
                self.failed.emit(str(exc))
                self.status.emit("正在听声音…", "listening")
                continue
            except Exception as exc:  # noqa: BLE001 - 识别失败不能中断直播
                self.failed.emit(f"识别失败：{exc}")
                self.status.emit("正在听声音…", "listening")
                continue
            text, reason = text_filter.evaluate(result)
            if not text:
                if reason:
                    log.debug("识别结果被过滤：%s", reason)
                self.status.emit("正在听声音…", "listening")
                continue
            self.recognized.emit(
                {
                    "text": text,
                    "start_ms": item.get("start_ms", 0),
                    "end_ms": item.get("end_ms", 0),
                    "speech_end_ms": item.get("speech_end_ms", 0),
                    "captured_at": item.get("captured_at", time.monotonic()),
                    "asr_duration": result.duration,
                    "no_speech_prob": result.no_speech_prob,
                }
            )
            self.status.emit("正在听声音…", "listening")
        if self._asr is not None:
            self._asr.close()


class _TranslateSignals(QtCore.QObject):
    done = QtCore.Signal(dict)
    failed = QtCore.Signal(dict)


class _TranslateTask(QtCore.QRunnable):
    def __init__(
        self,
        translator: LiveTranslator,
        text: str,
        src: str,
        dst: str,
        meta: dict,
        sequence: int,
    ):
        super().__init__()
        self.signals = _TranslateSignals()
        self.translator = translator
        self.text = text
        self.src = src
        self.dst = dst
        self.meta = meta
        self.sequence = sequence

    def run(self) -> None:  # noqa: D401
        try:
            translated, engine = self.translator.translate(self.text, self.src, self.dst)
        except Exception as exc:  # noqa: BLE001 - 回到界面显示
            self.signals.failed.emit(
                {"sequence": self.sequence, "meta": self.meta, "error": str(exc)}
            )
            return
        self.signals.done.emit(
            {
                "sequence": self.sequence,
                "meta": self.meta,
                "source": self.text,
                "translated": translated,
                "engine": engine,
            }
        )


class LiveController(QtCore.QObject):
    """直播字幕总控制器。"""

    running_changed = QtCore.Signal(bool)
    paused_changed = QtCore.Signal(bool)
    status_changed = QtCore.Signal(str, str)
    subtitle_ready = QtCore.Signal(dict)
    level_changed = QtCore.Signal(int)
    model_required = QtCore.Signal(str, str)
    error = QtCore.Signal(str)
    locked_changed = QtCore.Signal(bool)

    _audio_error = QtCore.Signal(str)
    _audio_level = QtCore.Signal(int)

    def __init__(
        self,
        app: QtWidgets.QApplication,
        config: Config,
        chain: ChainManager | None = None,
        *,
        notify: Callable[[str, str], None] | None = None,
        open_settings: Callable[[], None] | None = None,
        window_factory: Callable[[LiveSettings], SubtitleWindow] | None = None,
        parent: QtCore.QObject | None = None,
    ):
        super().__init__(parent)
        self.app = app
        self.config = config
        self._notify = notify
        self._open_settings = open_settings
        self._window_factory = window_factory or self._default_window
        self._settings = LiveSettings.from_config(config)
        self._chain = chain or build_live_chain(config)
        self._translator = LiveTranslator(self._chain)
        self._window: SubtitleWindow | None = None
        self._capture: SystemAudioCapture | None = None
        self._vad_thread: _VadThread | None = None
        self._asr_thread: _AsrThread | None = None
        self._audio_queue: queue.Queue = queue.Queue(maxsize=64)
        self._segment_queue: queue.Queue = queue.Queue(maxsize=6)
        self._running = False
        self._paused = False
        self._starting = False
        self._shutting_down = False
        self._pending_translations = 0
        self._sequence = 0
        self._last_displayed = 0
        self._level = 0
        self._status = "已停止"
        self._status_level = "paused"
        self._silent_since = 0.0
        self._warning_shown = False
        self._last_frames = 0
        self._tasks: set[_TranslateTask] = set()
        self._pool = QtCore.QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._watchdog = QtCore.QTimer(self)
        self._watchdog.setInterval(2000)
        self._watchdog.timeout.connect(self._on_watchdog)
        self._save_timer = QtCore.QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(600)
        self._save_timer.timeout.connect(self._save_window_state)

        self._audio_error.connect(self._on_audio_error)
        self._audio_level.connect(self._on_audio_level)

    # ------------------------------------------------------------------
    # 属性
    # ------------------------------------------------------------------
    @property
    def running(self) -> bool:
        return self._running

    @property
    def paused(self) -> bool:
        return self._paused

    @property
    def available(self) -> bool:
        return bool(self._translator.engines)

    @property
    def settings(self) -> LiveSettings:
        return self._settings

    @property
    def window(self) -> SubtitleWindow | None:
        return self._window

    @property
    def level(self) -> int:
        return self._level

    @property
    def status_text(self) -> str:
        return self._status

    @property
    def model_installed(self) -> bool:
        return self._settings.model_installed

    def model_status(self) -> dict:
        return model_status(self._settings.model, self._settings.asr_model_dir)

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    def start(self) -> None:
        if self._shutting_down:
            return
        if self._running:
            self._raise_window()
            return
        self._reload_settings()
        if not self._translator.engines:
            message = "未启用任何翻译引擎，请打开设置配置 OpenAI 兼容引擎。"
            self._set_status(message, "error")
            self.error.emit(message)
            return
        if not self.model_installed:
            spec = self._settings.model
            self.model_required.emit(spec.id, spec.size_text)
            self._set_status(
                f"还没有下载识别模型 {spec.id}（约 {spec.size_text}），请前往设置 → 直播字幕下载。",
                "error",
            )
            return
        if self._starting:
            return
        self._starting = True
        self._paused = False
        self._last_frames = 0
        self._silent_since = time.monotonic()
        self._warning_shown = False
        window = self._ensure_window()
        window.clear()
        window.set_status("正在加载识别模型…", "loading")
        window.show()
        window.set_locked(self._settings.subtitle_locked, emit=False)
        window.raise_()
        self._set_status("正在加载识别模型…", "loading")

        self._asr_thread = _AsrThread(self._settings, self._segment_queue, self)
        self._asr_thread.ready.connect(self._on_asr_ready)
        self._asr_thread.recognized.connect(self._on_recognized)
        self._asr_thread.failed.connect(self._on_asr_failed)
        self._asr_thread.fatal.connect(self._on_asr_fatal)
        self._asr_thread.status.connect(self._on_thread_status)
        self._asr_thread.finished.connect(self._on_asr_finished)
        self._asr_thread.start()

    def stop(self) -> None:
        if not self._running and not self._starting and self._window is None:
            return
        was_running = self._running
        self._running = False
        self._paused = False
        self._starting = False
        self._watchdog.stop()
        self._stop_capture()
        if self._vad_thread is not None:
            self._vad_thread.request_stop()
            self._vad_thread.wait(2500)
            self._vad_thread = None
        if self._asr_thread is not None:
            self._asr_thread.request_stop()
            if not self._asr_thread.wait(5000):
                log.warning("ASR 线程未在 5 秒内退出")
            self._asr_thread = None
        self._drain_queues()
        self._pending_translations = 0
        if self._window is not None:
            self._window.set_status("已停止", "paused")
            self._window.hide()
        self._set_status("已停止", "paused")
        if was_running or True:
            self.running_changed.emit(False)
            self.paused_changed.emit(False)
        log.info("直播字幕已停止")

    def toggle(self) -> None:
        if self._running or self._starting:
            self.stop()
        else:
            self.start()

    def pause(self) -> None:
        if not self._running or self._paused:
            return
        self._paused = True
        self._stop_capture()
        if self._vad_thread is not None:
            self._vad_thread.request_stop()
            self._vad_thread.wait(2000)
            self._vad_thread = None
        self._drain_queues()
        if self._window is not None:
            self._window.set_status("已暂停（点击托盘继续）", "paused")
        self._set_status("已暂停", "paused")
        self.paused_changed.emit(True)

    def resume(self) -> None:
        if not self._running or not self._paused:
            return
        if self._vad_thread is None:
            self._vad_thread = _VadThread(
                self._settings, self._audio_queue, self._segment_queue, self
            )
            self._vad_thread.failed.connect(self._on_vad_failed)
            self._vad_thread.dropped.connect(self._on_dropped)
            self._vad_thread.start()
        self._paused = False
        if not self._start_capture():
            self._paused = True
            self.stop()
            return
        self._set_status("正在听声音…", "listening")
        if self._window is not None:
            self._window.set_status("正在听声音…", "listening")
        self.paused_changed.emit(False)

    def shutdown(self) -> None:
        self._shutting_down = True
        self.stop()
        self._save_window_state()
        if self._window is not None:
            try:
                self._window.close()
            except RuntimeError:
                pass
            self._window = None

    # ------------------------------------------------------------------
    # 音频/线程
    # ------------------------------------------------------------------
    def _on_asr_ready(self) -> None:
        if not self._starting or self._shutting_down:
            return
        self._vad_thread = _VadThread(
            self._settings, self._audio_queue, self._segment_queue, self
        )
        self._vad_thread.failed.connect(self._on_vad_failed)
        self._vad_thread.dropped.connect(self._on_dropped)
        self._vad_thread.start()
        if not self._start_capture():
            self.stop()
            return
        self._starting = False
        self._running = True
        self._paused = False
        self._watchdog.start()
        self._set_status("正在听声音…", "listening")
        if self._window is not None:
            self._window.set_status("正在听声音…", "listening")
        self.running_changed.emit(True)
        self.paused_changed.emit(False)
        log.info(
            "直播字幕已启动：%s → %s，模型=%s，设备=%s",
            self._settings.src,
            self._settings.dst,
            self._settings.asr_model,
            self._capture.device.name if self._capture and self._capture.device else "默认",
        )

    def _start_capture(self) -> bool:
        self._stop_capture()
        self._drain_audio()
        self._capture = SystemAudioCapture(
            source=self._settings.audio_source,
            device_name=self._settings.input_device,
            on_audio=self._enqueue_audio,
            on_error=self._audio_error.emit,
            on_level=self._audio_level.emit,
        )
        try:
            self._capture.start()
        except (AudioBackendError, AudioCaptureError) as exc:
            self._set_status(str(exc), "error")
            self.error.emit(str(exc))
            if self._notify:
                self._notify("直播字幕无法开始", str(exc))
            self._capture = None
            return False
        self._last_frames = self._capture.frames
        return True

    def _stop_capture(self) -> None:
        capture = self._capture
        self._capture = None
        if capture is not None:
            try:
                capture.stop()
            except Exception:  # noqa: BLE001
                log.debug("停止音频采集失败", exc_info=True)

    def _enqueue_audio(self, samples: np.ndarray) -> None:
        try:
            self._audio_queue.put_nowait(samples)
        except queue.Full:
            try:
                self._audio_queue.get_nowait()
            except queue.Empty:
                pass
            try:
                self._audio_queue.put_nowait(samples)
            except queue.Full:
                pass

    def _drain_audio(self) -> None:
        while True:
            try:
                self._audio_queue.get_nowait()
            except queue.Empty:
                break

    def _drain_queues(self) -> None:
        self._drain_audio()
        while True:
            try:
                self._segment_queue.get_nowait()
            except queue.Empty:
                break

    def _on_audio_error(self, message: str) -> None:
        if not self._running and not self._starting:
            return
        self._set_status(f"音频采集中断：{message}", "error")
        self.error.emit(f"音频采集中断：{message}")
        if self._notify:
            self._notify("直播字幕已停止", f"音频采集中断：{message}")
        self.stop()

    def _on_audio_level(self, level: int) -> None:
        self._level = max(0, min(100, int(level)))
        self.level_changed.emit(self._level)
        if self._level > 0:
            self._silent_since = time.monotonic()
            self._warning_shown = False

    def _on_vad_failed(self, message: str) -> None:
        self._set_status(message, "error")
        self.error.emit(message)
        self.stop()

    def _on_asr_failed(self, message: str) -> None:
        self._set_status(f"识别失败：{message}", "error")
        self.error.emit(message)

    def _on_asr_fatal(self, message: str) -> None:
        self._set_status(message, "error")
        self.error.emit(message)
        if self._notify:
            self._notify("直播字幕无法开始", message)
        self.stop()

    def _on_asr_finished(self) -> None:
        log.debug("ASR 线程退出")

    def _on_thread_status(self, text: str, level: str) -> None:
        if self._running or self._starting:
            self._set_status(text, level)

    # ------------------------------------------------------------------
    # 识别/翻译
    # ------------------------------------------------------------------
    def _on_recognized(self, payload: dict) -> None:
        if not self._running or self._paused:
            return
        text = str(payload.get("text") or "").strip()
        if len(text) < MIN_TEXT_CHARS:
            return
        now = time.monotonic()
        captured_at = float(payload.get("captured_at") or now)
        if now - captured_at > self._settings.max_lag_seconds:
            self._set_status("字幕延迟，已跳过旧句", "working")
            return
        if self._pending_translations >= self._settings.max_queue:
            self._set_status("翻译排队过多，已跳过旧句", "working")
            return
        self._sequence += 1
        sequence = self._sequence
        self._pending_translations += 1
        task = _TranslateTask(
            self._translator,
            text,
            self._settings.src,
            self._settings.dst,
            payload,
            sequence,
        )
        task.signals.done.connect(lambda result, t=task: self._on_translated(t, result))
        task.signals.failed.connect(
            lambda result, t=task: self._on_translate_failed(t, result)
        )
        self._tasks.add(task)
        self._pool.start(task)
        self._set_status("正在翻译…", "working")

    def _on_translated(self, task: _TranslateTask, result: dict) -> None:
        self._tasks.discard(task)
        if self._pending_translations > 0:
            self._pending_translations -= 1
        if not self._running or self._paused:
            return
        sequence = int(result.get("sequence") or 0)
        meta = result.get("meta") or {}
        if sequence <= self._last_displayed:
            return
        self._last_displayed = sequence
        latency = time.monotonic() - float(meta.get("captured_at") or time.monotonic())
        source = str(result.get("source") or "")
        translated = str(result.get("translated") or "")
        engine = str(result.get("engine") or "")
        if self._window is not None:
            self._window.push(source, translated, engine, latency)
            self._window.set_status("正在听声音…", "listening")
        self.subtitle_ready.emit(
            {
                "source": source,
                "translated": translated,
                "engine": engine,
                "latency": latency,
                "src": self._settings.src,
                "dst": self._settings.dst,
                "mode": "live",
            }
        )
        self._set_status("正在听声音…", "listening")
        log.info(
            "直播字幕：语音 %.2fs → 总延迟 %.2fs（%s）",
            float(meta.get("asr_duration") or 0.0),
            latency,
            engine,
        )

    def _on_translate_failed(self, task: _TranslateTask, result: dict) -> None:
        self._tasks.discard(task)
        if self._pending_translations > 0:
            self._pending_translations -= 1
        if not self._running or self._paused:
            return
        message = str(result.get("error") or "翻译失败")
        self._set_status(f"翻译失败：{message}", "error")
        self.error.emit(message)
        meta = result.get("meta") or {}
        source = str(meta.get("text") or "")
        if source and self._window is not None:
            self._window.push(source, "⚠ 翻译失败，请检查翻译引擎", "", None)
            self._window.set_status("翻译失败，请检查翻译引擎", "error")

    def _on_dropped(self, _count: int) -> None:
        self._set_status("处理速度跟不上，已跳过部分旧音频", "working")

    # ------------------------------------------------------------------
    # 监视
    # ------------------------------------------------------------------
    def _on_watchdog(self) -> None:
        if not self._running or self._paused:
            return
        capture = self._capture
        if capture is None:
            return
        now = time.monotonic()
        last = capture.last_frame_at
        if last > 0 and now - last > 3.0:
            message = "音频设备没有数据了（可能被拔出/切换）"
            self._set_status(message, "error")
            self.error.emit(message)
            if self._notify:
                self._notify("直播字幕已停止", message)
            self.stop()
            return
        if capture.frames > self._last_frames:
            self._last_frames = capture.frames
        if self._level <= 0:
            if now - self._silent_since > 8.0 and not self._warning_shown:
                self._warning_shown = True
                self._set_status(
                    "没有检测到声音：请确认扬声器未静音，或该内容受 DRM 保护",
                    "info",
                )
                if self._window is not None:
                    self._window.set_status(
                        "没有检测到声音：请确认扬声器未静音/DRM 限制", "info"
                    )
        else:
            self._silent_since = now
            self._warning_shown = False

    # ------------------------------------------------------------------
    # 配置/窗口
    # ------------------------------------------------------------------
    def _reload_settings(self) -> None:
        self._settings = LiveSettings.from_config(self.config)
        self._chain = build_live_chain(self.config)
        self._translator = LiveTranslator(self._chain)
        if self._window is not None:
            self._window.set_style(
                font_size=self._settings.subtitle_font_size,
                opacity=self._settings.subtitle_opacity,
                show_source=self._settings.show_source,
                show_previous=self._settings.show_previous,
            )

    def apply_config(self, chain: ChainManager | None = None) -> None:
        old = self._settings
        was_active = self._running or self._starting
        new = LiveSettings.from_config(self.config)
        self._settings = new
        self._chain = build_live_chain(self.config)
        self._translator = LiveTranslator(self._chain)
        if self._window is not None:
            self._window.set_style(
                font_size=new.subtitle_font_size,
                opacity=new.subtitle_opacity,
                show_source=new.show_source,
                show_previous=new.show_previous,
            )
            if new.subtitle_locked != self._window.locked:
                self._window.set_locked(new.subtitle_locked, emit=False)
        restart_fields = (
            "src",
            "dst",
            "audio_source",
            "input_device",
            "asr_model",
            "asr_model_dir",
            "asr_endpoint",
            "asr_device",
            "vad_silence_ms",
            "max_segment_sec",
            "min_segment_sec",
        )
        need_restart = any(getattr(old, field) != getattr(new, field) for field in restart_fields)
        if was_active and need_restart:
            self.stop()
            QtCore.QTimer.singleShot(0, self.start)
        log.info(
            "直播字幕设置已更新（运行中=%s，需重启=%s）",
            was_active,
            need_restart,
        )

    def _default_window(self, settings: LiveSettings) -> SubtitleWindow:
        window = SubtitleWindow(
            font_size=settings.subtitle_font_size,
            opacity=settings.subtitle_opacity,
            show_source=settings.show_source,
            show_previous=settings.show_previous,
            locked=settings.subtitle_locked,
            geometry=settings.subtitle_geometry,
        )
        return window

    def _ensure_window(self) -> SubtitleWindow:
        if self._window is None:
            window = self._window_factory(self._settings)
            window.geometry_changed.connect(self._on_window_geometry_changed)
            window.lock_changed.connect(self._on_window_lock_changed)
            window.settings_requested.connect(self._on_window_settings)
            window.close_requested.connect(self.stop)
            self._window = window
        return self._window

    def _raise_window(self) -> None:
        if self._window is not None:
            self._window.show()
            self._window.raise_()
            self._window.set_locked(self._settings.subtitle_locked, emit=False)

    def edit_subtitles(self) -> None:
        window = self._ensure_window()
        window.set_style(
            font_size=self._settings.subtitle_font_size,
            opacity=self._settings.subtitle_opacity,
            show_source=self._settings.show_source,
            show_previous=self._settings.show_previous,
        )
        window.trigger_preview()
        window.set_locked(False, emit=False)
        self.config.set("live.subtitle_locked", False)
        self._save_timer.start()
        self.locked_changed.emit(False)

    def lock_subtitles(self) -> None:
        if self._window is None:
            self.config.set("live.subtitle_locked", True)
            self._save_timer.start()
            return
        self._window.set_locked(True, emit=False)
        self.config.set("live.subtitle_locked", True)
        self._save_timer.start()
        if not self._running:
            self._window.hide()
        self.locked_changed.emit(True)

    def set_locked(self, locked: bool) -> None:
        if locked:
            self.lock_subtitles()
        else:
            self.edit_subtitles()

    def reset_subtitle_position(self) -> None:
        window = self._ensure_window()
        window.reset_position()
        self._on_window_geometry_changed(window.geometry())
        if not self._running:
            window.hide()

    def _on_window_geometry_changed(self, rect: QtCore.QRect) -> None:
        self.config.set("live.subtitle_geometry", _rect_to_value(rect))
        self._save_timer.start()

    def _on_window_lock_changed(self, locked: bool) -> None:
        self.config.set("live.subtitle_locked", bool(locked))
        self._save_timer.start()
        if locked and not self._running and self._window is not None:
            self._window.hide()
        self.locked_changed.emit(bool(locked))

    def _on_window_settings(self) -> None:
        if self._open_settings is not None:
            self._open_settings()

    def _save_window_state(self) -> None:
        if self._window is not None:
            self.config.set(
                "live.subtitle_geometry", _rect_to_value(self._window.geometry())
            )
            self.config.set("live.subtitle_locked", bool(self._window.locked))
        try:
            self.config.save()
        except OSError:
            log.warning("保存直播字幕窗口位置失败", exc_info=True)

    def maybe_autostart(self) -> None:
        if bool(self.config.get("live.enabled", False)) and not self._running:
            self.start()

    def _set_status(self, text: str, level: str = "info") -> None:
        text = str(text or "")
        if text == self._status and level == self._status_level:
            return
        self._status = text
        self._status_level = level
        self.status_changed.emit(text, level)
        if self._window is not None:
            self._window.set_status(text, level)
