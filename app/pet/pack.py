"""电子宠物形象包：内置默认形象 + 用户自定义形象包。

一个形象包就是一个文件夹（或 zip）：::

    my_pet/
      manifest.json
      sprites/
        idle_1.png
        ...

manifest.json 的字段说明见 docs/PET_PACK.md。本模块不依赖 Qt，方便单元测试。

安全约束：
* 形象包 id 只能是小写字母/数字/``-``/``_``，用户包不允许覆盖内置包；
* 缩略图/精灵路径必须位于形象包目录内部，拒绝 ``../`` 越界；
* 安装 zip 时逐项校验解压路径，防止 zip slip；
* 单个形象包体积上限 60 MB。
"""
from __future__ import annotations

import json
import random
import re
import shutil
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..respath import resource_path, user_data_dir

# 形象包格式标识保持旧值，确保改名前的用户形象包仍可直接导入
PET_FORMAT = "snaptrans-pet"
PET_FORMAT_VERSION = 1
BUILTIN_PACK_ID = "builtin_dafeiyu"
MAX_PACK_SIZE_MB = 60
_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{1,39}$")
_CLIP_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
_REQUIRED_CLIPS = ("idle",)


class PetPackError(Exception):
    """形象包无效或安装失败。"""


@dataclass(frozen=True)
class PetFrame:
    path: Path
    offset_x: int = 0
    offset_y: int = 0


@dataclass(frozen=True)
class PetClip:
    name: str
    frames: tuple[PetFrame, ...]
    fps: float = 1.0
    loop: bool = True

    @property
    def duration(self) -> float:
        if self.fps <= 0:
            return 1.0
        return max(0.2, len(self.frames) / self.fps)


@dataclass
class PetPack:
    id: str
    name: str
    root: Path
    canvas_width: int
    canvas_height: int
    default_scale: float
    clips: dict[str, PetClip]
    lines: dict[str, tuple[str, ...]] = field(default_factory=dict)
    description: str = ""
    author: str = ""
    builtin: bool = False

    def clip(self, name: str) -> PetClip:
        """取动画片段；缺失时回退到 idle（保证任何形象包都能动）。"""
        if name in self.clips:
            return self.clips[name]
        return self.clips["idle"]

    def has_clip(self, name: str) -> bool:
        return name in self.clips

    def line(self, key: str, rng: random.Random | None = None) -> str:
        values = self.lines.get(key) or ()
        if not values:
            return ""
        return (rng or random).choice(values)


@dataclass(frozen=True)
class PackEntry:
    """设置界面里展示的一个形象包，error 非空表示损坏但目录还在。"""

    id: str
    name: str
    root: Path
    builtin: bool = False
    error: str = ""

    @property
    def usable(self) -> bool:
        return not self.error


# ---------------------------------------------------------------------------
# 路径
# ---------------------------------------------------------------------------
def builtin_pack_root() -> Path:
    return resource_path("pet", "default")


def pets_dir() -> Path:
    path = user_data_dir() / "pets"
    path.mkdir(parents=True, exist_ok=True)
    return path


# ---------------------------------------------------------------------------
# 解析 / 校验
# ---------------------------------------------------------------------------
def _require_str(value: Any, key: str, *, allow_empty: bool = False, max_len: int = 200) -> str:
    if not isinstance(value, str):
        raise PetPackError(f"manifest.json 字段 {key} 必须是字符串")
    text = value.strip()
    if not text and not allow_empty:
        raise PetPackError(f"manifest.json 字段 {key} 不能为空")
    if len(text) > max_len:
        raise PetPackError(f"manifest.json 字段 {key} 过长（最多 {max_len} 字符）")
    return text


