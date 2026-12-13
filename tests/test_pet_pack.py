"""电子宠物形象包解析/安装/导出测试（不依赖 Qt）。"""
from __future__ import annotations

import base64
import json
import zipfile
from pathlib import Path

import pytest

from app.pet import pack

TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _write_png(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(TINY_PNG)


def make_pack(root: Path, pack_id: str = "my_pet", **extra) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    _write_png(root / "sprites" / "idle.png")
    manifest = {
        "format": "snaptrans-pet",
        "format_version": 1,
        "id": pack_id,
        "name": "测试宠物",
        "author": "测试",
        "description": "单元测试形象包",
        "canvas": {"width": 240, "height": 260},
        "default_scale": 1.0,
        "animations": {
            "idle": {"frames": ["sprites/idle.png"], "fps": 1, "loop": True}
        },
        "lines": {"pat": ["嘿嘿"]},
    }
    manifest.update(extra)
    (root / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
    )
    return root


def _manifest(root: Path) -> dict:
    return json.loads((root / "manifest.json").read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# 内置形象包
# ---------------------------------------------------------------------------
def test_builtin_pack_is_valid():
    loaded = pack.load_pack(pack.builtin_pack_root(), builtin=True)
    assert loaded.id == pack.BUILTIN_PACK_ID
    assert loaded.name == "大肥鱼"
    for clip_name in (
        "idle",
        "idle_side",
        "idle_back",
        "happy",
        "drag",
        "sleep",
        "speak",
        "turn",
    ):
        assert loaded.has_clip(clip_name)
        for frame in loaded.clip(clip_name).frames:
            assert frame.path.is_file(), frame.path
    assert loaded.clip("turn").duration > 0
    assert loaded.line("pat")
    assert loaded.canvas_width == 340 and loaded.canvas_height == 320


def test_find_builtin_pack():
    loaded = pack.find_pack(pack.BUILTIN_PACK_ID, user_root=Path("does-not-matter"))
    assert loaded.builtin is True


# ---------------------------------------------------------------------------
# 解析与校验
# ---------------------------------------------------------------------------
def test_parse_manifest_accepts_frame_objects(tmp_path: Path):
    root = make_pack(
        tmp_path / "pack",
        animations={
            "idle": {
                "frames": [
                    {"file": "sprites/idle.png", "x": 4, "y": -2},
                    "sprites/idle.png",
                ],
                "fps": 4,
                "loop": False,
            }
        },
    )
    loaded = pack.load_pack(root)
    clip = loaded.clip("idle")
    assert len(clip.frames) == 2
    assert clip.frames[0].offset_x == 4 and clip.frames[0].offset_y == -2
    assert clip.fps == 4.0 and clip.loop is False


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda m: m.update(format="other"), "不是大肥译"),
        (lambda m: m.update(format_version=99), "版本过新"),
        (lambda m: m.update(id="Bad ID"), "id 不合法"),
        (lambda m: m.update(name=""), "name"),
        (lambda m: m.update(animations={}), "animations"),
        (lambda m: m["animations"].pop("idle"), "animations"),
        (lambda m: m["animations"].update(idle={"frames": []}), "frames"),
        (lambda m: m["animations"].update(idle={"frames": ["sprites/idle.png"], "fps": 0}), "fps"),
        (
            lambda m: m["animations"].update(idle={"frames": ["sprites/idle.png"], "loop": "yes"}),
            "loop",
        ),
        (
            lambda m: m["animations"].update(idle={"frames": ["../idle.png"]}),
            "越界",
        ),
        (
            lambda m: m["animations"].update(idle={"frames": ["sprites/missing.png"]}),
            "缺少精灵图片",
        ),
        (lambda m: m["animations"].update(idle={"frames": ["sprites/idle.txt"]}), "PNG"),
        (lambda m: m.update(lines={"pat": "not-a-list"}), "lines.pat"),
    ],
)
def test_parse_manifest_rejects_invalid(tmp_path: Path, mutate, message):
    root = make_pack(tmp_path / "pack")
    manifest = _manifest(root)
    mutate(manifest)
    with pytest.raises(pack.PetPackError) as excinfo:
        pack.parse_manifest(manifest, root)
    assert message in str(excinfo.value)


