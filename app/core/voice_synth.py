"""把文本合成为音频文件：微软在线语音、GPT-SoVITS、通用 HTTP / OpenAI 兼容接口。

本模块在**后台线程**里被调用，不依赖 Qt，也不负责播放；播放由
:class:`app.core.audio.AudioPlayer` 完成。所有错误统一抛出
:class:`SynthError`，其消息是可直接展示给用户的中文说明。
"""
from __future__ import annotations

import asyncio
import logging
import re
import sys
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

log = logging.getLogger("dafeiyi.voice_synth")

DEFAULT_GPTSOVITS_ENDPOINT = "http://127.0.0.1:9880"
EDGE_PROVIDER = "edge"


class SynthError(Exception):
    """合成失败；消息面向用户。"""


class SynthCancelled(Exception):
    """调用方主动取消（停止朗读）。"""


# ----------------------------------------------------------------------
# 微软在线音色（Edge 朗读同款，免费，需要联网）
# ----------------------------------------------------------------------
@dataclass(frozen=True)
class EdgeVoice:
    name: str
    label: str
    lang: str


EDGE_VOICES: tuple[EdgeVoice, ...] = (
    EdgeVoice("zh-CN-YunyangNeural", "云扬 · 男 · 新闻播报腔", "zh-CN"),
    EdgeVoice("zh-CN-YunjianNeural", "云健 · 男 · 解说/激情", "zh-CN"),
    EdgeVoice("zh-CN-XiaoxiaoNeural", "晓晓 · 女 · 温暖通用", "zh-CN"),
    EdgeVoice("zh-CN-YunxiNeural", "云希 · 男 · 年轻活泼", "zh-CN"),
    EdgeVoice("zh-CN-XiaoyiNeural", "晓伊 · 女 · 可爱", "zh-CN"),
    EdgeVoice("zh-CN-YunyeNeural", "云野 · 男 · 沉稳", "zh-CN"),
    EdgeVoice("zh-CN-liaoning-XiaobeiNeural", "晓北 · 女 · 东北话", "zh-CN-liaoning"),
    EdgeVoice("zh-CN-shaanxi-XiaoniNeural", "晓妮 · 女 · 陕西话", "zh-CN-shaanxi"),
    EdgeVoice("zh-TW-HsiaoChenNeural", "曉臻 · 女 · 台湾国语", "zh-TW"),
    EdgeVoice("zh-HK-HiuMaanNeural", "曉曼 · 女 · 粤语", "zh-HK"),
    EdgeVoice("en-US-AriaNeural", "Aria · 女 · 英文", "en-US"),
    EdgeVoice("en-US-GuyNeural", "Guy · 男 · 英文", "en-US"),
    EdgeVoice("en-GB-SoniaNeural", "Sonia · 女 · 英式英语", "en-GB"),
    EdgeVoice("ja-JP-NanamiNeural", "七海 · 女 · 日语", "ja-JP"),
    EdgeVoice("ko-KR-SunHiNeural", "SunHi · 女 · 韩语", "ko-KR"),
)

# 各语言“自动”时默认使用的在线音色：简体中文默认新闻播报腔
_AUTO_EDGE = {
    "zh-cn": "zh-CN-YunyangNeural",
    "zh-tw": "zh-TW-HsiaoChenNeural",
    "zh-hk": "zh-HK-HiuMaanNeural",
    "en": "en-US-AriaNeural",
    "ja": "ja-JP-NanamiNeural",
    "ko": "ko-KR-SunHiNeural",
}

_EDGE_MODULE: Any = None
_EDGE_IMPORT_TRIED = False
_EDGE_VOICE_RE = re.compile(r"^([a-zA-Z]{2,3}-[a-zA-Z]{2,})(?:-[A-Za-z0-9]+)*-([A-Za-z0-9]+)Neural$")


