"""配置管理：JSON 文件 + 默认值深合并 + 原子保存。"""
from __future__ import annotations

import copy
import json
import os
import tempfile
from pathlib import Path
from typing import Any

from . import APP_NAME
from .respath import default_config_path

DEFAULT_CONFIG: dict[str, Any] = {
    "version": 2,
    "language": {"src": "en", "dst": "zh-CN"},
    "hotkeys": {
        "screenshot": "Ctrl+Alt+S",
        "selection": "Ctrl+Alt+D",
        "clipboard": "Ctrl+Alt+V",
        "reader": "Ctrl+Alt+R",
        "live": "Ctrl+Alt+L",
    },
    "engines": {
        "order": ["mymemory", "openai", "deepl"],
        "mymemory": {"enabled": True, "email": ""},
        "openai": {
            "enabled": False,
            "base_url": "https://api.deepseek.com/v1",
            "api_key": "",
            "model": "deepseek-chat",
            "prompt": "",
        },
        "deepl": {"enabled": False, "auth_key": "", "endpoint": "api-free"},
    },
    "ocr": {"min_score": 0.5, "det_model": "", "rec_model": ""},
    "ui": {
        "popup_width": 620,
        "popup_height": 500,
        "save_history": True,
        "start_on_login": False,
    },
    "network": {"timeout": 15},
    "tts": {
        "provider": "system",
        "voice": "",
        "edge_voice": "",
        "rate": 0,
        "volume": 100,
        "auto_read": False,
    },
    "live": {
        "enabled": False,
        "src": "ja",
        "dst": "zh-CN",
        "audio_source": "loopback",
        "input_device": "",
        "asr_model": "small",
        "asr_model_dir": "",
        "asr_endpoint": "https://hf-mirror.com",
        "asr_device": "cpu",
        "vad_silence_ms": 550,
        "max_segment_sec": 8.0,
        "min_segment_sec": 0.35,
        "max_queue": 3,
        "max_lag_seconds": 10.0,
        "prompt": "",
        "show_source": True,
        "show_previous": True,
        "subtitle_font_size": 26,
        "subtitle_opacity": 0.72,
        "subtitle_locked": True,
        "subtitle_geometry": None,
        # 旧版预留字段，保留避免破坏旧配置文件；新逻辑使用 max_segment_sec
        "max_sentence_len": 120,
        "idle_flush_seconds": 2.0,
    },
    "reader": {
        "region": None,
        "interval_ms": 800,
        "settle_ms": 700,
        "sensitivity": "medium",
        "auto_read": False,
        "auto_scroll": True,
        "newest_on_top": False,
        "show_frame": True,
        "keep_entries": 30,
        "panel_geometry": None,
    },
    "pet": {
        "enabled": True,
        "pack": "builtin_dafeiyu",
        "scale": 1.0,
        "always_on_top": True,
        "bubble": True,
        "translate_reaction": True,
        "interaction_voice": False,
        "idle_sleep_seconds": 300,
        "pos_x": None,
        "pos_y": None,
    },
}

HOTKEY_NAMES = ("screenshot", "selection", "clipboard", "reader", "live")
HOTKEY_LABELS = {
    "screenshot": "截图翻译",
    "selection": "划词翻译",
    "clipboard": "剪贴板翻译",
    "reader": "阅读模式",
    "live": "直播字幕",
}


def _migrate_legacy_tts(raw: dict[str, Any]) -> None:
    """把旧版 ``ui.tts_*`` 与 ``pet.voice`` 迁移到顶层 ``tts`` 配置。

    旧版本的声线设置挂在电子宠物下，且 ``ui.tts_enabled`` 实际未被消费。
    迁移后朗读成为独立功能，默认声线为“按译文语言自动选择”（voice 留空）。
    """
    pet = raw.get("pet")
    ui = raw.get("ui")
    pet = pet if isinstance(pet, dict) else {}
    ui = ui if isinstance(ui, dict) else {}
    old_profile = pet.get("voice")
    old_profile = old_profile if isinstance(old_profile, dict) else {}

    tts = raw.get("tts")
    if not isinstance(tts, dict):
        tts = {}
        raw["tts"] = tts

    legacy_provider = old_profile.get("provider", "system")
    legacy_voice = old_profile.get("voice", "")
    legacy_rate = old_profile.get("rate", 0)
    if not isinstance(legacy_provider, str) or not legacy_provider.strip():
        legacy_provider = "system"
    if isinstance(legacy_rate, bool) or not isinstance(legacy_rate, (int, float)):
        legacy_rate = 0
    if not isinstance(legacy_voice, str) or not legacy_voice.strip():
        ui_voice = ui.get("tts_voice", "")
        legacy_voice = ui_voice if isinstance(ui_voice, str) else ""

    migrated = False
    if "provider" not in tts:
        tts["provider"] = legacy_provider.strip()
        migrated = True
    if "voice" not in tts:
        tts["voice"] = legacy_voice.strip()
        migrated = True
    if "rate" not in tts:
        tts["rate"] = int(legacy_rate)
        migrated = True
    if "auto_read" not in tts:
        tts["auto_read"] = bool(ui.get("tts_enabled", False)) or bool(
            pet.get("speak_translation", False)
        )
        migrated = True

    if migrated or "voice" in pet or "speak_translation" in pet or "tts_voice" in ui:
        pet.pop("voice", None)
        pet.pop("speak_translation", None)
        ui.pop("tts_voice", None)
        ui.pop("tts_enabled", None)



