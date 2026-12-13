"""翻译引擎：可插拔引擎接口 + 链式回退。

已实现：
    - MyMemoryEngine   免费、无需 key，默认启用（有每日配额）
    - OpenAIEngine     OpenAI 兼容接口（DeepSeek / OpenAI / Ollama / SiliconFlow...）
    - DeepLEngine      DeepL API（free / pro）

扩展新引擎：继承 EngineBase，实现 translate()，然后在 ENGINE_CLASSES 注册。
"""
from __future__ import annotations

import re
from typing import Any

import requests

from .. import langs
from .textproc import clean_translation, prepare_source_text

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36 DaFeiYi/0.1"
)
DEFAULT_TIMEOUT = 15.0


class EngineError(Exception):
    """翻译引擎错误，消息可直接展示给用户。"""


class EngineBase:
    id = ""
    display_name = ""

    def __init__(self, params: dict[str, Any] | None = None):
        self.params = params or {}

    def translate(self, text: str, src: str, dst: str) -> str:
        raise NotImplementedError

    # 供子类使用
    def _map_lang(self, code: str) -> str:
        mapped = langs.engine_code(self.id, code)
        if not mapped:
            raise EngineError(f"引擎不支持语言 {langs.language_name(code)}")
        return mapped


# ---------------------------------------------------------------------------
# MyMemory（免费，无需 key）
# ---------------------------------------------------------------------------
class MyMemoryEngine(EngineBase):
    id = "mymemory"
    display_name = "MyMemory（免费）"
    API = "https://api.mymemory.translated.net/get"
    MAX_BYTES = 480  # 单次请求字符数上限（UTF-8 字节，官方限制 500）

    def translate(self, text: str, src: str, dst: str) -> str:
        text = (text or "").strip()
        if not text:
            raise EngineError("没有可翻译的文本")
        if src == langs.AUTO_SOURCE:
            raise EngineError("MyMemory 不支持自动识别源语言，请在弹窗中指定源语言")
        src_code = self._map_lang(src)
        dst_code = self._map_lang(dst)
        if src_code == dst_code:
            return text
        # MyMemory 对含换行的整段文本会出现「行首重复」问题（实测），
        # 因此按段落分别请求，段落内再按字节上限切分。
        paragraphs = [p.strip() for p in re.split(r"\n+", text) if p.strip()]
        joiner = "" if langs.is_cjk(dst) else " "
        translated_paragraphs: list[str] = []
        for paragraph in paragraphs or [text]:
            parts = _split_for_limit(paragraph, self.MAX_BYTES)
            results = [self._one(part, src_code, dst_code) for part in parts]
            translated_paragraphs.append(
                joiner.join(item.strip() for item in results if item.strip())
            )
        return "\n\n".join(item for item in translated_paragraphs if item)

    def _one(self, text: str, src_code: str, dst_code: str) -> str:
        params: dict[str, str] = {"q": text, "langpair": f"{src_code}|{dst_code}"}
        email = str(self.params.get("email", "")).strip()
        if email:
            params["de"] = email
        try:
            resp = requests.get(
                self.API,
                params=params,
                headers={"User-Agent": USER_AGENT},
                timeout=DEFAULT_TIMEOUT,
            )
        except requests.RequestException as exc:
            raise EngineError(f"网络请求失败：{exc}") from exc
        try:
            data = resp.json()
        except ValueError as exc:
            raise EngineError(f"返回内容无法解析（HTTP {resp.status_code}）") from exc

        response_data = data.get("responseData") or {}
        translated = str(response_data.get("translatedText") or "").strip()
        status = data.get("responseStatus")
        if "MY MEMORY WARNING" in translated.upper():
            raise EngineError("MyMemory 今日免费额度已用完，请稍后重试或配置其他引擎")
        if status == 200 and translated:
            return translated
        detail = data.get("responseDetails") or f"HTTP {resp.status_code} / status={status}"
        if status in (403, 429):
            raise EngineError(f"MyMemory 额度或频率限制：{detail}")
        if resp.status_code >= 500:
            raise EngineError(f"MyMemory 服务暂时不可用：{detail}")
        raise EngineError(f"MyMemory 返回错误：{detail}")