def edge_available() -> bool:
    """在线语音组件（edge-tts）是否可用。"""
    global _EDGE_MODULE, _EDGE_IMPORT_TRIED
    if not _EDGE_IMPORT_TRIED:
        _EDGE_IMPORT_TRIED = True
        try:
            import edge_tts  # type: ignore

            _EDGE_MODULE = edge_tts
        except Exception:  # noqa: BLE001 - 缺包时只是不能选在线音色
            log.warning("未安装 edge-tts，微软在线语音不可用", exc_info=True)
            _EDGE_MODULE = None
    return _EDGE_MODULE is not None


def _lang_key(lang: str) -> str:
    return (lang or "").strip().lower().replace("_", "-")


def _primary_lang(lang: str) -> str:
    return _lang_key(lang).split("-")[0]


def edge_voice_locale(name: str) -> str:
    """从音色短名推断语言区域：``zh-CN-YunyangNeural`` → ``zh-CN``。"""
    match = _EDGE_VOICE_RE.match((name or "").strip())
    if not match:
        return ""
    return match.group(1)


def edge_voice_supports(name: str, lang: str) -> bool:
    """音色语言是否与译文语言匹配（按主语言比较；未知音色交给服务端判断）。"""
    locale = edge_voice_locale(name)
    if not locale:
        return True
    return _primary_lang(locale) == _primary_lang(lang)


def auto_edge_voice(lang: str) -> EdgeVoice | None:
    """按译文语言选择默认在线音色；没有匹配语言时返回 ``None``。"""
    key = _lang_key(lang)
    name = _AUTO_EDGE.get(key)
    if name is None:
        name = _AUTO_EDGE.get(_primary_lang(key))
    for voice in EDGE_VOICES:
        if voice.name == name:
            return voice
    return None


def edge_voice_label(name: str) -> str:
    for voice in EDGE_VOICES:
        if voice.name == name:
            return f"{voice.label}（{voice.lang}）"
    return f"{name}（自定义在线音色）"


def _edge_rate(rate: Any) -> str:
    try:
        value = int(rate or 0)
    except (TypeError, ValueError):
        value = 0
    return f"{max(-10, min(10, value)) * 5:+d}%"


def _edge_volume(volume: Any) -> str:
    try:
        value = int(volume if volume is not None else 100)
    except (TypeError, ValueError):
        value = 100
    return f"{max(0, min(100, value)) - 100:+d}%"


def _friendly_network_error(exc: Exception) -> str:
    text = str(exc) or exc.__class__.__name__
    lowered = text.lower()
    if "getaddrinfo" in lowered or "name or service not known" in lowered:
        return "无法解析语音服务域名（检查网络或代理）"
    if "timeout" in lowered or "timed out" in lowered:
        return "连接语音服务超时（检查网络或代理）"
    if "cannot connect" in lowered or "clientconnector" in lowered:
        return "无法连接语音服务（检查网络或代理）"
    if "certificate" in lowered or "ssl" in lowered:
        return "HTTPS 证书校验失败（检查系统时间或代理证书）"
    return text[:160]


# ----------------------------------------------------------------------
# 对外入口
# ----------------------------------------------------------------------
def audio_suffix(spec: dict[str, Any]) -> str:
    """根据声线参数返回合成文件的扩展名（决定播放器使用哪种 MCI 设备）。"""
    if spec.get("type") == "gptsovits":
        return ".wav"
    if spec.get("type") == "edge":
        return ".mp3"
    fmt = str(spec.get("format") or "mp3").lower()
    return ".wav" if fmt == "wav" else ".mp3"


def synthesize(
    spec: dict[str, Any],
    text: str,
    lang: str,
    dest: Path,
    cancel=None,
) -> None:
    """把 ``text`` 合成到 ``dest``；失败抛 :class:`SynthError`，取消抛 :class:`SynthCancelled`。"""
    pack_type = str(spec.get("type") or "").lower()
    if pack_type == "edge":
        _synth_edge(spec, text, lang, dest, cancel)
    elif pack_type == "gptsovits":
        _synth_gptsovits(spec, text, lang, dest, cancel)
    elif pack_type == "openai":
        _synth_openai(spec, text, lang, dest, cancel)
    elif pack_type == "http":
        _synth_http(spec, text, lang, dest, cancel)
    else:
        raise SynthError(f"未知声线类型：{pack_type or '空'}")
    if cancel is not None and cancel.is_set():
        raise SynthCancelled()
    # 声线包的 wav 音频没有系统级音量控制，这里按设置页音量缩放
    _apply_volume(dest, spec)
    try:
        size = dest.stat().st_size
    except OSError:
        size = 0
    if size <= 0:
        raise SynthError("语音服务没有返回音频")


