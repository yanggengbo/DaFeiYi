"""直播字幕的音频采集与预处理。

负责三件事：

1. 用 PyAudioWPatch 枚举 Windows WASAPI 的扬声器回环设备（以及麦克风）；
2. 以设备原生采样率采集，降混为单声道，流式重采样到 16 kHz；
3. 把音频块交给 VAD，并提供电平、设备测试和音频文件读取工具。

音频只在本机内存中流转，不写文件、不上传。``pyaudiowpatch``、``av`` 都在
真正用到时才导入，保证无音频依赖的环境（例如单元测试、--selftest）也能
正常导入本模块。
"""
from __future__ import annotations

import logging
import math
import queue
import threading
import time
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

log = logging.getLogger("dafeiyi.live.audio")

TARGET_SAMPLE_RATE = 16000
#: 回调每次给 VAD 的音频块（约 20ms @48k，重采样后约 1024/3 个样本）
DEFAULT_FRAMES_PER_BUFFER = 1024
#: 60 dB 动态范围映射到 0~100 的电平显示
LEVEL_FLOOR_DB = -60.0


class AudioBackendError(Exception):
    """音频后端不可用（未安装 pyaudiowpatch、无音频服务等）。"""


class AudioCaptureError(Exception):
    """打开或采集音频设备时出错。"""


# ---------------------------------------------------------------------------
# 数据模型
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class CaptureDevice:
    """一个可采集的音频设备。"""

    index: int
    name: str
    channels: int = 2
    sample_rate: int = 48000
    source: str = "loopback"  # loopback / mic
    is_default: bool = False

    @property
    def label(self) -> str:
        kind = "系统声音" if self.source == "loopback" else "麦克风"
        suffix = "（默认）" if self.is_default else ""
        return f"{self.name} · {kind}{suffix}"


@dataclass(frozen=True)
class AudioTestResult:
    """测试采集返回的电平统计。"""

    ok: bool
    peak: float
    average: float
    percent: int
    seconds: float
    error: str = ""

    def summary(self) -> str:
        if not self.ok:
            return self.error or "没有采集到音频"
        if self.percent <= 0:
            return "采集正常，但没有检测到声音（请确认没有静音/DRM 保护）"
        if self.percent < 8:
            return "采集正常，声音偏小"
        return f"采集正常，电平 {self.percent}%"


# ---------------------------------------------------------------------------
# 纯音频处理（便于单元测试）
# ---------------------------------------------------------------------------
class StreamResampler:
    """有状态的流式重采样器（线性插值，跨块连续）。

    直播音频以 48k/44.1k 立体声回调到达，而 Whisper/Silero 需要 16k 单声道。
    每个块单独插值会在块边界产生跳变；这里保留上一块最后一个样本和
    小数相位，使输出在块之间连续。
    """

    def __init__(self, src_rate: int, dst_rate: int = TARGET_SAMPLE_RATE):
        self.src_rate = max(1, int(src_rate))
        self.dst_rate = max(1, int(dst_rate))
        self.step = self.src_rate / self.dst_rate
        self._pos = 0.0
        self._last: float | None = None

    @property
    def passthrough(self) -> bool:
        return self.src_rate == self.dst_rate

    def reset(self) -> None:
        self._pos = 0.0
        self._last = None

    def process(self, samples: np.ndarray) -> np.ndarray:
        x = np.asarray(samples, dtype=np.float32).reshape(-1)
        if x.size == 0:
            return x
        if self.passthrough:
            return x

        if self._last is None:
            data = x
            base = 0.0
        else:
            data = np.concatenate((np.asarray([self._last], dtype=np.float32), x))
            base = -1.0

        end = base + data.size - 1
        n_out = 0
        if self._pos <= end:
            n_out = int(math.floor((end - self._pos) / self.step)) + 1
            positions = self._pos + np.arange(n_out, dtype=np.float64) * self.step
            out = np.interp(
                positions,
                base + np.arange(data.size, dtype=np.float64),
                data,
            ).astype(np.float32)
        else:
            out = np.empty(0, dtype=np.float32)

        self._pos = self._pos + n_out * self.step - x.size
        self._last = float(x[-1])
        return out