def _split_for_limit(text: str, limit: int) -> list[str]:
    """按 UTF-8 字节上限切分文本，优先保留完整句子。"""
    if len(text.encode("utf-8")) <= limit:
        return [text]

    sentences = re.split(r"(?<=[.!?。！？])\s+", text)
    chunks: list[str] = []
    current = ""
    for sentence in sentences:
        sentence = sentence.strip()
        if not sentence:
            continue
        candidate = f"{current} {sentence}".strip() if current else sentence
        if len(candidate.encode("utf-8")) <= limit:
            current = candidate
            continue
        if current:
            chunks.append(current)
            current = ""
        if len(sentence.encode("utf-8")) <= limit:
            current = sentence
            continue
        # 单句仍超限：按词/字符硬切
        for piece in re.split(r"(\s+)", sentence):
            if not piece:
                continue
            candidate = f"{current}{piece}"
            if len(candidate.encode("utf-8")) > limit and current:
                chunks.append(current)
                current = piece
            else:
                current += piece
            while len(current.encode("utf-8")) > limit:
                # 极端长单词：按字符切
                encoded = current.encode("utf-8")
                cut = _utf8_cut_index(encoded, limit)
                head, current = encoded[:cut].decode("utf-8", "ignore"), encoded[cut:].decode(
                    "utf-8", "ignore"
                )
                if head:
                    chunks.append(head)
    if current.strip():
        chunks.append(current.strip())
    return chunks


def _utf8_cut_index(encoded: bytes, limit: int) -> int:
    """返回不截断 UTF-8 多字节字符的切分位置。"""
    cut = min(limit, len(encoded))
    while 0 < cut < len(encoded) and (encoded[cut] & 0xC0) == 0x80:
        cut -= 1
    return max(cut, 1)