def _apply_volume(path: Path, spec: dict[str, Any]) -> None:
    """对 16-bit PCM WAV 做音量缩放（mp3 由播放器 MCI 控制音量）。"""
    try:
        volume = int(spec.get("volume", 100))
    except (TypeError, ValueError):
        return
    if volume >= 100 or volume < 0:
        return
    if path.suffix.lower() != ".wav":
        return
    try:
        with wave.open(str(path), "rb") as reader:
            params = reader.getparams()
            frames = reader.readframes(reader.getnframes())
    except (OSError, wave.Error):
        return
    if params.sampwidth != 2 or params.nchannels not in (1, 2) or not frames:
        return
    factor = max(0, min(100, volume)) / 100.0
    try:
        import warnings

        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            import audioop  # type: ignore[import-not-found]

        frames = audioop.mul(frames, 2, factor)
    except Exception:  # noqa: BLE001 - Python 3.13 移除了 audioop，退回纯 Python
        import array

        samples = array.array("h")
        samples.frombytes(frames)
        if sys.byteorder == "big":
            samples.byteswap()
        for index, value in enumerate(samples):
            samples[index] = int(value * factor)
        if sys.byteorder == "big":
            samples.byteswap()
        frames = samples.tobytes()
    try:
        with wave.open(str(path), "wb") as writer:
            writer.setnchannels(params.nchannels)
            writer.setsampwidth(params.sampwidth)
            writer.setframerate(params.framerate)
            writer.writeframes(frames)
    except (OSError, wave.Error):
        log.debug("调整合成音频音量失败", exc_info=True)


def _check_cancel(cancel) -> None:
    if cancel is not None and cancel.is_set():
        raise SynthCancelled()


# ----------------------------------------------------------------------
# 微软在线语音
# ----------------------------------------------------------------------
def _synth_edge(spec: dict[str, Any], text: str, lang: str, dest: Path, cancel) -> None:
    if not edge_available():  # pragma: no cover - 打包环境一定带 edge-tts
        raise SynthError("未安装在线语音组件 edge-tts，无法使用微软在线语音")
    voice = str(spec.get("voice") or "").strip()
    if not voice:
        auto = auto_edge_voice(lang)
        if auto is None:
            raise SynthError(f"没有与 {lang} 匹配的在线音色")
        voice = auto.name
    try:
        timeout = int(float(spec.get("timeout") or 30))
    except (TypeError, ValueError):
        timeout = 30
    timeout = max(5, min(120, timeout))
    rate = _edge_rate(spec.get("rate", 0))
    volume = _edge_volume(spec.get("volume", 100))
    edge_tts = _EDGE_MODULE

    async def run() -> None:
        communicate = edge_tts.Communicate(
            text,
            voice,
            rate=rate,
            volume=volume,
            connect_timeout=min(15, timeout),
            receive_timeout=timeout,
        )
        with dest.open("wb") as handle:
            async for chunk in communicate.stream():
                if cancel is not None and cancel.is_set():
                    raise SynthCancelled()
                if chunk.get("type") == "audio":
                    handle.write(chunk.get("data", b""))

    try:
        asyncio.run(run())
    except SynthCancelled:
        raise
    except Exception as exc:  # noqa: BLE001 - edge-tts 的异常类型随版本变化
        log.warning("微软在线语音合成失败：%s", exc)
        if exc.__class__.__name__ == "NoAudioReceived":
            raise SynthError(f"在线音色「{voice}」没有返回音频：音色名可能无效或服务受限") from exc
        raise SynthError(f"微软在线语音失败：{_friendly_network_error(exc)}") from exc


