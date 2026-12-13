"""Windows SAPI 朗读底层：语音枚举、语言匹配、文本整理与单实例播放线程。

本模块只负责“把文字读出来”，不依赖 Qt，也不关心电子宠物或界面。
应用级声线配置与 Qt 信号封装见 ``app/voice.py``。

SAPI 的语音队列属于各自的 ``SpVoice`` 实例，因此不能像旧实现那样在
``stop()`` 里新建一个实例来打断；这里使用一个常驻工作线程持有唯一实例，
所有播放/停止命令都排队到同一线程执行。
"""
from __future__ import annotations

import html
import logging
import queue
import re
import threading
from dataclasses import dataclass
from typing import Callable, Sequence

from .. import langs

try:
    import pythoncom  # type: ignore
    import win32com.client  # type: ignore

    _AVAILABLE = True
except Exception:  # pragma: no cover - 非 Windows 或未安装 pywin32
    _AVAILABLE = False

log = logging.getLogger("dafeiyi.tts")

# SpeechVoiceSpeakFlags
_SVSF_ASYNC = 1
_SVSF_PURGE = 2
# 播放线程从队列取命令的间隔；同时决定“停止”的最长响应时间
_POLL_SECONDS = 0.05


@dataclass(frozen=True)
class VoiceInfo:
    """一个 SAPI 语音的只读描述。"""

    name: str
    languages: tuple[int, ...] = ()
    gender: str = ""


def available() -> bool:
    """当前环境是否可以使用 Windows SAPI。"""
    return _AVAILABLE


def _parse_lcids(raw: str) -> tuple[int, ...]:
    result: list[int] = []
    for part in re.split(r"[;,]", raw or ""):
        part = part.strip()
        if not part:
            continue
        try:
            value = int(part, 16)
        except ValueError:
            continue
        if value > 0:
            result.append(value)
    return tuple(result)


def _voice_infos_from_tokens(tokens) -> list[VoiceInfo]:
    infos: list[VoiceInfo] = []
    for voice in tokens:
        try:
            name = str(voice.GetDescription()).strip()
        except Exception:
            continue
        if not name:
            continue
        try:
            languages = _parse_lcids(str(voice.GetAttribute("Language")))
        except Exception:
            languages = ()
        try:
            gender = str(voice.GetAttribute("Gender") or "").strip()
        except Exception:
            gender = ""
        infos.append(VoiceInfo(name=name, languages=languages, gender=gender))
    return infos


def list_voice_infos() -> list[VoiceInfo]:
    """列出本机安装的 SAPI 语音；失败时返回空列表。"""
    if not _AVAILABLE:
        return []
    speaker = None
    voices = None
    try:
        pythoncom.CoInitialize()
        try:
            speaker = win32com.client.Dispatch("SAPI.SpVoice")
            voices = list(speaker.GetVoices())
            return _voice_infos_from_tokens(voices)
        finally:
            # 先释放 COM 引用，再 CoUninitialize，避免解释器退出时的告警
            voices = None
            speaker = None
            pythoncom.CoUninitialize()
    except Exception:
        log.debug("枚举 SAPI 语音失败", exc_info=True)
        return []


def list_voices() -> list[str]:
    """兼容旧接口：只返回语音描述列表。"""
    return [info.name for info in list_voice_infos()]


def _primary_language_id(lcid_value: int) -> int:
    return lcid_value & 0x3FF


def choose_voice(
    infos: Sequence[VoiceInfo],
    preferred: str = "",
    lang: str = "",
) -> VoiceInfo | None:
    """按“显式指定 → 精确 LCID → 同主语言 → 系统默认”选择语音。

    ``preferred`` 为空或找不到时按 ``lang`` 自动匹配；返回 ``None`` 表示
    使用 SAPI 的当前默认语音。
    """
    needle = (preferred or "").strip().lower()
    if needle:
        for info in infos:
            if info.name.strip().lower() == needle:
                return info
        for info in infos:
            if needle in info.name.lower():
                return info
        # 已保存的语音被卸载：继续走语言自动匹配
    target = langs.lcid(lang) if lang else None
    if not target:
        return None
    for info in infos:
        if target in info.languages:
            return info
    primary = _primary_language_id(target)
    for info in infos:
        if any(_primary_language_id(value) == primary for value in info.languages):
            return info
    return None


