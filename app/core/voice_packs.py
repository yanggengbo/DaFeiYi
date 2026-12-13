"""声线包：把任意 TTS 服务描述成可导入、可分享的 JSON。

声线包只保存“怎么合成语音”的参数，不保存模型本体；GPT-SoVITS 的权重和
参考音频仍放在引擎自己的目录里，包里的路径既可以是绝对路径，也可以是相对
``voice.json`` 所在目录的相对路径。

存放位置：``%APPDATA%\\DaFeiYi\\voices\\<id>\\voice.json``。朗读控制器在启动
和打开设置页时扫描该目录，设置页的「声线来源」会直接列出所有声线包。

目前支持三种类型：

``gptsovits``
    本地 GPT-SoVITS ``api_v2.py``（曼波音等社区音色的主流载体）。
``http``
    任意 HTTP TTS 服务：JSON 或纯文本请求体，返回 mp3/wav 音频。
``openai``
    OpenAI 兼容的 ``/v1/audio/speech`` 接口（OpenAI、硅基流动、自建网关等）。
"""
from __future__ import annotations

import json
import logging
import re
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..respath import voices_dir

log = logging.getLogger("dafeiyi.voicepack")

FORMAT_VERSION = 1
PACK_FILE = "voice.json"
DEFAULT_GPTSOVITS_ENDPOINT = "http://127.0.0.1:9880"
SUPPORTED_TYPES: dict[str, str] = {
    "gptsovits": "GPT-SoVITS（本地引擎）",
    "http": "通用 HTTP 接口",
    "openai": "OpenAI 兼容接口",
}
_LANG_VALUES = ("auto", "zh", "en", "ja", "ko", "yue")
_PATH_FIELDS = ("ref_audio", "gpt_weights", "sovits_weights")
_PACK_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")


class VoicePackError(ValueError):
    """声线包不可用（字段缺失、格式错误、文件不存在等）。"""


# ----------------------------------------------------------------------
# 工具函数
# ----------------------------------------------------------------------
def _text(data: dict, key: str) -> str:
    value = data.get(key, "")
    return value.strip() if isinstance(value, str) else ""


def _require(data: dict, key: str, label: str) -> str:
    value = _text(data, key)
    if not value:
        raise VoicePackError(f"声线包缺少「{label}」（{key}）")
    return value


def _check_url(value: str, label: str) -> str:
    if not value.lower().startswith(("http://", "https://")):
        raise VoicePackError(f"「{label}」必须以 http:// 或 https:// 开头：{value}")
    return value


