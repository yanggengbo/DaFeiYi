"""用户数据目录改名迁移测试。"""
from __future__ import annotations

from pathlib import Path

from app import respath


def test_user_data_migrates_legacy_snaptrans_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    legacy = tmp_path / "SnapTrans"
    legacy.mkdir()
    (legacy / "config.json").write_text('{"language": {"dst": "ja"}}', encoding="utf-8")
    (legacy / "history.db").write_bytes(b"legacy-history")
    pets = legacy / "pets" / "custom_pet"
    pets.mkdir(parents=True)
    (pets / "manifest.json").write_text("{}", encoding="utf-8")

    target = respath.user_data_dir()
    assert target == tmp_path / "DaFeiYi"
    assert (target / "config.json").read_text(encoding="utf-8") == '{"language": {"dst": "ja"}}'
    assert (target / "history.db").read_bytes() == b"legacy-history"
    assert (target / "pets" / "custom_pet" / "manifest.json").is_file()
    # 不删除旧目录，数据迁移失败时仍可回退
    assert legacy.is_dir()


def test_existing_new_dir_is_not_overwritten(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    legacy = tmp_path / "SnapTrans"
    legacy.mkdir()
    (legacy / "config.json").write_text('{"old": true}', encoding="utf-8")
    target = tmp_path / "DaFeiYi"
    target.mkdir()
    (target / "config.json").write_text('{"new": true}', encoding="utf-8")

    assert respath.user_data_dir() == target
    assert (target / "config.json").read_text(encoding="utf-8") == '{"new": true}'