def _find_voice_token(speaker, name: str):
    needle = (name or "").strip().lower()
    if not needle:
        return None
    try:
        tokens = list(speaker.GetVoices())
    except Exception:
        return None
    for token in tokens:
        try:
            if str(token.GetDescription()).strip().lower() == needle:
                return token
        except Exception:
            continue
    for token in tokens:
        try:
            if needle in str(token.GetDescription()).lower():
                return token
        except Exception:
            continue
    return None


def _pick_voice_token(speaker, lang: str, preferred: str):
    """在播放线程内按语言选择 token，不返回 ``None`` 时使用系统默认。"""
    try:
        infos = _voice_infos_from_tokens(speaker.GetVoices())
    except Exception:
        infos = []
    chosen = choose_voice(infos, preferred, lang)
    if chosen is None:
        return None
    return _find_voice_token(speaker, chosen.name)


def prepare_text(text: str) -> str:
    """整理待朗读文本：去 HTML/控制字符、统一换行、压缩空格。"""
    payload = str(text or "")
    if not payload:
        return ""
    payload = payload.replace("\r\n", "\n").replace("\r", "\n")
    payload = re.sub(r"<[^>]+>", " ", payload)
    payload = html.unescape(payload)
    payload = re.sub(r"[\u200b-\u200f\u202a-\u202e\ufeff]", "", payload)
    payload = payload.replace("\u00a0", " ")
    payload = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", payload)
    payload = re.sub(r"[ \t\f\v]+", " ", payload)
    payload = re.sub(r"\n{3,}", "\n\n", payload)
    payload = "\n".join(line.strip() for line in payload.split("\n"))
    return payload.strip()


def estimate_seconds(text: str, lang: str = "zh-CN") -> float:
    """粗略估算朗读时长（中文约 5.2 字/秒，其它语言约 12 字符/秒）。"""
    payload = prepare_text(text)
    if not payload:
        return 0.0
    cjk = sum(1 for ch in payload if "\u4e00" <= ch <= "\u9fff")
    other = len(re.sub(r"\s+", "", payload)) - cjk
    seconds = cjk / 5.2 + other / 12.0
    return max(0.8, min(30.0, seconds))