def resample_audio(samples: np.ndarray, src_rate: int, dst_rate: int = TARGET_SAMPLE_RATE) -> np.ndarray:
    """一次性重采样（用于测试/音频文件）；流式采集请用 :class:`StreamResampler`。"""
    resampler = StreamResampler(src_rate, dst_rate)
    return resampler.process(np.asarray(samples, dtype=np.float32).reshape(-1))


def downmix_mono(frames: np.ndarray, channels: int) -> np.ndarray:
    """把多声道 int16 样本降混为 float32 单声道（-1.0~1.0）。"""
    data = np.asarray(frames)
    channels = max(1, int(channels))
    if channels > 1:
        usable = (data.size // channels) * channels
        data = data[:usable].reshape(-1, channels)
        mono = data.astype(np.float32).mean(axis=1)
    else:
        mono = data.astype(np.float32).reshape(-1)
    if data.dtype.kind in "iu":
        scale = 32768.0 if data.dtype.itemsize <= 2 else float(2 ** (8 * data.dtype.itemsize - 1))
        mono = mono / scale
    return mono.astype(np.float32, copy=False)


def pcm16_to_mono(in_data: bytes, channels: int) -> np.ndarray:
    frames = np.frombuffer(in_data, dtype=np.int16)
    return downmix_mono(frames, channels)


def rms(samples: np.ndarray) -> float:
    data = np.asarray(samples, dtype=np.float32).reshape(-1)
    if data.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(data))))


def level_percent(value: float) -> int:
    """RMS 幅度（0~1）映射为 0~100 的界面电平。"""
    if value <= 0.0:
        return 0
    db = 20.0 * math.log10(max(value, 1e-9))
    percent = (db - LEVEL_FLOOR_DB) / -LEVEL_FLOOR_DB * 100.0
    return int(max(0, min(100, round(percent))))


# ---------------------------------------------------------------------------
# 设备枚举
# ---------------------------------------------------------------------------
def _info_to_device(info: dict, *, source: str, default_index: int | None) -> CaptureDevice:
    index = int(info.get("index", -1))
    channels = max(1, int(info.get("maxInputChannels") or 2))
    try:
        sample_rate = int(round(float(info.get("defaultSampleRate") or 48000)))
    except (TypeError, ValueError):
        sample_rate = 48000
    return CaptureDevice(
        index=index,
        name=str(info.get("name") or f"设备 {index}"),
        channels=channels,
        sample_rate=max(8000, sample_rate),
        source=source,
        is_default=bool(default_index is not None and index == default_index),
    )


def _list_loopback_devices(pa) -> list[CaptureDevice]:
    default_index: int | None = None
    try:
        default_info = pa.get_default_wasapi_loopback()
        default_index = int(default_info.get("index", -1))
    except Exception:  # noqa: BLE001 - 没有默认回环设备时继续枚举
        default_index = None
    devices: list[CaptureDevice] = []
    try:
        infos = list(pa.get_loopback_device_info_generator())
    except Exception as exc:  # noqa: BLE001
        raise AudioBackendError(f"枚举系统声音设备失败：{exc}") from exc
    for info in infos:
        device = _info_to_device(info, source="loopback", default_index=default_index)
        if device.index >= 0:
            devices.append(device)
    # 某些驱动不提供默认回环索引，退化为按名称匹配默认扬声器
    if devices and default_index is None:
        try:
            speaker = pa.get_default_wasapi_device(d_out=True)
            speaker_name = str(speaker.get("name") or "")
            for i, device in enumerate(devices):
                if speaker_name and speaker_name in device.name:
                    devices[i] = CaptureDevice(
                        index=device.index,
                        name=device.name,
                        channels=device.channels,
                        sample_rate=device.sample_rate,
                        source=device.source,
                        is_default=True,
                    )
                    break
        except Exception:  # noqa: BLE001
            pass
    return devices