def _require_int(value: Any, key: str, *, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise PetPackError(f"manifest.json 字段 {key} 必须是整数")
    if not minimum <= value <= maximum:
        raise PetPackError(f"manifest.json 字段 {key} 超出范围（{minimum}~{maximum}）")
    return value


def _require_number(value: Any, key: str, *, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PetPackError(f"manifest.json 字段 {key} 必须是数字")
    number = float(value)
    if not minimum <= number <= maximum:
        raise PetPackError(f"manifest.json 字段 {key} 超出范围（{minimum}~{maximum}）")
    return number


def _resolve_inside(root: Path, relative: str, key: str) -> Path:
    if not isinstance(relative, str) or not relative.strip():
        raise PetPackError(f"manifest.json 字段 {key} 的路径不能为空")
    relative = relative.strip().replace("\\", "/")
    if relative.startswith("/") or re.match(r"^[a-zA-Z]:", relative):
        raise PetPackError(f"manifest.json 字段 {key} 不允许绝对路径：{relative}")
    candidate = (root / relative).resolve()
    base = root.resolve()
    if not candidate.is_relative_to(base):
        raise PetPackError(f"manifest.json 字段 {key} 的路径越界：{relative}")
    if candidate.suffix.lower() not in _IMAGE_SUFFIXES:
        raise PetPackError(f"manifest.json 字段 {key} 必须是 PNG/JPG/WEBP 图片：{relative}")
    if not candidate.is_file():
        raise PetPackError(f"缺少精灵图片：{relative}")
    return candidate


def _parse_frame(root: Path, raw: Any, clip_name: str, index: int) -> PetFrame:
    key = f"animations.{clip_name}.frames[{index}]"
    if isinstance(raw, str):
        file_name, offset_x, offset_y = raw, 0, 0
    elif isinstance(raw, dict):
        file_name = raw.get("file")
        try:
            offset_x = _require_int(raw.get("x", 0), f"{key}.x", minimum=-1000, maximum=1000)
            offset_y = _require_int(raw.get("y", 0), f"{key}.y", minimum=-1000, maximum=1000)
        except PetPackError:
            raise
        if file_name is None:
            raise PetPackError(f"{key} 缺少 file 字段")
    else:
        raise PetPackError(f"{key} 必须是图片路径字符串或 {{file,x,y}} 对象")
    return PetFrame(_resolve_inside(root, str(file_name), key), offset_x, offset_y)


def _parse_clip(root: Path, name: Any, raw: Any) -> PetClip:
    if not isinstance(name, str) or not _CLIP_PATTERN.match(name):
        raise PetPackError(f"动画片段名不合法：{name!r}（只能是小写字母/数字/下划线）")
    key = f"animations.{name}"
    if not isinstance(raw, dict):
        raise PetPackError(f"{key} 必须是对象")
    frames_raw = raw.get("frames")
    if not isinstance(frames_raw, list) or not frames_raw:
        raise PetPackError(f"{key}.frames 必须是非空数组")
    if len(frames_raw) > 240:
        raise PetPackError(f"{key}.frames 最多 240 帧")
    frames = tuple(_parse_frame(root, item, name, index) for index, item in enumerate(frames_raw))
    fps = _require_number(raw.get("fps", 1.0), f"{key}.fps", minimum=0.2, maximum=30.0)
    loop = raw.get("loop", True)
    if not isinstance(loop, bool):
        raise PetPackError(f"{key}.loop 必须是 true/false")
    return PetClip(name=name, frames=frames, fps=fps, loop=loop)


def _parse_lines(raw: Any) -> dict[str, tuple[str, ...]]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise PetPackError("manifest.json 字段 lines 必须是对象")
    result: dict[str, tuple[str, ...]] = {}
    for key, values in raw.items():
        if not isinstance(key, str) or not key.strip():
            raise PetPackError("lines 的键必须是非空字符串")
        if not isinstance(values, list):
            raise PetPackError(f"lines.{key} 必须是字符串数组")
        if len(values) > 40:
            raise PetPackError(f"lines.{key} 最多 40 条台词")
        cleaned: list[str] = []
        for value in values:
            if not isinstance(value, str):
                raise PetPackError(f"lines.{key} 只能包含字符串")
            text = value.strip()
            if len(text) > 200:
                raise PetPackError(f"lines.{key} 单条台词过长（最多 200 字）")
            if text:
                cleaned.append(text)
        result[key] = tuple(cleaned)
    return result


def parse_manifest(manifest: dict[str, Any], root: Path, *, builtin: bool = False) -> PetPack:
    """把已经读入的 manifest dict 解析成 PetPack，并校验所有图片存在。"""
    if not isinstance(manifest, dict):
        raise PetPackError("manifest.json 根节点必须是对象")
    if manifest.get("format") != PET_FORMAT:
        raise PetPackError(f"不是大肥译电子宠物形象包（format 应为 {PET_FORMAT}）")
    version = manifest.get("format_version", 1)
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise PetPackError("format_version 必须是正整数")
    if version > PET_FORMAT_VERSION:
        raise PetPackError(f"形象包版本过新（{version}），请升级大肥译")

    pack_id = manifest.get("id")
    if not isinstance(pack_id, str) or not _ID_PATTERN.match(pack_id):
        raise PetPackError("manifest.json 字段 id 不合法（2~40 位小写字母/数字/-/_）")
    if builtin and pack_id != BUILTIN_PACK_ID:
        raise PetPackError(f"内置形象包 id 应为 {BUILTIN_PACK_ID}")

    name = _require_str(manifest.get("name"), "name", max_len=40)
    author = _require_str(manifest.get("author", ""), "author", allow_empty=True, max_len=60)
    description = _require_str(
        manifest.get("description", ""), "description", allow_empty=True, max_len=400
    )

    canvas_raw = manifest.get("canvas", {})
    if not isinstance(canvas_raw, dict):
        raise PetPackError("manifest.json 字段 canvas 必须是对象")
    canvas_width = _require_int(
        canvas_raw.get("width", 680), "canvas.width", minimum=64, maximum=4096
    )
    canvas_height = _require_int(
        canvas_raw.get("height", 640), "canvas.height", minimum=64, maximum=4096
    )
    default_scale = _require_number(
        manifest.get("default_scale", 1.0), "default_scale", minimum=0.3, maximum=3.0
    )

    animations_raw = manifest.get("animations")
    if not isinstance(animations_raw, dict) or not animations_raw:
        raise PetPackError("manifest.json 字段 animations 不能为空")
    clips: dict[str, PetClip] = {}
    for clip_name, clip_raw in animations_raw.items():
        clip = _parse_clip(root, clip_name, clip_raw)
        clips[clip_name] = clip
    for required in _REQUIRED_CLIPS:
        if required not in clips:
            raise PetPackError(f"缺少必需的动画片段：{required}")

    return PetPack(
        id=pack_id,
        name=name,
        root=root,
        canvas_width=canvas_width,
        canvas_height=canvas_height,
        default_scale=default_scale,
        clips=clips,
        lines=_parse_lines(manifest.get("lines")),
        description=description,
        author=author,
        builtin=builtin,
    )


def load_pack(root: str | Path, *, builtin: bool = False) -> PetPack:
    """读取并校验一个形象包目录。"""
    root_path = Path(root)
    manifest_path = root_path / "manifest.json"
    if not manifest_path.is_file():
        raise PetPackError(f"缺少 manifest.json：{manifest_path}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except OSError as exc:
        raise PetPackError(f"无法读取 manifest.json：{exc}") from exc
    except ValueError as exc:
        raise PetPackError(f"manifest.json 不是合法 JSON：{exc}") from exc
    return parse_manifest(manifest, root_path, builtin=builtin)


# ---------------------------------------------------------------------------
# 查询 / 安装 / 删除 / 导出模板
# ---------------------------------------------------------------------------
def list_packs(user_root: str | Path | None = None) -> list[PackEntry]:
    """内置包 + 用户包列表；损坏的用户包也返回（带 error），便于界面展示。"""
    entries: list[PackEntry] = []
    try:
        builtin = load_pack(builtin_pack_root(), builtin=True)
        entries.append(
            PackEntry(builtin.id, builtin.name, builtin.root, builtin=True)
        )
    except PetPackError as exc:
        entries.append(
            PackEntry(BUILTIN_PACK_ID, "内置形象（损坏）", builtin_pack_root(), True, str(exc))
        )

    root = Path(user_root) if user_root is not None else pets_dir()
    if root.is_dir():
        for child in sorted(root.iterdir(), key=lambda p: p.name.lower()):
            if not child.is_dir() or child.name.startswith("."):
                continue
            try:
                pack = load_pack(child)
            except PetPackError as exc:
                entries.append(PackEntry(child.name, child.name, child, False, str(exc)))
            else:
                entries.append(PackEntry(pack.id, pack.name, child, False))
    return entries


def find_pack(pack_id: str, user_root: str | Path | None = None) -> PetPack:
    """按 id 查找形象包；找不到时抛出 PetPackError。"""
    if pack_id == BUILTIN_PACK_ID:
        return load_pack(builtin_pack_root(), builtin=True)
    root = Path(user_root) if user_root is not None else pets_dir()
    candidate = root / pack_id
    if not candidate.is_dir():
        raise PetPackError(f"找不到形象包：{pack_id}")
    return load_pack(candidate)


def _directory_size(path: Path) -> int:
    total = 0
    for child in path.rglob("*"):
        if child.is_file():
            total += child.stat().st_size
    return total


def _safe_extract_zip(archive: zipfile.ZipFile, target: Path) -> None:
    base = target.resolve()
    for info in archive.infolist():
        member = info.filename.replace("\\", "/")
        if member.startswith("/") or re.match(r"^[a-zA-Z]:", member):
            raise PetPackError(f"形象包 zip 包含非法路径：{info.filename}")
        resolved = (target / member).resolve()
        if not resolved.is_relative_to(base):
            raise PetPackError(f"形象包 zip 包含越界路径：{info.filename}")
    archive.extractall(target)


def _find_pack_root(base: Path) -> Path:
    if (base / "manifest.json").is_file():
        return base
    children = [
        child
        for child in base.iterdir()
        if child.is_dir() and not child.name.startswith(".") and (child / "manifest.json").is_file()
    ]
    if len(children) == 1:
        return children[0]
    raise PetPackError("形象包中未找到 manifest.json（应位于压缩包根目录或唯一子目录）")


def install_pack(
    source: str | Path,
    *,
    user_root: str | Path | None = None,
    replace: bool = True,
) -> PetPack:
    """安装 zip 或文件夹形式的形象包，返回安装后的 PetPack。"""
    source_path = Path(source)
    if not source_path.exists():
        raise PetPackError(f"形象包不存在：{source_path}")
    root = Path(user_root) if user_root is not None else pets_dir()
    root.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="snaptrans_pet_") as tmp:
        tmp_path = Path(tmp)
        if source_path.is_dir():
            work = tmp_path / "pack"
            shutil.copytree(source_path, work)
        elif source_path.suffix.lower() == ".zip":
            work = tmp_path / "pack"
            work.mkdir()
            try:
                with zipfile.ZipFile(source_path) as archive:
                    _safe_extract_zip(archive, work)
            except zipfile.BadZipFile as exc:
                raise PetPackError(f"不是有效的 zip 文件：{exc}") from exc
        else:
            raise PetPackError("请选择形象包文件夹或 .zip 文件")

        pack_root = _find_pack_root(work)
        pack = load_pack(pack_root)
        if pack.id == BUILTIN_PACK_ID:
            raise PetPackError("自定义形象包不能使用内置包 id，请修改 manifest.json 的 id")
        size_mb = _directory_size(pack_root) / (1024 * 1024)
        if size_mb > MAX_PACK_SIZE_MB:
            raise PetPackError(f"形象包过大（{size_mb:.1f} MB，上限 {MAX_PACK_SIZE_MB} MB）")

        target = root / pack.id
        if target.exists() and not replace:
            raise PetPackError(f"形象包已存在：{pack.id}")
        staging = root / f".{pack.id}.tmp"
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        shutil.copytree(pack_root, staging)
        if target.exists():
            shutil.rmtree(target)
        staging.rename(target)
    return load_pack(target)


def remove_pack(pack_id: str, *, user_root: str | Path | None = None) -> None:
    """删除用户形象包；内置包不允许删除。"""
    if pack_id == BUILTIN_PACK_ID:
        raise PetPackError("内置形象包不能删除")
    root = Path(user_root) if user_root is not None else pets_dir()
    target = root / pack_id
    if not target.is_dir():
        raise PetPackError(f"找不到形象包：{pack_id}")
    shutil.rmtree(target)


def export_template(dest_dir: str | Path) -> Path:
    """把内置形象导出为可编辑模板，方便用户替换成自己的宠物。"""
    dest = Path(dest_dir)
    dest.mkdir(parents=True, exist_ok=True)
    builtin = builtin_pack_root()
    target = dest / "my_pet_template"
    suffix = 2
    while target.exists():
        target = dest / f"my_pet_template_{suffix}"
        suffix += 1
    shutil.copytree(builtin, target)
    manifest_path = target / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["id"] = "my_pet"
    manifest["name"] = "我的宠物"
    manifest["author"] = ""
    manifest["description"] = (
        "从大肥译内置「大肥鱼」模板导出。替换 sprites 下的 PNG 即可换成自己的宠物。"
    )
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return target


def preview_image(pack: PetPack) -> Path:
    """形象包预览图：优先 idle 首帧。"""
    return pack.clip("idle").frames[0].path