def _number(value: Any, *, low: float, high: float, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def _normalize_langs(value: Any) -> list[str]:
    """适用语言：支持 ``["zh", "en"]`` 或 ``"zh, en"``；空表示全部语言。"""
    if isinstance(value, str):
        items = re.split(r"[,，;；\s]+", value)
    elif isinstance(value, (list, tuple)):
        items = [str(item) for item in value]
    else:
        items = []
    result: list[str] = []
    for item in items:
        lang = item.strip().lower()
        if lang and lang not in result:
            result.append(lang)
    return result


def _normalize_headers(value: Any) -> dict[str, str]:
    if not isinstance(value, dict):
        return {}
    return {str(key): str(item) for key, item in value.items()}


def normalize_id(value: str) -> str:
    """把任意字符串转换成可以安全用作目录名的 id。"""
    slug = re.sub(r"[^a-z0-9_-]+", "-", (value or "").strip().lower())
    slug = slug.strip("-_")
    slug = re.sub(r"-{2,}", "-", slug)[:48]
    return slug if slug and _PACK_ID_RE.match(slug) else ""


def pack_id_from_name(name: str, existing: list[str] | None = None) -> str:
    """由显示名生成唯一 id；中文名无法转写时使用随机短 id。"""
    taken = set(existing or [])
    base = normalize_id(name) or f"voice-{uuid.uuid4().hex[:8]}"
    if base not in taken:
        return base
    for index in range(2, 100):
        candidate = f"{base}-{index}"
        if candidate not in taken:
            return candidate
    return f"voice-{uuid.uuid4().hex[:8]}"


def _absolutize(data: dict, base_dir: Path) -> None:
    """把相对路径字段按声线包所在目录补全为绝对路径。"""
    for key in _PATH_FIELDS:
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            path = Path(value.strip()).expanduser()
            data[key] = str(path if path.is_absolute() else (base_dir / path))


# ----------------------------------------------------------------------
# 校验
# ----------------------------------------------------------------------
def normalize_pack(data: Any) -> dict[str, Any]:
    """校验并规范化声线包 JSON；非法时抛出 :class:`VoicePackError`。"""
    if not isinstance(data, dict):
        raise VoicePackError("声线包必须是 JSON 对象（{ ... }）")
    result: dict[str, Any] = dict(data)
    name = _text(data, "name")
    if not name:
        raise VoicePackError("声线包缺少名称（name）")
    result["name"] = name

    pack_type = _text(data, "type").lower()
    if pack_type not in SUPPORTED_TYPES:
        supported = "、".join(SUPPORTED_TYPES)
        raise VoicePackError(f"不支持的声线类型「{pack_type or '空'}」，可选：{supported}")
    result["type"] = pack_type

    result["format_version"] = FORMAT_VERSION
    result["langs"] = _normalize_langs(data.get("langs"))
    result["timeout"] = _number(data.get("timeout"), low=5, high=600, default=60)

    if pack_type == "gptsovits":
        endpoint = _text(data, "gptsovits_endpoint") or _text(data, "endpoint")
        result["endpoint"] = _check_url(
            endpoint or DEFAULT_GPTSOVITS_ENDPOINT, "引擎地址"
        ).rstrip("/")
        ref_audio = _require(data, "ref_audio", "参考音频路径")
        result["ref_audio"] = ref_audio
        result["ref_text"] = _text(data, "ref_text")
        ref_lang = _text(data, "ref_lang").lower() or "zh"
        if ref_lang not in _LANG_VALUES:
            raise VoicePackError(f"参考语言（ref_lang）无效：{ref_lang}")
        result["ref_lang"] = ref_lang
        text_lang = _text(data, "text_lang").lower() or "auto"
        if text_lang not in _LANG_VALUES:
            raise VoicePackError(f"文本语言（text_lang）无效：{text_lang}")
        result["text_lang"] = text_lang
        result["text_split_method"] = _text(data, "text_split_method") or "cut5"
        result["gpt_weights"] = _text(data, "gpt_weights")
        result["sovits_weights"] = _text(data, "sovits_weights")
        if data.get("speed_factor") not in (None, ""):
            result["speed_factor"] = _number(
                data.get("speed_factor"), low=0.5, high=2.0, default=1.0
            )
        else:
            result.pop("speed_factor", None)

    elif pack_type == "http":
        result["url"] = _check_url(_require(data, "url", "接口地址"), "接口地址")
        method = _text(data, "method").upper() or "POST"
        if method not in ("GET", "POST"):
            raise VoicePackError(f"请求方法（method）只能是 GET 或 POST：{method}")
        result["method"] = method
        result["headers"] = _normalize_headers(data.get("headers"))
        body = data.get("body")
        if body is not None and not isinstance(body, (dict, str)):
            raise VoicePackError("请求体（body）必须是 JSON 对象或字符串")
        result["body"] = body
        query = data.get("query")
        result["query"] = query if isinstance(query, dict) else {}
        fmt = _text(data, "format").lower() or "mp3"
        if fmt not in ("mp3", "wav"):
            raise VoicePackError(f"音频格式（format）只能是 mp3 或 wav：{fmt}")
        result["format"] = fmt

    else:  # openai
        result["base_url"] = _check_url(
            _require(data, "base_url", "接口地址"), "接口地址"
        ).rstrip("/")
        result["api_key"] = _text(data, "api_key")
        result["model"] = _text(data, "model") or "tts-1"
        result["voice"] = _text(data, "voice") or "alloy"
        fmt = _text(data, "format").lower() or "mp3"
        if fmt not in ("mp3", "wav"):
            raise VoicePackError(f"音频格式（format）只能是 mp3 或 wav：{fmt}")
        result["format"] = fmt
        if data.get("speed") not in (None, ""):
            result["speed"] = _number(data.get("speed"), low=0.25, high=4.0, default=1.0)
        else:
            result.pop("speed", None)
        extra = data.get("extra_body")
        result["extra_body"] = extra if isinstance(extra, dict) else {}

    return result


# ----------------------------------------------------------------------
# 声线包对象
# ----------------------------------------------------------------------
@dataclass(frozen=True)
class VoicePack:
    """一个已加载的声线包。"""

    id: str
    name: str
    type: str
    data: dict[str, Any]
    root: Path

    @property
    def voice_json(self) -> Path:
        return self.root / PACK_FILE

    @property
    def type_label(self) -> str:
        return SUPPORTED_TYPES.get(self.type, self.type)

    @property
    def langs(self) -> tuple[str, ...]:
        value = self.data.get("langs", [])
        return tuple(str(item) for item in value) if isinstance(value, list) else ()

    def supports(self, lang: str) -> bool:
        """``langs`` 为空表示全部语言；否则按主语言（zh / en …）匹配。"""
        if not self.langs:
            return True
        target = (lang or "").strip().lower()
        primary = re.split(r"[-_]", target)[0]
        for item in self.langs:
            item = item.lower()
            if item == target or item == primary:
                return True
            if re.split(r"[-_]", item)[0] == primary:
                return True
        return False

    def summary(self) -> str:
        if self.type == "gptsovits":
            endpoint = str(self.data.get("endpoint") or DEFAULT_GPTSOVITS_ENDPOINT)
            return f"GPT-SoVITS · {endpoint}"
        if self.type == "openai":
            return f"OpenAI 兼容 · {self.data.get('model', '')}"
        return f"HTTP · {self.data.get('url', '')}"

    def spec(self) -> dict[str, Any]:
        """返回给合成模块的完整参数（路径已解析为绝对路径）。"""
        data = dict(self.data)
        data["type"] = self.type
        data["id"] = self.id
        data["name"] = self.name
        for key in _PATH_FIELDS:
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                path = Path(value.strip()).expanduser()
                data[key] = str(path if path.is_absolute() else (self.root / path))
        if self.type == "gptsovits":
            ref_audio = str(data.get("ref_audio") or "")
            if not ref_audio:
                raise VoicePackError("声线包缺少参考音频（ref_audio）")
            if not Path(ref_audio).is_file():
                raise VoicePackError(f"参考音频不存在：{ref_audio}")
        return data


# ----------------------------------------------------------------------
# 声线包仓库
# ----------------------------------------------------------------------
class VoicePackStore:
    """扫描并维护 ``voices`` 目录下的声线包。"""

    def __init__(self, root: Path | str | None = None):
        self._root = Path(root) if root is not None else voices_dir()
        self._packs: list[VoicePack] = []
        self._errors: list[str] = []
        self.reload()

    @property
    def root(self) -> Path:
        return self._root

    @property
    def packs(self) -> list[VoicePack]:
        return list(self._packs)

    @property
    def errors(self) -> list[str]:
        return list(self._errors)

    def reload(self) -> None:
        """重新扫描目录；损坏的声线包记录到 :attr:`errors`，不影响其它包。"""
        packs: list[VoicePack] = []
        errors: list[str] = []
        try:
            self._root.mkdir(parents=True, exist_ok=True)
            entries = sorted(
                (entry for entry in self._root.iterdir() if entry.is_dir()),
                key=lambda path: path.name.lower(),
            )
        except OSError as exc:
            self._packs = []
            self._errors = [f"无法读取声线目录：{exc}"]
            return

        for entry in entries:
            voice_json = entry / PACK_FILE
            if not voice_json.is_file():
                continue
            try:
                raw = json.loads(voice_json.read_text(encoding="utf-8"))
                data = normalize_pack(raw)
                pack_id = normalize_id(str(raw.get("id") or entry.name)) or entry.name
                packs.append(
                    VoicePack(
                        id=pack_id,
                        name=str(data["name"]),
                        type=str(data["type"]),
                        data=data,
                        root=entry,
                    )
                )
            except (OSError, ValueError, VoicePackError) as exc:
                errors.append(f"{entry.name}：{exc}")
                log.warning("声线包不可用 %s：%s", entry.name, exc)
        self._packs = packs
        self._errors = errors

    def get(self, pack_id: str) -> VoicePack | None:
        needle = (pack_id or "").strip().lower()
        if not needle:
            return None
        for pack in self._packs:
            if pack.id == needle:
                return pack
        return None

    def install(self, data: Any, *, source_dir: Path | str | None = None) -> VoicePack:
        """校验并写入一个新的声线包，返回安装好的对象。"""
        normalized = normalize_pack(data)
        if source_dir is not None:
            _absolutize(normalized, Path(source_dir))
        existing = [pack.id for pack in self._packs]
        requested = normalize_id(str(normalized.get("id") or ""))
        pack_id = requested if requested and requested not in existing else ""
        if not pack_id:
            requested = requested or str(normalized.get("name") or "")
            pack_id = pack_id_from_name(requested, existing)
        normalized["id"] = pack_id

        target = self._root / pack_id
        try:
            target.mkdir(parents=True, exist_ok=False)
        except FileExistsError as exc:
            raise VoicePackError(f"声线包目录已存在：{target}") from exc
        except OSError as exc:
            raise VoicePackError(f"无法创建声线包目录：{exc}") from exc

        try:
            (target / PACK_FILE).write_text(
                json.dumps(normalized, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError as exc:
            shutil.rmtree(target, ignore_errors=True)
            raise VoicePackError(f"无法写入声线包：{exc}") from exc
        self.reload()
        pack = self.get(pack_id)
        if pack is None:  # pragma: no cover - 刚刚写入却读不到，属于磁盘异常
            raise VoicePackError("声线包写入后无法读取，请检查磁盘权限")
        return pack

    def import_file(self, path: Path | str) -> VoicePack:
        """从外部 ``voice.json`` 导入声线包（相对路径按原文件目录解析）。"""
        source = Path(path)
        try:
            raw = json.loads(source.read_text(encoding="utf-8"))
        except OSError as exc:
            raise VoicePackError(f"无法读取文件：{exc}") from exc
        except ValueError as exc:
            raise VoicePackError(f"不是合法的 JSON：{exc}") from exc
        if isinstance(raw, dict) and not str(raw.get("name") or "").strip():
            raw = dict(raw)
            raw["name"] = source.stem
        return self.install(raw, source_dir=source.parent)

    def export_file(self, pack_id: str, dest: Path | str) -> Path:
        pack = self.get(pack_id)
        if pack is None:
            raise VoicePackError(f"声线包不存在：{pack_id}")
        target = Path(dest)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(pack.voice_json, target)
        except OSError as exc:
            raise VoicePackError(f"导出失败：{exc}") from exc
        return target

    def remove(self, pack_id: str) -> bool:
        """删除声线包目录；返回是否真的删除了内容。"""
        pack = self.get(pack_id)
        if pack is None:
            return False
        root = self._root.resolve()
        target = pack.root.resolve()
        if target == root or root not in target.parents:
            raise VoicePackError(f"拒绝删除声线目录以外的路径：{target}")
        try:
            shutil.rmtree(target)
        except OSError as exc:
            raise VoicePackError(f"删除失败：{exc}") from exc
        self.reload()
        return True