# ---------------------------------------------------------------------------
# OpenAI 兼容接口
# ---------------------------------------------------------------------------
class OpenAIEngine(EngineBase):
    id = "openai"
    display_name = "OpenAI 兼容（DeepSeek / Ollama 等）"
    DEFAULT_PROMPT = (
        "你是一名专业翻译。请把用户给出的{src}文本翻译成{dst}。"
        "如果原文来自 PDF/OCR，存在断行、重复片段或标记符号，请先按语义修复再翻译。"
        "注意保留原文的段落结构与标题层级：每个段落单独成段，不要把全文压成一大段。"
        "只输出译文本身，不要解释、不要加引号；保留数字与专有名词。"
    )

    def translate(self, text: str, src: str, dst: str) -> str:
        text = (text or "").strip()
        if not text:
            raise EngineError("没有可翻译的文本")
        base_url = str(self.params.get("base_url") or "").strip().rstrip("/")
        model = str(self.params.get("model") or "").strip()
        api_key = str(self.params.get("api_key") or "").strip()
        if not base_url:
            raise EngineError("请在设置中填写 base_url")
        if not model:
            raise EngineError("请在设置中填写模型名（如 deepseek-chat）")
        local = "localhost" in base_url or "127.0.0.1" in base_url
        if not api_key and not local:
            raise EngineError("请在设置中填写 API Key")

        prompt = str(self.params.get("prompt") or "").strip() or self.DEFAULT_PROMPT
        prompt = prompt.replace("{src}", langs.openai_name(src)).replace(
            "{dst}", langs.openai_name(dst)
        )
        payload = {
            "model": model,
            "temperature": 0.2,
            "stream": False,
            "messages": [
                {"role": "system", "content": prompt},
                {"role": "user", "content": text},
            ],
        }
        headers = {"Content-Type": "application/json", "User-Agent": USER_AGENT}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        try:
            resp = requests.post(
                f"{base_url}/chat/completions",
                json=payload,
                headers=headers,
                timeout=DEFAULT_TIMEOUT,
            )
        except requests.RequestException as exc:
            raise EngineError(f"网络请求失败：{exc}") from exc
        if resp.status_code >= 400:
            raise EngineError(_http_error_message(resp))
        try:
            data = resp.json()
            content = data["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise EngineError("接口返回结构无法识别（不是 OpenAI 兼容接口？）") from exc
        content = str(content or "").strip()
        if not content:
            raise EngineError("接口返回了空译文")
        return content


# ---------------------------------------------------------------------------
# DeepL
# ---------------------------------------------------------------------------
class DeepLEngine(EngineBase):
    id = "deepl"
    display_name = "DeepL"

    def translate(self, text: str, src: str, dst: str) -> str:
        text = (text or "").strip()
        if not text:
            raise EngineError("没有可翻译的文本")
        auth_key = str(self.params.get("auth_key") or "").strip()
        if not auth_key:
            raise EngineError("请在设置中填写 DeepL Auth Key")
        endpoint = str(self.params.get("endpoint") or "api-free").strip()
        base = "https://api-free.deepl.com" if endpoint == "api-free" else "https://api.deepl.com"
        data: dict[str, str] = {
            "auth_key": auth_key,
            "text": text,
            "target_lang": self._map_lang(dst),
        }
        if src != langs.AUTO_SOURCE:
            data["source_lang"] = self._map_lang(src)
        try:
            resp = requests.post(
                f"{base}/v2/translate",
                data=data,
                headers={"User-Agent": USER_AGENT},
                timeout=DEFAULT_TIMEOUT,
            )
        except requests.RequestException as exc:
            raise EngineError(f"网络请求失败：{exc}") from exc
        if resp.status_code == 403:
            raise EngineError("DeepL 鉴权失败：Key 无效或额度不足")
        if resp.status_code >= 400:
            raise EngineError(_http_error_message(resp))
        try:
            payload = resp.json()
            return str(payload["translations"][0]["text"]).strip()
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise EngineError("DeepL 返回结构无法识别") from exc


# ---------------------------------------------------------------------------
# 引擎注册表与引擎链
# ---------------------------------------------------------------------------
ENGINE_CLASSES: dict[str, type[EngineBase]] = {
    "mymemory": MyMemoryEngine,
    "openai": OpenAIEngine,
    "deepl": DeepLEngine,
}

ENGINE_LABELS: dict[str, str] = {
    engine_id: cls.display_name for engine_id, cls in ENGINE_CLASSES.items()
}


def create_engine(engine_id: str, params: dict[str, Any] | None = None) -> EngineBase:
    cls = ENGINE_CLASSES.get(engine_id)
    if not cls:
        raise ValueError(f"未知翻译引擎：{engine_id}")
    return cls(params or {})


class ChainManager:
    """按顺序尝试各引擎，任一成功即返回；全部失败时汇总错误。"""

    def __init__(self, engines: list[EngineBase] | None = None):
        self.engines = engines or []

    @property
    def engine_names(self) -> list[str]:
        return [engine.display_name for engine in self.engines]

    def translate(self, text: str, src: str, dst: str) -> tuple[str, str]:
        """返回 (译文, 实际使用的引擎名)。"""
        if not self.engines:
            raise EngineError("未启用任何翻译引擎，请打开设置进行配置")
        cleaned_source = prepare_source_text(text)
        if not cleaned_source:
            raise EngineError("没有可翻译的文本")
        errors: list[str] = []
        for engine in self.engines:
            try:
                result = engine.translate(cleaned_source, src, dst)
            except EngineError as exc:
                errors.append(f"{engine.display_name}：{exc}")
                continue
            except Exception as exc:  # 兜底，避免一个引擎的 bug 拖垮整条链
                errors.append(f"{engine.display_name}：未知错误 {exc}")
                continue
            if result and result.strip():
                cleaned = clean_translation(result)
                if cleaned:
                    return cleaned, engine.display_name
            errors.append(f"{engine.display_name}：返回空译文")
        raise EngineError("所有翻译引擎均失败：\n" + "\n".join(errors))


def build_engine_chain(config: Any) -> ChainManager:
    """根据配置构建引擎链。"""
    engines: list[EngineBase] = []
    for engine_id in config.enabled_engine_ids():
        params = config.engine_settings(engine_id)
        try:
            engines.append(create_engine(engine_id, params))
        except ValueError:
            continue
    return ChainManager(engines)


def _http_error_message(resp: requests.Response) -> str:
    try:
        payload = resp.json()
    except ValueError:
        return f"HTTP {resp.status_code}：{resp.text[:200]}"
    detail = ""
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict):
            detail = str(error.get("message") or error)
        elif error:
            detail = str(error)
        detail = detail or str(payload.get("message") or "")
    return f"HTTP {resp.status_code}：{detail or resp.text[:200]}"