# ----------------------------------------------------------------------
# GPT-SoVITS
# ----------------------------------------------------------------------
_WEIGHTS_CACHE: dict[str, tuple[str, str]] = {}


def gptsovits_text_lang(configured: str, lang: str) -> str:
    """把应用语言码转换成 GPT-SoVITS 的 text_lang。"""
    value = (configured or "auto").strip().lower()
    if value and value != "auto":
        return value
    primary = _primary_lang(lang)
    if primary in ("zh", "en", "ja", "ko", "yue"):
        return primary
    return "auto"


def _apply_gptsovits_weights(endpoint: str, spec: dict[str, Any]) -> None:
    """为声线包切换 GPT / SoVITS 权重（同一引擎同一权重只设置一次）。"""
    gpt = str(spec.get("gpt_weights") or "").strip()
    sovits = str(spec.get("sovits_weights") or "").strip()
    if not gpt and not sovits:
        return
    if _WEIGHTS_CACHE.get(endpoint) == (gpt, sovits):
        return
    for route, path in (("set_gpt_weights", gpt), ("set_sovits_weights", sovits)):
        if not path:
            continue
        try:
            requests.get(
                f"{endpoint}/{route}",
                params={"weights_path": path},
                timeout=30,
            )
        except requests.exceptions.RequestException as exc:
            raise SynthError(f"切换 GPT-SoVITS 权重失败：{_friendly_network_error(exc)}") from exc
    _WEIGHTS_CACHE[endpoint] = (gpt, sovits)


def _synth_gptsovits(spec: dict[str, Any], text: str, lang: str, dest: Path, cancel) -> None:
    endpoint = str(spec.get("endpoint") or DEFAULT_GPTSOVITS_ENDPOINT).rstrip("/")
    ref_audio = str(spec.get("ref_audio") or "").strip()
    if not ref_audio:
        raise SynthError("声线包缺少参考音频（ref_audio）")
    if not Path(ref_audio).is_file():
        raise SynthError(f"参考音频不存在：{ref_audio}")
    _apply_gptsovits_weights(endpoint, spec)
    try:
        timeout = int(float(spec.get("timeout") or 120))
    except (TypeError, ValueError):
        timeout = 120
    timeout = max(10, min(300, timeout))
    params: dict[str, Any] = {
        "text": text,
        "text_lang": gptsovits_text_lang(str(spec.get("text_lang") or "auto"), lang),
        "ref_audio_path": ref_audio,
        "prompt_text": str(spec.get("ref_text") or ""),
        "prompt_lang": str(spec.get("ref_lang") or "zh"),
        "text_split_method": str(spec.get("text_split_method") or "cut5"),
        "batch_size": 1,
        "media_type": "wav",
        "streaming_mode": False,
    }
    if spec.get("speed_factor") not in (None, ""):
        params["speed_factor"] = float(spec["speed_factor"])
    try:
        response = requests.get(f"{endpoint}/tts", params=params, timeout=timeout)
    except requests.exceptions.ConnectionError as exc:
        raise SynthError(
            f"连不上 GPT-SoVITS 引擎（{endpoint}）。"
            "请先运行 api_v2.py，并确认声线包里的引擎地址和端口一致。"
        ) from exc
    except requests.exceptions.Timeout as exc:
        raise SynthError(f"GPT-SoVITS 合成超时（{timeout} 秒），长文本可稍后重试") from exc
    except requests.exceptions.RequestException as exc:
        raise SynthError(f"GPT-SoVITS 请求失败：{_friendly_network_error(exc)}") from exc
    _check_cancel(cancel)
    if response.status_code != 200:
        detail = (response.text or "").strip().replace("\n", " ")[:160]
        raise SynthError(f"GPT-SoVITS 返回 {response.status_code}：{detail or '无详细信息'}")
    if not response.content:
        raise SynthError("GPT-SoVITS 没有返回音频（检查模型与参考音频是否匹配）")
    dest.write_bytes(response.content)


