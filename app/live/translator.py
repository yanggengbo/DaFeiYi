"""直播字幕翻译：复用现有引擎链，使用适合口语字幕的提示词。"""
from __future__ import annotations

import re

from .. import langs
from ..config import Config
from ..core.translate import ChainManager, EngineError, create_engine

LIVE_PROMPT = (
    "你是一名实时字幕翻译。请把用户给出的{src}直播口语翻译成{dst}，要求：\n"
    "1. 只输出译文，不要解释、不要加引号、不要加“译文：”之类前缀；\n"
    "2. 保持口语、简短自然，符合字幕阅读习惯；\n"
    "3. 人名、作品名、游戏术语使用常见译名，不确定时保留原文；\n"
    "4. 原文中的语气词、重复和不完整句子也尽量译成自然的中文短句。"
)


class LiveTranslateError(EngineError):
    """直播翻译失败（可直接展示）。"""


def live_prompt(config: Config | None, src: str, dst: str) -> str:
    template = ""
    if config is not None:
        template = str(config.get("live.prompt", "") or "").strip()
    template = template or LIVE_PROMPT
    return template.replace("{src}", langs.openai_name(src)).replace(
        "{dst}", langs.openai_name(dst)
    )


def build_live_chain(config: Config) -> ChainManager:
    """按用户引擎顺序构建直播专用链（仅覆盖 OpenAI 兼容引擎的提示词）。"""
    prompt = live_prompt(config, config.get("live.src", "ja"), config.get("live.dst", "zh-CN"))
    engines = []
    for engine_id in config.enabled_engine_ids():
        params = dict(config.engine_settings(engine_id))
        if engine_id == "openai":
            params["prompt"] = prompt
        try:
            engines.append(create_engine(engine_id, params))
        except ValueError:
            continue
    return ChainManager(engines)


def _clean(text: str) -> str:
    value = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    value = re.sub(r"[ \t]+", " ", value)
    value = re.sub(r"\n+", " ", value).strip()
    # 去掉模型偶尔加的整句引号
    for left, right in (("“", "”"), ("「", "」"), ('"', '"'), ("'", "'")):
        if len(value) >= 2 and value.startswith(left) and value.endswith(right):
            value = value[1:-1].strip()
    return value


class LiveTranslator:
    """一次翻译一句；引擎链回退与错误汇总由 ChainManager 负责。"""

    def __init__(self, chain: ChainManager):
        self.chain = chain

    @property
    def engines(self) -> list[str]:
        return list(self.chain.engine_names)

    def translate(self, text: str, src: str, dst: str) -> tuple[str, str]:
        if not self.chain.engines:
            raise LiveTranslateError("未启用任何翻译引擎，请打开设置进行配置")
        try:
            translated, engine = self.chain.translate(text, src, dst)
        except EngineError:
            raise
        except Exception as exc:  # noqa: BLE001 - 保持界面可展示的错误
            raise LiveTranslateError(f"翻译失败：{exc}") from exc
        cleaned = _clean(translated)
        if not cleaned:
            raise LiveTranslateError("翻译结果为空")
        return cleaned, engine