def _list_microphones(pa) -> list[CaptureDevice]:
    default_index: int | None = None
    try:
        default_info = pa.get_default_input_device_info()
        default_index = int(default_info.get("index", -1))
    except Exception:  # noqa: BLE001
        default_index = None
    devices: list[CaptureDevice] = []
    try:
        count = int(pa.get_device_count())
    except Exception as exc:  # noqa: BLE001
        raise AudioBackendError(f"枚举麦克风失败：{exc}") from exc
    for index in range(count):
        try:
            info = pa.get_device_info_by_index(index)
        except Exception:  # noqa: BLE001 - 单个设备异常不影响其他设备
            continue
        if int(info.get("maxInputChannels") or 0) <= 0:
            continue
        if info.get("isLoopbackDevice"):
            continue
        device = _info_to_device(info, source="mic", default_index=default_index)
        if device.index >= 0:
            devices.append(device)
    return devices


def _list_devices(pa, source: str = "all") -> list[CaptureDevice]:
    source = source if source in ("loopback", "mic") else "all"
    devices: list[CaptureDevice] = []
    if source in ("loopback", "all"):
        devices.extend(_list_loopback_devices(pa))
    if source in ("mic", "all"):
        devices.extend(_list_microphones(pa))
    return devices


def list_capture_devices(source: str = "all") -> list[CaptureDevice]:
    """枚举可采集设备（需要 pyaudiowpatch）。"""
    try:
        import pyaudiowpatch as pyaudio
    except ImportError as exc:  # pragma: no cover - 依赖正常情况下不会走到
        raise AudioBackendError(
            "缺少音频采集组件 pyaudiowpatch，请重新安装本程序或运行 "
            "pip install pyaudiowpatch"
        ) from exc
    try:
        pa = pyaudio.PyAudio()
    except Exception as exc:  # noqa: BLE001
        raise AudioBackendError(f"初始化音频服务失败：{exc}") from exc
    try:
        return _list_devices(pa, source)
    finally:
        try:
            pa.terminate()
        except Exception:  # noqa: BLE001
            pass


def select_device(devices: list[CaptureDevice], name: str = "") -> CaptureDevice | None:
    """从设备列表中选出配置里指定的设备；空名称选默认设备。

    设备索引可能因插拔而变化，因此配置里保存的是设备名称。
    """
    if not devices:
        return None
    wanted = (name or "").strip()
    if wanted:
        for device in devices:
            if device.name == wanted:
                return device
        lowered = wanted.lower()
        for device in devices:
            if lowered in device.name.lower():
                return device
    for device in devices:
        if device.is_default:
            return device
    return devices[0]


