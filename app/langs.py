"""语言注册表（数据驱动，扩展新语言只需在此登记）。

每个语言条目包含：
    name       中文名
    native     该语言的自称（用于界面）
    bcp47      BCP-47 标签（TTS / 未来 ASR 使用）
    lcid       Windows LCID（TTS 选择匹配语言的系统语音时使用）
    rtl        是否从右到左书写
    engines    各翻译引擎使用的语言代码
    ocr_rec    OCR 识别模型的语言键（见 app.core.ocr，None 表示使用默认中英模型）
    cjk        译文是否为中日韩文字（用于决定拼接分隔符）
"""
from __future__ import annotations

from typing import Any

# 可以在任意语言之间切换；"auto" 仅作为源语言选项。
LANGUAGES: dict[str, dict[str, Any]] = {
    "en": {
        "name": "英语",
        "native": "English",
        "bcp47": "en-US",
        "lcid": 0x0409,
        "rtl": False,
        "cjk": False,
        "engines": {"mymemory": "en", "deepl": "EN", "openai": "English"},
        "ocr_rec": "default",
    },
    "zh-CN": {
        "name": "简体中文",
        "native": "简体中文",
        "bcp47": "zh-CN",
        "lcid": 0x0804,
        "rtl": False,
        "cjk": True,
        "engines": {"mymemory": "zh-CN", "deepl": "ZH", "openai": "Simplified Chinese"},
        "ocr_rec": "default",
    },
    "zh-TW": {
        "name": "繁体中文",
        "native": "繁體中文",
        "bcp47": "zh-TW",
        "lcid": 0x0404,
        "rtl": False,
        "cjk": True,
        "engines": {"mymemory": "zh-TW", "deepl": "ZH-HANT", "openai": "Traditional Chinese"},
        "ocr_rec": "default",
    },
    "ja": {
        "name": "日语",
        "native": "日本語",
        "bcp47": "ja-JP",
        "lcid": 0x0411,
        "rtl": False,
        "cjk": True,
        "engines": {"mymemory": "ja", "deepl": "JA", "openai": "Japanese"},
        "ocr_rec": None,
    },
    "ko": {
        "name": "韩语",
        "native": "한국어",
        "bcp47": "ko-KR",
        "lcid": 0x0412,
        "rtl": False,
        "cjk": True,
        "engines": {"mymemory": "ko", "deepl": "KO", "openai": "Korean"},
        "ocr_rec": None,
    },
    "fr": {
        "name": "法语",
        "native": "Français",
        "bcp47": "fr-FR",
        "lcid": 0x040C,
        "rtl": False,
        "cjk": False,
        "engines": {"mymemory": "fr", "deepl": "FR", "openai": "French"},
        "ocr_rec": None,
    },
    "de": {
        "name": "德语",
        "native": "Deutsch",
        "bcp47": "de-DE",
        "lcid": 0x0407,
        "rtl": False,
        "cjk": False,
        "engines": {"mymemory": "de", "deepl": "DE", "openai": "German"},
        "ocr_rec": None,
    },
    "es": {
        "name": "西班牙语",
        "native": "Español",
        "bcp47": "es-ES",
        "lcid": 0x0C0A,
        "rtl": False,
        "cjk": False,
        "engines": {"mymemory": "es", "deepl": "ES", "openai": "Spanish"},
        "ocr_rec": None,
    },
    "ru": {
        "name": "俄语",
        "native": "Русский",
        "bcp47": "ru-RU",
        "lcid": 0x0419,
        "rtl": False,
        "cjk": False,
        "engines": {"mymemory": "ru", "deepl": "RU", "openai": "Russian"},
        "ocr_rec": None,
    },
}

AUTO_SOURCE = "auto"
AUTO_LABEL = "自动检测"


def language(code: str) -> dict[str, Any] | None:
    return LANGUAGES.get(code)


def is_known(code: str) -> bool:
    return code in LANGUAGES


def language_name(code: str) -> str:
    if code == AUTO_SOURCE:
        return AUTO_LABEL
    info = LANGUAGES.get(code)
    return info["name"] if info else code


def display_label(code: str) -> str:
    if code == AUTO_SOURCE:
        return AUTO_LABEL
    info = LANGUAGES.get(code)
    if not info:
        return code
    return f"{info['name']}（{info['native']}）"


def engine_code(engine_id: str, code: str) -> str | None:
    """返回某引擎对语言 code 的具体代码；未登记则返回 None。"""
    info = LANGUAGES.get(code)
    if not info:
        return None
    mapping = info.get("engines", {})
    return mapping.get(engine_id)


def openai_name(code: str) -> str:
    return engine_code("openai", code) or language_name(code)


def is_cjk(code: str) -> bool:
    info = LANGUAGES.get(code)
    return bool(info and info.get("cjk"))


def lcid(code: str) -> int | None:
    """返回语言的 Windows LCID；未知语言返回 None。"""
    info = LANGUAGES.get(code)
    if not info:
        return None
    value = info.get("lcid")
    return int(value) if isinstance(value, int) and value > 0 else None


def source_languages() -> list[str]:
    return [AUTO_SOURCE, *LANGUAGES.keys()]


def target_languages() -> list[str]:
    return list(LANGUAGES.keys())


def direction_label(src: str, dst: str) -> str:
    return f"{language_name(src)} → {language_name(dst)}"


def default_pair() -> tuple[str, str]:
    return "en", "zh-CN"


def registry_errors() -> list[str]:
    """检查注册表完整性，供 selftest / 单测使用。"""
    errors: list[str] = []
    for code, info in LANGUAGES.items():
        for key in ("name", "native", "bcp47", "lcid", "rtl", "cjk", "engines", "ocr_rec"):
            if key not in info:
                errors.append(f"{code}: 缺少字段 {key}")
        lcid_value = info.get("lcid")
        if not isinstance(lcid_value, int) or lcid_value <= 0:
            errors.append(f"{code}: lcid 非法")
        engines = info.get("engines") or {}
        for engine_id in ("mymemory", "deepl", "openai"):
            if not engines.get(engine_id):
                errors.append(f"{code}: 缺少引擎 {engine_id} 的语言码")
        if not info.get("bcp47"):
            errors.append(f"{code}: bcp47 为空")
    if "en" not in LANGUAGES or "zh-CN" not in LANGUAGES:
        errors.append("缺少默认语言 en / zh-CN")
    return errors