# ----------------------------------------------------------------------
# OpenAI 兼容接口
# ----------------------------------------------------------------------
def _http_error_message(label: str, response: requests.Response) -> str:
    detail = (response.text or "").strip().replace("\n", " ")[:160]
    if response.status_code == 401:
        return f"{label} 鉴权失败（401）：请检查 API Key"
    if response.status_code == 403:
        return f"{label} 拒绝访问（403）：请检查权限或余额"
    if response.status_code == 404:
        return f"{label} 接口不存在（404）：请检查地址与模型名"
    if response.status_code == 429:
        return f"{label} 请求过于频繁或额度不足（429）"
    return f"{label} 返回 {response.status_code}：{detail or '无详细信息'}"


def _synth_openai(spec: dict[str, Any], text: str, lang: str, dest: Path, cancel) -> None:
    base_url = str(spec.get("base_url") or "").rstrip("/")
    if not base_url:
        raise SynthError("声线包缺少接口地址（base_url）")
    url = f"{base_url}/audio/speech"
    body: dict[str, Any] = {
        "model": str(spec.get("model") or "tts-1"),
        "voice": str(spec.get("voice") or "alloy"),
        "input": text,
        "response_format": str(spec.get("format") or "mp3"),
    }
    if spec.get("speed") not in (None, ""):
        body["speed"] = float(spec["speed"])
    extra = spec.get("extra_body")
    if isinstance(extra, dict):
        body.update(extra)
    headers = {"Content-Type": "application/json"}
    api_key = str(spec.get("api_key") or "").strip()
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    try:
        response = requests.post(url, json=body, headers=headers, timeout=_timeout(spec))
    except requests.exceptions.RequestException as exc:
        raise SynthError(f"连接语音服务失败：{_friendly_network_error(exc)}") from exc
    _check_cancel(cancel)
    if response.status_code >= 400:
        raise SynthError(_http_error_message("OpenAI 兼容语音接口", response))
    if not response.content:
        raise SynthError("语音服务没有返回音频")
    dest.write_bytes(response.content)


# ----------------------------------------------------------------------
# 通用 HTTP 接口
# ----------------------------------------------------------------------
def _substitute(value: Any, text: str, lang: str) -> Any:
    if isinstance(value, str):
        return value.replace("{text}", text).replace("{lang}", lang)
    if isinstance(value, dict):
        return {key: _substitute(item, text, lang) for key, item in value.items()}
    if isinstance(value, list):
        return [_substitute(item, text, lang) for item in value]
    return value


def _timeout(spec: dict[str, Any]) -> int:
    try:
        value = int(float(spec.get("timeout") or 60))
    except (TypeError, ValueError):
        value = 60
    return max(5, min(300, value))


def _synth_http(spec: dict[str, Any], text: str, lang: str, dest: Path, cancel) -> None:
    url = str(spec.get("url") or "").strip()
    if not url:
        raise SynthError("声线包缺少接口地址（url）")
    method = str(spec.get("method") or "POST").upper()
    headers = {
        str(key): str(value)
        for key, value in (spec.get("headers") or {}).items()
    }
    body = spec.get("body")
    request_kwargs: dict[str, Any] = {"headers": headers, "timeout": _timeout(spec)}
    if isinstance(body, dict):
        headers.setdefault("Content-Type", "application/json")
        request_kwargs["json"] = _substitute(body, text, lang)
    elif isinstance(body, str) and body.strip():
        headers.setdefault("Content-Type", "text/plain; charset=utf-8")
        request_kwargs["data"] = _substitute(body, text, lang).encode("utf-8")
    else:
        query = spec.get("query")
        query = query if isinstance(query, dict) else {}
        request_kwargs["params"] = _substitute(query, text, lang)
    try:
        response = requests.request(method, url, **request_kwargs)
    except requests.exceptions.RequestException as exc:
        raise SynthError(f"连接声线服务失败：{_friendly_network_error(exc)}") from exc
    _check_cancel(cancel)
    if response.status_code >= 400:
        raise SynthError(_http_error_message("声线服务", response))
    if not response.content:
        raise SynthError("声线服务没有返回音频")
    dest.write_bytes(response.content)
