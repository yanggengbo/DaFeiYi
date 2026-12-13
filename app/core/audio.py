"""Windows MCI 音频播放底层（wav / mp3），常驻工作线程，可随时打断。

朗读控制器把“已经合成好的音频文件”交给 :class:`AudioPlayer` 播放；停止、
完成与失败事件通过 ``on_event(event, seq, message)`` 回调交给 Qt 线程，事件
语义与 :class:`app.core.tts.SapiPlayer` 完全一致：``started`` /
``finished`` / ``stopped`` / ``failed``，``seq`` 用于丢弃快速切换后过期的事件。

MCI（Media Control Interface）是 Windows 自带接口，不需要额外依赖：
用 ``mpegvideo`` 设备播放 mp3，用 ``waveaudio`` 设备播放 wav，两者都支持
异步播放、查询状态与立即停止。
"""
from __future__ import annotations

import ctypes
import logging
import queue
import sys
import threading
from pathlib import Path
from typing import Callable

log = logging.getLogger("dafeiyi.audio")

_IS_WINDOWS = sys.platform == "win32"
_ALIAS = "dafeiyi_voice"
_POLL_SECONDS = 0.05

_winmm = None
if _IS_WINDOWS:  # pragma: no branch - 非 Windows 下保持可导入
    try:
        _winmm = ctypes.WinDLL("winmm")
        _winmm.mciSendStringW.argtypes = [
            ctypes.c_wchar_p,
            ctypes.c_wchar_p,
            ctypes.c_uint,
            ctypes.c_void_p,
        ]
        _winmm.mciSendStringW.restype = ctypes.c_uint
        _winmm.mciGetErrorStringW.argtypes = [
            ctypes.c_uint,
            ctypes.c_wchar_p,
            ctypes.c_uint,
        ]
        _winmm.mciGetErrorStringW.restype = ctypes.c_int
    except OSError:  # pragma: no cover - 极少数系统缺少 winmm
        log.exception("加载 winmm 失败，音频播放不可用")
        _winmm = None


class AudioError(OSError):
    """MCI 命令执行失败。"""


def available() -> bool:
    """当前系统是否可以使用 MCI 播放音频。"""
    return _winmm is not None


def _mci(command: str) -> str:
    """执行一条 MCI 命令，失败时抛出 :class:`AudioError`。"""
    if _winmm is None:
        raise AudioError("当前系统不支持 MCI 音频播放")
    buffer = ctypes.create_unicode_buffer(512)
    code = _winmm.mciSendStringW(command, buffer, 512, None)
    if code:
        message = ctypes.create_unicode_buffer(512)
        _winmm.mciGetErrorStringW(code, message, 512)
        raise AudioError(message.value or f"MCI 错误码 {code}")
    return buffer.value


class AudioPlayer:
    """常驻工作线程中的 MCI 播放器。

    ``on_event(event, seq, message)`` 会在工作线程中调用；Qt 使用方应把它
    接到一个信号（自动排队到 GUI 线程）上，不要在回调里直接改界面。
    """

    def __init__(self, on_event: Callable[[str, int, str], None] | None = None):
        self._on_event = on_event
        self._queue: queue.Queue[tuple] = queue.Queue()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._seq = 0
        self._quitting = False

    # ------------------------------------------------------------------
    # 对外命令
    # ------------------------------------------------------------------
    def play(self, path: str, *, volume: int = 100) -> int | None:
        """播放音频文件；成功返回本次播放序号，失败返回 ``None``。"""
        if _winmm is None:
            return None
        target = Path(path)
        if not target.is_file():
            return None
        with self._lock:
            if self._quitting:
                return None
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(
                    target=self._run, name="DaFeiYiAudio", daemon=True
                )
                self._thread.start()
            self._seq += 1
            seq = self._seq
            self._queue.put(("play", seq, str(target), int(volume)))
            return seq

    def stop(self) -> None:
        """停止当前播放（空闲时无副作用）。"""
        if _winmm is None:
            return
        with self._lock:
            if self._quitting:
                return
            thread = self._thread
            if thread is None or not thread.is_alive():
                return
            self._queue.put(("stop", 0))

    def shutdown(self) -> None:
        """退出前停止播放并结束工作线程。"""
        with self._lock:
            if self._quitting:
                return
            self._quitting = True
            thread = self._thread
            if thread is not None and thread.is_alive():
                self._queue.put(("quit", 0))
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.5)
        if thread is not None and thread.is_alive():
            log.warning("音频播放线程未在超时内退出")

    # ------------------------------------------------------------------
    # 工作线程
    # ------------------------------------------------------------------
    def _emit(self, event: str, seq: int, message: str = "") -> None:
        if self._on_event is None:
            return
        try:
            self._on_event(event, seq, message)
        except Exception:  # noqa: BLE001 - 回调失败不能影响播放线程
            log.exception("音频事件回调异常")

    @staticmethod
    def _device_for(path: str) -> str:
        """按文件内容选择 MCI 设备（比扩展名可靠，兼容服务端格式标错的情况）。"""
        try:
            with open(path, "rb") as handle:
                header = handle.read(12)
        except OSError:
            header = b""
        if header[:4] == b"RIFF" and header[8:12] == b"WAVE":
            return "waveaudio"
        return "mpegvideo"

    def _open(self, path: str, volume: int) -> None:
        self._close()
        device = self._device_for(path)
        # MCI 命令用双引号包裹路径；文件名由本程序生成，不含引号
        escaped = path.replace('"', "'")
        _mci(f'open "{escaped}" type {device} alias {_ALIAS}')
        try:
            level = max(0, min(100, int(volume)))
            _mci(f"setaudio {_ALIAS} volume to {level * 10}")
        except AudioError:
            # 部分设备不支持 MCI 音量控制，忽略即可
            log.debug("MCI 设置音量失败", exc_info=True)

    def _close(self) -> None:
        try:
            _mci(f"close {_ALIAS}")
        except AudioError:
            pass

    def _run(self) -> None:
        playing = False
        current_seq = 0
        try:
            while not self._quitting:
                timeout = _POLL_SECONDS if playing else 0.2
                try:
                    command = self._queue.get(timeout=timeout)
                except queue.Empty:
                    command = None

                if command is not None:
                    kind = command[0]
                    if kind == "quit":
                        break
                    if kind == "stop":
                        if playing:
                            self._close()
                            self._emit("stopped", current_seq)
                            playing = False
                        continue
                    if kind == "play":
                        _, seq, path, volume = command
                        if playing:
                            self._close()
                            playing = False
                        try:
                            self._open(path, volume)
                            _mci(f"play {_ALIAS}")
                        except AudioError as exc:
                            log.warning("音频播放失败：%s", exc)
                            self._emit("failed", seq, f"音频播放失败：{exc}")
                            continue
                        current_seq = seq
                        playing = True
                        self._emit("started", seq)
                        continue

                if playing:
                    try:
                        mode = _mci(f"status {_ALIAS} mode")
                    except AudioError:
                        mode = "stopped"
                    if mode in ("stopped", "not ready", ""):
                        self._close()
                        self._emit("finished", current_seq)
                        playing = False
        except Exception as exc:  # noqa: BLE001 - 工作线程兜底
            log.exception("音频播放线程异常")
            if playing:
                self._emit("failed", current_seq, f"音频播放异常：{exc}")
        finally:
            self._close()
