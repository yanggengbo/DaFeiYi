"""声线包解析、导入与仓库测试。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core import voice_packs


def _gpt_pack(**overrides) -> dict:
    data = {
        "name": "曼波音",
        "type": "gptsovits",
        "ref_audio": "refs/refer.wav",
        "ref_text": "你好，我是曼波",
        "langs": ["zh"],
    }
    data.update(overrides)
    return data


def test_normalize_gptsovits_defaults():
    data = voice_packs.normalize_pack(_gpt_pack())
    assert data["endpoint"] == voice_packs.DEFAULT_GPTSOVITS_ENDPOINT
    assert data["ref_lang"] == "zh"
    assert data["text_lang"] == "auto"
    assert data["text_split_method"] == "cut5"
    assert data["langs"] == ["zh"]
    assert data["timeout"] == 60
    assert data["type"] == "gptsovits"


def test_normalize_gptsovits_accepts_custom_endpoint_and_speed():
    data = voice_packs.normalize_pack(
        _gpt_pack(endpoint="http://192.168.1.5:9880/", speed_factor=1.2)
    )
    assert data["endpoint"] == "http://192.168.1.5:9880"
    assert data["speed_factor"] == 1.2


def test_normalize_gptsovits_rejects_bad_language():
    with pytest.raises(voice_packs.VoicePackError):
        voice_packs.normalize_pack(_gpt_pack(ref_lang="fr"))


@pytest.mark.parametrize("payload", [None, "bad", 42, []])
def test_normalize_rejects_non_object(payload):
    with pytest.raises(voice_packs.VoicePackError):
        voice_packs.normalize_pack(payload)


def test_normalize_requires_core_fields():
    with pytest.raises(voice_packs.VoicePackError, match="名称"):
        voice_packs.normalize_pack({"type": "gptsovits"})
    with pytest.raises(voice_packs.VoicePackError, match="类型"):
        voice_packs.normalize_pack({"name": "x", "type": "magic"})
    with pytest.raises(voice_packs.VoicePackError, match="参考音频"):
        voice_packs.normalize_pack({"name": "x", "type": "gptsovits"})
    with pytest.raises(voice_packs.VoicePackError, match="接口地址"):
        voice_packs.normalize_pack({"name": "x", "type": "http"})
    with pytest.raises(voice_packs.VoicePackError, match="接口地址"):
        voice_packs.normalize_pack({"name": "x", "type": "openai"})


def test_normalize_http_pack():
    data = voice_packs.normalize_pack(
        {
            "name": "广播接口",
            "type": "http",
            "url": "https://example.com/tts",
            "headers": {"X-Token": "abc"},
            "body": {"text": "{text}", "lang": "{lang}"},
        }
    )
    assert data["method"] == "POST"
    assert data["format"] == "mp3"
    assert data["headers"] == {"X-Token": "abc"}
    assert data["query"] == {}


def test_normalize_http_pack_validates_method_and_format():
    base = {"name": "x", "type": "http", "url": "https://example.com/tts"}
    with pytest.raises(voice_packs.VoicePackError, match="请求方法"):
        voice_packs.normalize_pack({**base, "method": "PUT"})
    with pytest.raises(voice_packs.VoicePackError, match="音频格式"):
        voice_packs.normalize_pack({**base, "format": "flac"})
    with pytest.raises(voice_packs.VoicePackError, match="请求体"):
        voice_packs.normalize_pack({**base, "body": 3})


def test_normalize_openai_pack_defaults():
    data = voice_packs.normalize_pack(
        {"name": "OpenAI", "type": "openai", "base_url": "https://api.openai.com/v1/"}
    )
    assert data["base_url"] == "https://api.openai.com/v1"
    assert data["model"] == "tts-1"
    assert data["voice"] == "alloy"
    assert data["format"] == "mp3"
    assert data["extra_body"] == {}


def test_normalize_langs_accepts_string():
    data = voice_packs.normalize_pack(_gpt_pack(langs="zh，en, ja"))
    assert data["langs"] == ["zh", "en", "ja"]


def test_pack_id_from_name():
    assert voice_packs.pack_id_from_name("mambo") == "mambo"
    assert voice_packs.pack_id_from_name("mambo", ["mambo"]) == "mambo-2"
    generated = voice_packs.pack_id_from_name("曼波音")
    assert generated.startswith("voice-")
    assert voice_packs.normalize_id("Hello World!") == "hello-world"
    assert voice_packs.normalize_id("中文名字") == ""


def _make_store(tmp_path: Path) -> voice_packs.VoicePackStore:
    return voice_packs.VoicePackStore(tmp_path / "voices")


def _write_ref_audio(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"RIFF0000WAVE")


def test_store_install_list_and_remove(tmp_path):
    store = _make_store(tmp_path)
    pack = store.install(_gpt_pack(), source_dir=tmp_path)
    assert pack.id == "mambo" or pack.id.startswith("voice-")
    assert (store.root / pack.id / voice_packs.PACK_FILE).is_file()
    assert [item.id for item in store.packs] == [pack.id]
    assert store.get(pack.id) is not None
    assert store.remove(pack.id) is True
    assert store.packs == []
    assert store.remove(pack.id) is False


def test_store_install_keeps_unique_ids(tmp_path):
    store = _make_store(tmp_path)
    first = store.install(_gpt_pack(name="曼波音"), source_dir=tmp_path)
    second = store.install(_gpt_pack(name="曼波音"), source_dir=tmp_path)
    assert first.id != second.id
    assert len(store.packs) == 2


def test_store_spec_resolves_relative_paths(tmp_path):
    store = _make_store(tmp_path)
    pack = store.install(_gpt_pack(), source_dir=tmp_path)
    _write_ref_audio(tmp_path / "refs" / "refer.wav")
    spec = pack.spec()
    assert Path(spec["ref_audio"]) == (tmp_path / "refs" / "refer.wav").resolve()


def test_store_spec_rejects_missing_ref_audio(tmp_path):
    store = _make_store(tmp_path)
    pack = store.install(_gpt_pack(), source_dir=tmp_path)
    with pytest.raises(voice_packs.VoicePackError, match="参考音频不存在"):
        pack.spec()


def test_store_import_file_absolutizes_relative_paths(tmp_path):
    source_dir = tmp_path / "download"
    source_dir.mkdir()
    _write_ref_audio(source_dir / "refer.wav")
    payload = _gpt_pack(ref_audio="refer.wav")
    json_path = source_dir / "voice.json"
    json_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    store = _make_store(tmp_path)
    pack = store.import_file(json_path)
    assert Path(pack.data["ref_audio"]) == (source_dir / "refer.wav").resolve()
    assert pack.spec()["ref_audio"] == str((source_dir / "refer.wav").resolve())


def test_store_import_rejects_broken_json(tmp_path):
    json_path = tmp_path / "bad.json"
    json_path.write_text("{not json", encoding="utf-8")
    store = _make_store(tmp_path)
    with pytest.raises(voice_packs.VoicePackError, match="JSON"):
        store.import_file(json_path)


def test_store_import_uses_file_stem_as_name(tmp_path):
    json_path = tmp_path / "mambo-voice.json"
    json_path.write_text(
        json.dumps({"type": "openai", "base_url": "https://x/v1"}, ensure_ascii=False),
        encoding="utf-8",
    )
    store = _make_store(tmp_path)
    pack = store.import_file(json_path)
    assert pack.name == "mambo-voice"


def test_store_reports_broken_pack_without_breaking_others(tmp_path):
    store = _make_store(tmp_path)
    store.install(_gpt_pack(), source_dir=tmp_path)
    broken = store.root / "broken"
    broken.mkdir()
    (broken / voice_packs.PACK_FILE).write_text("{bad", encoding="utf-8")
    store.reload()
    assert len(store.packs) == 1
    assert store.errors and "broken" in store.errors[0]


def test_pack_language_support():
    pack = voice_packs.VoicePack(
        id="mambo",
        name="曼波音",
        type="gptsovits",
        data={"langs": ["zh"]},
        root=Path("."),
    )
    assert pack.supports("zh-CN")
    assert pack.supports("zh")
    assert not pack.supports("en-US")
    assert not pack.supports("ja")
    everything = voice_packs.VoicePack(
        id="all", name="全部", type="gptsovits", data={"langs": []}, root=Path(".")
    )
    assert everything.supports("en")
    assert everything.langs == ()


def test_pack_summary_labels():
    gpt = voice_packs.VoicePack(
        id="a",
        name="曼波",
        type="gptsovits",
        data={"endpoint": "http://127.0.0.1:9880"},
        root=Path("."),
    )
    assert "GPT-SoVITS" in gpt.summary()
    assert "127.0.0.1" in gpt.summary()
    http_pack = voice_packs.VoicePack(
        id="b",
        name="广播",
        type="http",
        data={"url": "https://example.com/tts"},
        root=Path("."),
    )
    assert "example.com" in http_pack.summary()