# ---------------------------------------------------------------------------
# 系统声音 / 麦克风采集
# ---------------------------------------------------------------------------
class SystemAudioCapture:
    """WASAPI 回环（或麦克风）采集，回调中输出 16k 单声道 float32 块。"""

    def __init__(
        self,
        *,
        source: str = "loopback",
        device_name: str = "",
        on_audio: Callable[[np.ndarray], None] | None = None,
        on_error: Callable[[str], None] | None = None,
        on_level: Callable[[int], None] | None = None,
    ):
        self.source = source if source in ("loopback", "mic") else "loopback"
        self.device_name = str(device_name or "")
        self._on_audio = on_audio
        self._on_error = on_error
        self._on_level = on_level
        self._pa = None
        self._stream = None
        self._pyaudio = None
        self._channels = 0
        self._device: CaptureDevice | None = None
        self._resampler: StreamResampler | None = None
        self._running = False
        self._error_reported = False
        self._frames = 0
        self._level_value = 0
        self._level_at = 0.0
        self._last_frame_at = 0.0

    # ---------- 属性 ----------
    @property
    def running(self) -> bool:
        return self._running

    @property
    def device(self) -> CaptureDevice | None:
        return self._device

    @property
    def level(self) -> int:
        return self._level_value

    @property
    def frames(self) -> int:
        return self._frames

    @property
    def last_frame_at(self) -> float:
        return self._last_frame_at

    # ---------- 生命周期 ----------
    def start(self) -> None:
        if self._running:
            return
        try:
            import pyaudiowpatch as pyaudio
        except ImportError as exc:
            raise AudioBackendError(
                "缺少音频采集组件 pyaudiowpatch，请重新安装本程序"
            ) from exc

        self._pyaudio = pyaudio
        try:
            self._pa = pyaudio.PyAudio()
        except Exception as exc:  # noqa: BLE001
            raise AudioBackendError(f"初始化音频服务失败：{exc}") from exc

        try:
            devices = _list_devices(self._pa, self.source)
            device = select_device(devices, self.device_name)
            if device is None:
                kind = "系统声音（扬声器回环）" if self.source == "loopback" else "麦克风"
                raise AudioCaptureError(f"没有找到可用的{kind}设备")
            self._device = device
            self._channels = max(1, device.channels)
            self._resampler = StreamResampler(device.sample_rate, TARGET_SAMPLE_RATE)

            frames_per_buffer = DEFAULT_FRAMES_PER_BUFFER
            self._stream = self._pa.open(
                format=pyaudio.paInt16,
                channels=self._channels,
                rate=device.sample_rate,
                input=True,
                input_device_index=device.index,
                frames_per_buffer=frames_per_buffer,
                stream_callback=self._callback,
                start=True,
            )
            self._running = True
            self._error_reported = False
            self._last_frame_at = time.monotonic()
            log.info(
                "直播音频已打开：%s（index=%s, %s Hz, %s 声道）",
                device.name,
                device.index,
                device.sample_rate,
                self._channels,
            )
        except AudioCaptureError:
            self._close_backend()
            raise
        except Exception as exc:  # noqa: BLE001
            self._close_backend()
            raise AudioCaptureError(f"打开音频设备失败：{exc}") from exc

    def emergency_stop(self) -> None:
        """只停采集、不抛异常（用于回调出错/退出）。"""
        self._running = False
        self._close_stream()
        self._close_backend()

    def stop(self) -> None:
        self._running = False
        self._close_stream()
        self._close_backend()

    def snapshot(self) -> dict:
        return {
            "device": self._device.name if self._device else "",
            "source": self.source,
            "frames": self._frames,
            "level": self._level_value,
            "last_frame_at": self._last_frame_at,
            "running": self._running,
        }

    # ---------- 内部 ----------
    def _close_stream(self) -> None:
        stream = self._stream
        self._stream = None
        if stream is not None:
            try:
                stream.stop_stream()
            except Exception:  # noqa: BLE001
                pass
            try:
                stream.close()
            except Exception:  # noqa: BLE001
                pass

    def _close_backend(self) -> None:
        pa = self._pa
        self._pa = None
        if pa is not None:
            try:
                pa.terminate()
            except Exception:  # noqa: BLE001
                pass

    def _report_error(self, message: str) -> None:
        if self._error_reported:
            return
        self._error_reported = True
        log.warning("直播音频错误：%s", message)
        if self._on_error is not None:
            try:
                self._on_error(message)
            except Exception:  # noqa: BLE001
                log.debug("音频错误回调异常", exc_info=True)

    def _callback(self, in_data, frame_count, time_info, status):  # noqa: ANN001
        pyaudio = self._pyaudio
        if pyaudio is None:
            return (None, 0)
        if not self._running:
            return (None, pyaudio.paContinue)
        try:
            mono = pcm16_to_mono(in_data, self._channels)
            if self._resampler is not None:
                samples = self._resampler.process(mono)
            else:
                samples = mono
            if samples.size == 0:
                return (None, pyaudio.paContinue)
            self._frames += int(samples.size)
            now = time.monotonic()
            self._last_frame_at = now
            value = rms(samples)
            if now - self._level_at >= 0.1:
                self._level_at = now
                self._level_value = level_percent(value)
                if self._on_level is not None:
                    try:
                        self._on_level(self._level_value)
                    except Exception:  # noqa: BLE001
                        pass
            if self._on_audio is not None:
                try:
                    self._on_audio(samples)
                except Exception as exc:  # noqa: BLE001 - VAD/队列异常不能拖垮音频线程
                    self._report_error(f"处理音频失败：{exc}")
                    self._running = False
                    return (None, pyaudio.paComplete)
            return (None, pyaudio.paContinue)
        except Exception as exc:  # noqa: BLE001
            self._running = False
            self._report_error(f"音频回调失败：{exc}")
            return (None, pyaudio.paComplete)