def test_missing_manifest(tmp_path: Path):
    with pytest.raises(pack.PetPackError) as excinfo:
        pack.load_pack(tmp_path / "nope")
    assert "manifest.json" in str(excinfo.value)


# ---------------------------------------------------------------------------
# 安装 / 列表 / 删除
# ---------------------------------------------------------------------------
def test_install_from_folder_and_list(tmp_path: Path):
    source = make_pack(tmp_path / "source", pack_id="unit_pet")
    user_root = tmp_path / "user_pets"
    installed = pack.install_pack(source, user_root=user_root)
    assert installed.id == "unit_pet"
    assert (user_root / "unit_pet" / "manifest.json").is_file()

    entries = pack.list_packs(user_root)
    ids = [entry.id for entry in entries]
    assert pack.BUILTIN_PACK_ID in ids and "unit_pet" in ids
    loaded = pack.find_pack("unit_pet", user_root=user_root)
    assert loaded.name == "测试宠物"


def test_install_from_zip(tmp_path: Path):
    source = make_pack(tmp_path / "source", pack_id="zip_pet")
    zip_path = tmp_path / "pack.zip"
    with zipfile.ZipFile(zip_path, "w") as archive:
        for path in source.rglob("*"):
            if path.is_file():
                archive.write(path, path.relative_to(source).as_posix())
    user_root = tmp_path / "user_pets"
    installed = pack.install_pack(zip_path, user_root=user_root)
    assert installed.id == "zip_pet"


def test_install_zip_rejects_path_traversal(tmp_path: Path):
    zip_path = tmp_path / "evil.zip"
    with zipfile.ZipFile(zip_path, "w") as archive:
        archive.writestr("../evil.txt", "pwned")
        archive.writestr("manifest.json", "{}")
    with pytest.raises(pack.PetPackError) as excinfo:
        pack.install_pack(zip_path, user_root=tmp_path / "user_pets")
    assert "越界" in str(excinfo.value)


def test_install_rejects_builtin_id(tmp_path: Path):
    source = make_pack(tmp_path / "source", pack_id=pack.BUILTIN_PACK_ID)
    with pytest.raises(pack.PetPackError) as excinfo:
        pack.install_pack(source, user_root=tmp_path / "user_pets")
    assert "不能使用内置包 id" in str(excinfo.value)


def test_remove_pack(tmp_path: Path):
    source = make_pack(tmp_path / "source", pack_id="removable_pet")
    user_root = tmp_path / "user_pets"
    pack.install_pack(source, user_root=user_root)
    pack.remove_pack("removable_pet", user_root=user_root)
    assert not (user_root / "removable_pet").exists()
    with pytest.raises(pack.PetPackError):
        pack.remove_pack(pack.BUILTIN_PACK_ID, user_root=user_root)


def test_install_rejects_invalid_pack(tmp_path: Path):
    source = tmp_path / "broken"
    source.mkdir()
    (source / "manifest.json").write_text("{}", encoding="utf-8")
    with pytest.raises(pack.PetPackError):
        pack.install_pack(source, user_root=tmp_path / "user_pets")


# ---------------------------------------------------------------------------
# 导出模板
# ---------------------------------------------------------------------------
def test_export_template_can_be_installed(tmp_path: Path):
    target = tmp_path / "export"
    exported = pack.export_template(target)
    assert exported.name == "my_pet_template"
    manifest = json.loads((exported / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["id"] == "my_pet"
    assert manifest["name"] == "我的宠物"
    assert manifest["format"] == pack.PET_FORMAT
    for clip_name in ("idle", "turn"):
        assert clip_name in manifest["animations"]

    user_root = tmp_path / "user_pets"
    installed = pack.install_pack(exported, user_root=user_root)
    assert installed.id == "my_pet"
    assert installed.builtin is False


def test_pack_line_fallback():
    loaded = pack.load_pack(pack.builtin_pack_root(), builtin=True)
    assert loaded.line("pat")
    assert loaded.line("not-a-key") == ""
