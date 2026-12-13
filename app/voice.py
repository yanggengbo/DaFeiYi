"""应用级朗读与声线服务（独立于电子宠物）。

电子宠物、结果弹窗、托盘与未来的直播字幕都通过这里的 :class:`TtsController`
朗读；宠物只是订阅朗读状态来做动作/气泡，不拥有朗读逻辑。

声线来源分四类：

``system``
    Windows SAPI 系统语音（本机、离线）。
``edge``
    微软在线语音（Edge 朗读同款，免费、需联网），可选择新闻播报等音色。
``<声线包 id>``
    用户导入的声线包，目前支持本地 GPT-SoVITS（曼波音等）、通用 HTTP 与
    OpenAI 兼容接口，见 :mod:`app.core.voice_packs`。
``自定义 provider``
    代码里通过 :func:`register_provider` 注册的扩展声线（保留给未来的
    声音克隆/直播场景）。

系统语音和已注册的自定义声线由 SAPI 播放器或回调直接处理；在线语音与声线包
则先在后台线程合成音频文件，再交给 :class:`app.core.audio.AudioPlayer` 播放。
"""
from __future__ import annotations

import logging
import os
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from PySide6 import QtCore

from . import langs
from .config import Config
from .core import audio, tts, voice_synth
from .core.voice_packs import VoicePack, VoicePackError, VoicePackStore
from .core.voice_synth import SynthError

log = logging.getLogger("dafeiyi.voice")

SYSTEM_PROVIDER = "system"
EDGE_PROVIDER = voice_synth.EDGE_PROVIDER
AUTO_READ_LIMIT = 600

_TEMP_PREFIX = "dafeiyi-tts-"


@dataclass(frozen=True)
class VoiceProfile:
    """一次朗读使用的声线参数。

    对 ``system`` 来说 ``voice`` 是 SAPI 音色名；对 ``edge`` 来说是微软在线
    音色短名；对声线包来说 ``voice`` 不使用（由声线包自己决定）。
    """

    provider: str = SYSTEM_PROVIDER
    voice: str = ""
    rate: int = 0
    volume: int = 100

    @classmethod
    def from_config(cls, data: Any) -> "VoiceProfile":
        """从 ``tts`` 配置安全解析，非法值自动回退默认。"""
        if not isinstance(data, dict):
            return cls()
        provider = data.get("provider", SYSTEM_PROVIDER)
        if not isinstance(provider, str) or not provider.strip():
            provider = SYSTEM_PROVIDER
        provider = provider.strip()
        # 系统语音与在线音色分开存储，切换来源时不会互相覆盖
        voice_key = "edge_voice" if provider.lower() == EDGE_PROVIDER else "voice"
        voice = data.get(voice_key, "")
        if not isinstance(voice, str):
            voice = ""
        rate = data.get("rate", 0)
        if isinstance(rate, bool) or not isinstance(rate, (int, float)):
            rate = 0
        volume = data.get("volume", 100)
        if isinstance(volume, bool) or not isinstance(volume, (int, float)):
            volume = 100
        return cls(
            provider=provider,
            voice=voice.strip(),
            rate=max(-10, min(10, int(rate))),
            volume=max(0, min(100, int(volume))),
        )

    def label(self) -> str:
        name = self.voice or "自动选择（按译文语言）"
        rate_text = f" · 语速 {self.rate:+d}" if self.rate else ""
        volume_text = f" · 音量 {self.volume}" if self.volume != 100 else ""
        return f"{name}{rate_text}{volume_text}"


@dataclass(frozen=True)
class ResolvedVoice:
    """按译文语言解析后的实际声线选择。"""

    kind: str  # system | edge | pack | custom
    provider: str
    voice: str = ""
    pack: VoicePack | None = None
    fallback: str = ""  # 回退到系统语音的原因（为空表示精确命中）


# provider 名称 -> (text, lang, profile) -> 是否已排队朗读
_PROVIDERS: dict[str, Callable[[str, str, VoiceProfile], bool]] = {}