class SapiPlayer:
    """常驻工作线程中的 SAPI 播放器。

    ``on_event(event, seq, message)`` 的 ``event`` 为 ``started`` / ``finished`` /
    ``stopped`` / ``failed``；``seq`` 用于丢弃快速切换后过期的事件。
    """

    def __init__(self, on_event: Callable[[str, int, str], None] | None = None):
        self._on_event = on_event
        self._queue: queue.Queue[tuple] = queue.Queue()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._seq = 0
        self._quitting = False
        self._broken = False

    @property
    def broken(self) -> bool:
        return self._broken

    def speak(
        self,
        text: str,
        *,
        voice: str = "",
        rate: int = 0,
        volume: int = 100,
        lang: str = "zh-CN",
    ) -> int | None:
        if not _AVAILABLE:
            return None
        payload = prepare_text(text)
        if not payload:
            return None
        with self._lock:
            if self._quitting or self._broken:
                return None
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(
                    target=self._run, name="DaFeiYiTTS", daemon=True
                )
                self._thread.start()
            self._seq += 1
            seq = self._seq
            self._queue.put(("speak", seq, payload, voice, rate, volume, lang))
            return seq

    def stop(self) -> None:
        if not _AVAILABLE:
            return
        with self._lock:
            if self._quitting:
                return
            thread = self._thread
            if thread is None or not thread.is_alive():
                return
            self._queue.put(("stop", 0))

    def shutdown(self) -> None:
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
            log.warning("SAPI 播放线程未在超时内退出")

    # ------------------------------------------------------------------
    # 工作线程
    # ------------------------------------------------------------------
    def _emit(self, event: str, seq: int, message: str = "") -> None:
        if self._on_event is None:
            return
        try:
            self._on_event(event, seq, message)
        except Exception:  # noqa: BLE001 - 回调失败不能影响播放线程
            log.exception("SAPI 事件回调异常")

    def _purge(self, speaker) -> None:
        try:
            speaker.Speak("", _SVSF_PURGE)
        except Exception:
            log.debug("停止 SAPI 朗读失败", exc_info=True)

    def _wait_done(self, speaker) -> bool:
        try:
            if hasattr(speaker, "WaitUntilDone"):
                return bool(speaker.WaitUntilDone(30))
            return int(speaker.Status.RunningState) != 2  # SRSEIsSpeaking = 2
        except Exception:
            return True

    def _start_speech(
        self,
        speaker,
        text: str,
        *,
        voice: str,
        rate: int,
        volume: int,
        lang: str,
    ) -> bool:
        try:
            speaker.Rate = max(-10, min(10, int(rate or 0)))
            speaker.Volume = max(0, min(100, int(volume if volume is not None else 100)))
            token = _find_voice_token(speaker, voice) if voice else None
            if token is None:
                token = _pick_voice_token(speaker, lang, voice)
            if token is not None:
                speaker.Voice = token
            speaker.Speak(text, _SVSF_ASYNC | _SVSF_PURGE)
            return True
        except Exception as exc:  # noqa: BLE001 - 播放失败只影响本次朗读
            log.warning("SAPI 朗读失败：%s", exc)
            return False

    def _run(self) -> None:
        speaker = None
        speaking = False
        current_seq = 0
        try:
            try:
                pythoncom.CoInitialize()
                speaker = win32com.client.Dispatch("SAPI.SpVoice")
            except Exception as exc:  # noqa: BLE001
                self._broken = True
                self._emit("failed", 0, f"无法初始化系统语音：{exc}")
                log.exception("初始化 SAPI 失败")
                return

            while not self._quitting:
                timeout = _POLL_SECONDS if speaking else None
                try:
                    command = self._queue.get(timeout=timeout)
                except queue.Empty:
                    command = None

                if command is not None:
                    kind = command[0]
                    if kind == "quit":
                        break
                    if kind == "stop":
                        if speaking:
                            self._purge(speaker)
                            self._emit("stopped", current_seq)
                            speaking = False
                        continue
                    if kind == "speak":
                        _, seq, text, voice, rate, volume, lang = command
                        if speaking:
                            # 新朗读直接打断旧朗读；不发送旧 finished，
                            # 控制器已经切换到新的 seq。
                            self._purge(speaker)
                            speaking = False
                        if self._start_speech(
                            speaker,
                            text,
                            voice=voice,
                            rate=rate,
                            volume=volume,
                            lang=lang,
                        ):
                            current_seq = seq
                            speaking = True
                            self._emit("started", seq)
                        else:
                            self._emit("failed", seq, "系统语音无法开始朗读")
                        continue

                if speaking:
                    if self._wait_done(speaker):
                        self._emit("finished", current_seq)
                        speaking = False
        except Exception as exc:  # noqa: BLE001 - 工作线程兜底
            log.exception("SAPI 播放线程异常")
            if speaking:
                self._emit("failed", current_seq, f"朗读异常：{exc}")
        finally:
            try:
                if speaker is not None:
                    self._purge(speaker)
                    speaker = None
            except Exception:
                pass
            try:
                pythoncom.CoUninitialize()
            except Exception:
                pass