def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


class Config:
    """应用配置对象。"""

    def __init__(self, data: dict[str, Any] | None = None, path: Path | None = None):
        self.path = Path(path) if path else default_config_path()
        self.data = _deep_merge(DEFAULT_CONFIG, data or {})

    # ---------- 读写 ----------
    @classmethod
    def load(cls, path: str | Path | None = None) -> "Config":
        cfg_path = Path(path) if path else default_config_path()
        raw: dict[str, Any] = {}
        if cfg_path.exists():
            try:
                raw = json.loads(cfg_path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    raw = {}
            except (OSError, ValueError):
                raw = {}
        _migrate_legacy_tts(raw)
        cfg = cls(raw, cfg_path)
        cfg._migrate()
        return cfg
    def _migrate(self) -> None:
        version = self.data.get("version", 1)
        # v2：直播字幕正式启用。旧版直播段只有占位字段，源语言默认英语；
        # 首次升级时改成日语，已明确配置的新字段不受影响。
        if version < 2:
            live = self.data.get("live")
            if isinstance(live, dict) and str(live.get("src", "")) == "en":
                live["src"] = "ja"
            self.data["version"] = 2

    def save(self, path: str | Path | None = None) -> Path:
        target = Path(path) if path else self.path
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self.data, ensure_ascii=False, indent=2)
        fd, tmp_name = tempfile.mkstemp(
            prefix=f"{APP_NAME}_", suffix=".tmp", dir=str(target.parent)
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
            os.replace(tmp_name, target)
        finally:
            if os.path.exists(tmp_name):
                try:
                    os.remove(tmp_name)
                except OSError:
                    pass
        return target

    # ---------- 访问工具 ----------
    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.data
        for part in dotted.split("."):
            if isinstance(node, dict) and part in node:
                node = node[part]
            else:
                return default
        return node

    def set(self, dotted: str, value: Any) -> None:
        parts = dotted.split(".")
        node = self.data
        for part in parts[:-1]:
            if not isinstance(node.get(part), dict):
                node[part] = {}
            node = node[part]
        node[parts[-1]] = value

    # ---------- 常用属性 ----------
    @property
    def src_lang(self) -> str:
        return self.get("language.src", "en")

    @src_lang.setter
    def src_lang(self, value: str) -> None:
        self.set("language.src", value)

    @property
    def dst_lang(self) -> str:
        return self.get("language.dst", "zh-CN")

    @dst_lang.setter
    def dst_lang(self, value: str) -> None:
        self.set("language.dst", value)

    def hotkey(self, name: str) -> str:
        return self.get(f"hotkeys.{name}", DEFAULT_CONFIG["hotkeys"].get(name, ""))

    def set_hotkey(self, name: str, spec: str) -> None:
        if name in HOTKEY_NAMES:
            self.set(f"hotkeys.{name}", spec)

    def engine_settings(self, engine_id: str) -> dict[str, Any]:
        value = self.get(f"engines.{engine_id}", {})
        return value if isinstance(value, dict) else {}

    def enabled_engine_ids(self) -> list[str]:
        order = self.get("engines.order", []) or []
        known = {"mymemory", "openai", "deepl"}
        result: list[str] = []
        for engine_id in order:
            if engine_id not in known or engine_id in result:
                continue
            if self.get(f"engines.{engine_id}.enabled", False):
                result.append(engine_id)
        return result

    @property
    def timeout(self) -> float:
        try:
            return max(3.0, float(self.get("network.timeout", 15)))
        except (TypeError, ValueError):
            return 15.0