def register_provider(name: str, handler: Callable[[str, str, VoiceProfile], bool]) -> None:
    """注册自定义声线 provider（供未来的克隆声线等扩展使用）。"""
    key = (name or "").strip().lower()
    if not key or key == SYSTEM_PROVIDER:
        raise ValueError("provider 名称不能为空，也不能是 system")
    if not callable(handler):
        raise TypeError("handler 必须是可调用对象")
    _PROVIDERS[key] = handler


def unregister_provider(name: str) -> None:
    _PROVIDERS.pop((name or "").strip().lower(), None)


def providers() -> dict[str, str]:
    """可用的基础 provider：system + 已注册的自定义声线（兼容旧接口）。"""
    result = {SYSTEM_PROVIDER: "系统语音（SAPI）"}
    for name in sorted(_PROVIDERS):
        result[name] = f"自定义声线（{name}）"
    return result


def provider_entries(
    store: VoicePackStore | None = None,
) -> list[tuple[str, str, str]]:
    """设置页「声线来源」条目：``(id, 显示名, 类型)``。"""
    entries: list[tuple[str, str, str]] = [
        (SYSTEM_PROVIDER, "系统语音（Windows 本机 · 离线）", "system")
    ]
    if voice_synth.edge_available():
        entries.append((EDGE_PROVIDER, "微软在线语音（免费 · 需联网）", "edge"))
    if store is not None:
        for pack in store.packs:
            entries.append((pack.id, f"{pack.name} · {pack.type_label}", "pack"))
    for name in sorted(_PROVIDERS):
        entries.append((name, f"自定义声线（{name}）", "custom"))
    return entries


def prepare_text(text: str) -> str:
    """整理待朗读文本（与底层 SAPI 引擎保持一致）。"""
    return tts.prepare_text(text)


def should_auto_read(config: Config, text: str) -> bool:
    """是否应自动朗读：开关打开且整理后的文本不超过限制。"""
    try:
        enabled = bool(config.get("tts.auto_read", False))
    except Exception:  # noqa: BLE001 - 配置异常时按关闭处理
        enabled = False
    if not enabled:
        return False
    payload = tts.prepare_text(text)
    return bool(payload) and len(payload) <= AUTO_READ_LIMIT