# ---------------------------------------------------------------------------
# 设备测试 / 文件读取
# ---------------------------------------------------------------------------
def test_capture(
    *,
    source: str = "loopback",
    device_name: str = "",
    seconds: float = 3.0,
    stop_event: threading.Event | None = None,
) -> AudioTestResult:
    """采集若干秒，返回峰值/平均电平（供设置页“测试音量”）。"""
    levels: list[float] = []
    errors: list[str] = []
    capture = SystemAudioCapture(
        source=source,
        device_name=device_name,
        on_audio=lambda samples: levels.append(rms(samples)),
        on_error=errors.append,
    )
    deadline = time.monotonic() + max(0.5, float(seconds))
    try:
        capture.start()
        while time.monotonic() < deadline:
            if stop_event is not None and stop_event.is_set():
                break
            time.sleep(0.05)
    except (AudioBackendError, AudioCaptureError) as exc:
        return AudioTestResult(False, 0.0, 0.0, 0, seconds, str(exc))
    finally:
        try:
            capture.stop()
        except Exception:  # noqa: BLE001
            pass
    if errors:
        return AudioTestResult(False, 0.0, 0.0, 0, seconds, errors[0])
    peak = max(levels) if levels else 0.0
    average = sum(levels) / len(levels) if levels else 0.0
    return AudioTestResult(
        ok=True,
        peak=peak,
        average=average,
        percent=level_percent(peak),
        seconds=seconds,
    )


def _read_wav_mono(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as wav:
        channels = max(1, wav.getnchannels())
        width = wav.getsampwidth()
        rate = int(wav.getframerate())
        raw = wav.readframes(wav.getnframes())
    if width == 1:
        frames = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
        samples = downmix_mono(frames, channels) if channels > 1 else frames
    elif width == 2:
        samples = pcm16_to_mono(raw, channels)
    elif width == 4:
        data = np.frombuffer(raw, dtype=np.int32).astype(np.float32)
        samples = downmix_mono(data, channels)
    else:
        raise AudioBackendError(f"不支持的 WAV 位深：{width * 8} bit")
    return np.asarray(samples, dtype=np.float32), rate


def _read_av_mono(path: Path) -> tuple[np.ndarray, int]:
    try:
        import av
    except ImportError as exc:  # pragma: no cover - faster-whisper 会安装 av
        raise AudioBackendError("读取该音频格式需要 av 组件") from exc
    chunks: list[np.ndarray] = []
    container = av.open(str(path))
    try:
        stream = next((s for s in container.streams if s.type == "audio"), None)
        if stream is None:
            raise AudioBackendError("文件里没有音频轨道")
        resampler = av.AudioResampler(format="s16", layout="mono", rate=TARGET_SAMPLE_RATE)
        for frame in container.decode(stream):
            for out in resampler.resample(frame):
                arr = out.to_ndarray()
                if arr.ndim > 1:
                    arr = arr.reshape(-1)
                chunks.append(np.asarray(arr, dtype=np.int16))
        for out in resampler.resample(None):
            arr = out.to_ndarray()
            if arr.ndim > 1:
                arr = arr.reshape(-1)
            chunks.append(np.asarray(arr, dtype=np.int16))
    finally:
        container.close()
    if not chunks:
        raise AudioBackendError("没有解码出音频数据")
    data = np.concatenate(chunks).astype(np.float32) / 32768.0
    return data, TARGET_SAMPLE_RATE


def read_audio_file(path: str | Path) -> tuple[np.ndarray, int]:
    """读取音频文件为 float32 单声道；返回 (samples, sample_rate)。

    支持 WAV（标准库）以及 PyAV 能解码的格式（mp3/m4a/flac 等）。
    """
    audio_path = Path(path)
    if not audio_path.is_file():
        raise AudioBackendError(f"音频文件不存在：{audio_path}")
    if audio_path.suffix.lower() == ".wav":
        try:
            return _read_wav_mono(audio_path)
        except wave.Error:
            pass
    return _read_av_mono(audio_path)


def audio_duration(samples: np.ndarray, sample_rate: int = TARGET_SAMPLE_RATE) -> float:
    return len(samples) / float(max(1, sample_rate))


def make_test_queue() -> "queue.Queue[np.ndarray]":
    """小工具：测试和控制器共用的有界音频队列。"""
    return queue.Queue(maxsize=64)