class TtsController(QtCore.QObject):
    """朗读控制器：队列、状态、Qt 信号与声线配置。"""

    started = QtCore.Signal(str, str, float, str)  # 文本, 语言, 估算秒数, kind
    finished = QtCore.Signal()
    failed = QtCore.Signal(str)
    _player_event = QtCore.Signal(str, int, str)  # SAPI 工作线程 -> GUI 线程
    _audio_event = QtCore.Signal(str, int, str)  # MCI 播放线程 -> GUI 线程
    _synth_event = QtCore.Signal(int, str, str)  # 合成线程 -> GUI 线程

    def __init__(
        self,
        config: Config,
        parent: QtCore.QObject | None = None,
        pack_store: VoicePackStore | None = None,
    ):
        super().__init__(parent)
        self.config = config
        self._voices: list[tts.VoiceInfo] = []
        self._packs = pack_store if pack_store is not None else VoicePackStore()
        self._speaking = False
        self._player_seq = 0
        self._audio_seq = 0
        self._job_seq = 0
        self._synth_cancel: threading.Event | None = None
        self._synth_dest: Path | None = None
        self._audio_file: Path | None = None
        self._play_volume = 100
        self._stale_files: list[Path] = []
        self._player = tts.SapiPlayer(self._player_event.emit)
        self._player_event.connect(
            self._handle_player_event,
            QtCore.Qt.ConnectionType.QueuedConnection,
        )
        self._audio = audio.AudioPlayer(self._audio_event.emit)
        self._audio_event.connect(
            self._handle_audio_event,
            QtCore.Qt.ConnectionType.QueuedConnection,
        )
        self._synth_event.connect(
            self._handle_synth_event,
            QtCore.Qt.ConnectionType.QueuedConnection,
        )
        self._custom_timer = QtCore.QTimer(self)
        self._custom_timer.setSingleShot(True)
        self._custom_timer.timeout.connect(self._on_custom_done)
        self._purge_temp_files()
        self.refresh_voices()

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    @property
    def available(self) -> bool:
        """有系统语音、在线语音、声线包或已注册自定义声线时可用。"""
        return bool(
            self._voices
            or voice_synth.edge_available()
            or self._packs.packs
            or _PROVIDERS
        )

    @property
    def speaking(self) -> bool:
        return self._speaking

    @property
    def packs(self) -> VoicePackStore:
        """用户声线包仓库（设置页管理界面共用同一个实例）。"""
        return self._packs

    def refresh_voices(self) -> None:
        """重新读取系统语音与声线包（安装/移除语音或打开设置页时调用）。"""
        self._voices = tts.list_voice_infos() if tts.available() else []
        self._packs.reload()

    def voice_choices(self) -> list[tts.VoiceInfo]:
        return list(self._voices)

    def provider_entries(self) -> list[tuple[str, str, str]]:
        return provider_entries(self._packs)

    def edge_choices(self) -> tuple[voice_synth.EdgeVoice, ...]:
        return voice_synth.EDGE_VOICES

    def pack(self, provider_id: str) -> VoicePack | None:
        return self._packs.get(provider_id)

    def profile(self) -> VoiceProfile:
        return VoiceProfile.from_config(self.config.get("tts", {}))

    # ------------------------------------------------------------------
    # 声线解析
    # ------------------------------------------------------------------
    def resolve_for_lang(
        self, lang: str, profile: VoiceProfile | None = None
    ) -> ResolvedVoice:
        """按译文语言解析实际声线；声线包/在线音色不支持该语言时回退系统语音。"""
        profile = profile or self.profile()
        provider = (profile.provider or SYSTEM_PROVIDER).strip()
        low = provider.lower()
        if low == SYSTEM_PROVIDER:
            return ResolvedVoice("system", SYSTEM_PROVIDER, profile.voice)

        if low == EDGE_PROVIDER:
            if not voice_synth.edge_available():
                return ResolvedVoice(
                    "system", SYSTEM_PROVIDER, "", fallback="在线语音组件不可用"
                )
            voice = profile.voice.strip()
            if voice:
                if not voice_synth.edge_voice_supports(voice, lang):
                    return ResolvedVoice(
                        "system",
                        SYSTEM_PROVIDER,
                        "",
                        fallback=f"在线音色 {voice} 不支持 {lang}",
                    )
                return ResolvedVoice("edge", EDGE_PROVIDER, voice)
            auto = voice_synth.auto_edge_voice(lang)
            if auto is None:
                return ResolvedVoice(
                    "system", SYSTEM_PROVIDER, "", fallback=f"没有匹配 {lang} 的在线音色"
                )
            return ResolvedVoice("edge", EDGE_PROVIDER, auto.name)

        pack = self._packs.get(low)
        if pack is not None:
            if not pack.supports(lang):
                langs_text = "/".join(pack.langs) or "该语言"
                return ResolvedVoice(
                    "system",
                    SYSTEM_PROVIDER,
                    "",
                    fallback=f"{pack.name} 仅适用于 {langs_text}",
                )
            return ResolvedVoice("pack", pack.id, "", pack=pack)

        if low in _PROVIDERS:
            return ResolvedVoice("custom", low, profile.voice)

        return ResolvedVoice(
            "system",
            SYSTEM_PROVIDER,
            profile.voice,
            fallback=f"未知声线来源 {provider}",
        )

    def resolved_voice(self, lang: str) -> str:
        """返回本次朗读实际会使用的声线描述；空串表示 SAPI 系统默认。"""
        resolved = self.resolve_for_lang(lang)
        if resolved.kind == "edge":
            return voice_synth.edge_voice_label(resolved.voice)
        if resolved.kind == "pack" and resolved.pack is not None:
            return resolved.pack.name
        if resolved.kind == "custom":
            return resolved.voice or resolved.provider
        chosen = tts.choose_voice(self._voices, resolved.voice, lang)
        return chosen.name if chosen is not None else ""

    def default_summary(self, lang: str) -> str:
        """设置页/日志展示的默认声线说明。"""
        return self.summary_for(self.profile(), lang)

    def summary_for(self, profile: VoiceProfile, lang: str) -> str:
        """按指定声线配置生成说明（设置页试听前也能预览）。"""
        resolved = self.resolve_for_lang(lang, profile)
        lang_name = langs.language_name(lang)
        if resolved.kind == "edge":
            text = f"{lang_name} → 在线音色：{voice_synth.edge_voice_label(resolved.voice)}"
        elif resolved.kind == "pack" and resolved.pack is not None:
            text = f"{lang_name} → {resolved.pack.name}（{resolved.pack.type_label}）"
        elif resolved.kind == "custom":
            text = f"{lang_name} → 自定义声线（{resolved.provider}）"
        else:
            chosen = tts.choose_voice(self._voices, resolved.voice, lang)
            name = chosen.name if chosen is not None else "系统默认语音"
            text = f"{lang_name} → {name}"
        if resolved.fallback:
            text += f"；已回退系统语音（{resolved.fallback}）"
        return text

    # ------------------------------------------------------------------
    # 朗读
    # ------------------------------------------------------------------
    def speak(
        self,
        text: str,
        lang: str = "zh-CN",
        *,
        interrupt: bool = True,
        kind: str = "manual",
    ) -> bool:
        """朗读文本；``interrupt=False`` 时若正在朗读则跳过。"""
        payload = tts.prepare_text(text)
        if not payload or not self.available:
            return False
        if self._speaking and not interrupt:
            return False
        return self._speak_with_profile(payload, lang, self.profile(), kind)

    def preview(
        self,
        text: str | None = None,
        lang: str | None = None,
        profile: VoiceProfile | None = None,
    ) -> bool:
        """设置页试听：可使用未保存的声线配置。"""
        target_lang = lang or self.config.dst_lang
        if text is None:
            text = (
                "你好，我是大肥译的朗读助手。"
                if target_lang.startswith("zh")
                else "Hello, this is the DaFeiYi speech test."
            )
        payload = tts.prepare_text(text)
        if not payload:
            return False
        return self._speak_with_profile(
            payload,
            target_lang,
            profile or self.profile(),
            "preview",
        )

    def _prepare_new_request(self) -> bool:
        """打断上一段朗读，返回之前是否正在朗读。"""
        was_speaking = self._speaking
        if self._speaking:
            self._clear_current()
        self._cancel_synth()
        self._player.stop()
        self._audio.stop()
        self._retry_stale()
        return was_speaking

    def _speak_with_profile(
        self,
        payload: str,
        lang: str,
        profile: VoiceProfile,
        kind: str,
    ) -> bool:
        resolved = self.resolve_for_lang(lang, profile)
        if resolved.kind == "custom":
            return self._speak_custom(payload, lang, profile, kind)
        was_speaking = self._prepare_new_request()

        if resolved.kind == "system":
            seq = self._player.speak(
                payload,
                voice=resolved.voice,
                rate=profile.rate,
                volume=profile.volume,
                lang=lang,
            )
            if seq is None:
                self._speaking = False
                self.failed.emit("无法启动系统语音（未安装语音或 COM 不可用）")
                if was_speaking:
                    self.finished.emit()
                return False
            self._player_seq = seq
            self._begin(payload, lang, tts.estimate_seconds(payload, lang), kind)
            return True

        if resolved.kind == "edge":
            spec: dict[str, Any] = {
                "type": EDGE_PROVIDER,
                "voice": resolved.voice,
                "rate": profile.rate,
                "volume": profile.volume,
                "timeout": 30,
            }
            # 在线语音的音量已在合成参数里应用，播放时保持 100% 避免二次衰减
            return self._speak_async(
                spec, payload, lang, kind, "微软在线语音", play_volume=100
            )

        pack = resolved.pack
        assert pack is not None  # resolve_for_lang 保证
        try:
            spec = pack.spec()
        except VoicePackError as exc:
            self.failed.emit(str(exc))
            if was_speaking:
                self.finished.emit()
            return False
        if (
            profile.rate
            and spec.get("type") == "gptsovits"
            and spec.get("speed_factor") is None
        ):
            spec["speed_factor"] = round(1.0 + profile.rate * 0.05, 2)
        suffix = voice_synth.audio_suffix(spec)
        spec["volume"] = profile.volume
        # wav 在合成后用音量缩放；mp3 交给 MCI 播放端调音量，避免二次衰减
        return self._speak_async(
            spec,
            payload,
            lang,
            kind,
            pack.name,
            play_volume=100 if suffix == ".wav" else profile.volume,
        )

    def _speak_custom(
        self,
        payload: str,
        lang: str,
        profile: VoiceProfile,
        kind: str,
    ) -> bool:
        """兼容旧扩展点：注册的 provider 自行朗读，用估算时长复位状态。"""
        was_speaking = self._prepare_new_request()
        provider = profile.provider.lower()
        handler = _PROVIDERS.get(provider)
        if handler is None:
            self.failed.emit(f"未知声线来源：{profile.provider}")
            if was_speaking:
                self.finished.emit()
            return False
        try:
            ok = bool(handler(payload, lang, profile))
        except Exception as exc:  # noqa: BLE001 - 外部声线失败不能影响翻译
            log.exception("自定义声线朗读失败")
            self._speaking = False
            self.failed.emit(f"自定义声线朗读失败：{exc}")
            if was_speaking:
                self.finished.emit()
            return False
        if not ok:
            self._speaking = False
            self.failed.emit("自定义声线未能开始朗读")
            if was_speaking:
                self.finished.emit()
            return False
        seconds = tts.estimate_seconds(payload, lang)
        self._begin(payload, lang, seconds, kind)
        self._custom_timer.start(max(800, int(seconds * 1000)))
        return True

    def _speak_async(
        self,
        spec: dict[str, Any],
        payload: str,
        lang: str,
        kind: str,
        label: str,
        *,
        play_volume: int = 100,
    ) -> bool:
        """后台合成音频，完成后交给 MCI 播放。"""
        self._job_seq += 1
        seq = self._job_seq
        suffix = voice_synth.audio_suffix(spec)
        dest = Path(tempfile.gettempdir()) / f"{_TEMP_PREFIX}{os.getpid()}-{seq}{suffix}"
        cancel = threading.Event()
        self._synth_cancel = cancel
        self._synth_dest = dest
        self._play_volume = max(0, min(100, int(play_volume)))
        self._begin(payload, lang, tts.estimate_seconds(payload, lang), kind)

        def work() -> None:
            try:
                voice_synth.synthesize(spec, payload, lang, dest, cancel)
            except voice_synth.SynthCancelled:
                self._synth_event.emit(seq, "cancelled", str(dest))
            except SynthError as exc:
                self._synth_event.emit(seq, "failed", str(exc))
            except Exception as exc:  # noqa: BLE001 - 非预期错误也要反馈到界面
                log.exception("声线合成异常")
                self._synth_event.emit(seq, "failed", f"{label}合成失败：{exc}")
            else:
                self._synth_event.emit(seq, "ready", str(dest))

        threading.Thread(target=work, name="DaFeiYiSynth", daemon=True).start()
        return True

    def _begin(self, text: str, lang: str, seconds: float, kind: str) -> None:
        self._speaking = True
        self.started.emit(text, lang, seconds, kind)

    # ------------------------------------------------------------------
    # 状态与清理
    # ------------------------------------------------------------------
    def _clear_current(self) -> None:
        self._custom_timer.stop()
        self._speaking = False
        self._player_seq = 0
        self._audio_seq = 0
        self._job_seq += 1  # 让在途的合成/播放事件过期
        self._cleanup_files()

    def _cancel_synth(self) -> None:
        cancel = self._synth_cancel
        self._synth_cancel = None
        if cancel is not None:
            cancel.set()

    def _remove_path(self, path: Path | str | None) -> None:
        if not path:
            return
        target = Path(path)
        try:
            target.unlink(missing_ok=True)
        except OSError:
            self._stale_files.append(target)

    def _retry_stale(self) -> None:
        """MCI 关闭文件有延迟，删除失败的临时文件在之后的事件里重试。"""
        if not self._stale_files:
            return
        remain: list[Path] = []
        for path in self._stale_files:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                remain.append(path)
        self._stale_files = remain

    def _cleanup_files(self) -> None:
        self._remove_path(self._synth_dest)
        self._remove_path(self._audio_file)
        self._synth_dest = None
        self._audio_file = None

    def _purge_temp_files(self) -> None:
        """清理上次运行残留的合成临时文件。"""
        try:
            cutoff = time.time() - 24 * 3600
            for path in Path(tempfile.gettempdir()).glob(f"{_TEMP_PREFIX}*"):
                try:
                    if path.stat().st_mtime < cutoff:
                        path.unlink(missing_ok=True)
                except OSError:
                    continue
        except OSError:
            pass

    def stop(self) -> None:
        """打断当前朗读。"""
        if not self._speaking:
            return
        self._cancel_synth()
        self._clear_current()
        self._player.stop()
        self._audio.stop()
        self._retry_stale()
        self.finished.emit()

    def _on_custom_done(self) -> None:
        if not self._speaking:
            return
        self._speaking = False
        self.finished.emit()

    # ------------------------------------------------------------------
    # 线程事件
    # ------------------------------------------------------------------
    def _handle_player_event(self, event: str, seq: int, message: str) -> None:
        if seq and seq != self._player_seq:
            return
        if event in ("finished", "stopped"):
            if not self._speaking:
                return
            self._clear_current()
            self.finished.emit()
            return
        if event == "failed":
            was_speaking = self._speaking
            self._clear_current()
            self.failed.emit(message or "朗读失败")
            if was_speaking:
                self.finished.emit()

    def _handle_audio_event(self, event: str, seq: int, message: str) -> None:
        self._retry_stale()
        if seq and seq != self._audio_seq:
            return
        if event in ("finished", "stopped"):
            if not self._speaking:
                return
            self._clear_current()
            self.finished.emit()
            return
        if event == "failed":
            if not self._speaking:
                return
            self._fail(message or "音频播放失败")

    def _handle_synth_event(self, seq: int, event: str, payload: str) -> None:
        if seq != self._job_seq:
            if event == "ready":
                self._remove_path(payload)
            return
        if event == "failed":
            self._synth_cancel = None
            self._synth_dest = None
            self._remove_path(payload)
            self._fail(payload or "声线合成失败")
            return
        if event == "cancelled":
            self._synth_cancel = None
            self._synth_dest = None
            self._remove_path(payload)
            return
        # ready：合成完成，开始播放
        self._synth_cancel = None
        if not self._speaking:
            self._remove_path(payload)
            self._synth_dest = None
            return
        audio_seq = self._audio.play(payload, volume=self._play_volume)
        if audio_seq is None:
            self._synth_dest = None
            self._remove_path(payload)
            self._fail("无法播放合成的语音（音频文件损坏或播放组件不可用）")
            return
        self._audio_file = Path(payload)
        self._audio_seq = audio_seq
        self._synth_dest = None

    def _fail(self, message: str) -> None:
        was_speaking = self._speaking
        self._clear_current()
        self._player.stop()
        self._audio.stop()
        self._retry_stale()
        self.failed.emit(message)
        if was_speaking:
            self.finished.emit()

    def shutdown(self) -> None:
        """退出前停止朗读并关闭播放线程。"""
        self._cancel_synth()
        self._clear_current()
        self._retry_stale()
        self._player.shutdown()
        self._audio.shutdown()
