"""离线 OCR：基于 RapidOCR（PP-OCR ONNX 模型），中文/英文混合识别。

模型固化在 app/resources/models 下，可离线使用。不同语言可通过
langs.py 的 ocr_rec 字段或配置 ocr.rec_model 指定不同的识别模型，
实现截图识别语言的扩展。
"""
from __future__ import annotations

import io
import tempfile
import threading
from pathlib import Path
from typing import Any

from .. import langs
from ..respath import resource_path

MODELS_SUBDIR = "models"
DEFAULT_DET = "ch_PP-OCRv4_det_infer.onnx"
DEFAULT_CLS = "ch_ppocr_mobile_v2.0_cls_infer.onnx"
DEFAULT_REC = "ch_PP-OCRv4_rec_infer.onnx"


class OCRError(Exception):
    """OCR 错误，消息可直接展示给用户。"""


def models_dir() -> Path:
    return resource_path(MODELS_SUBDIR)


def _find_model(kind: str, configured: str = "") -> Path:
    """在 models 目录中定位模型：优先配置路径，否则按文件名模式匹配。"""
    directory = models_dir()
    if configured:
        candidate = Path(configured)
        if not candidate.is_absolute():
            candidate = directory / candidate
        if candidate.exists():
            return candidate
    if kind == "det":
        defaults = [DEFAULT_DET]
        patterns = ["*det*.onnx"]
    elif kind == "cls":
        defaults = [DEFAULT_CLS]
        patterns = ["*cls*.onnx"]
    else:
        defaults = [DEFAULT_REC]
        patterns = ["*rec*.onnx"]
    for name in defaults:
        candidate = directory / name
        if candidate.exists():
            return candidate
    if directory.exists():
        for pattern in patterns:
            matches = sorted(directory.glob(pattern))
            if matches:
                # 优先 PP-OCRv4 模型
                preferred = [m for m in matches if "v4" in m.name.lower()]
                return (preferred or matches)[0]
    raise OCRError(
        f"缺少 OCR {kind} 模型（{directory}）。请先运行 scripts/download_models.bat 固化模型。"
    )


def _find_named_model(name: str) -> Path | None:
    """按文件名查找模型（语言扩展时使用）。"""
    candidate = Path(name)
    if not candidate.is_absolute():
        candidate = models_dir() / name
    return candidate if candidate.exists() else None


def rec_model_for_language(lang: str | None, configured: str = "") -> Path | None:
    """返回某语言的识别模型路径；None 表示使用默认中英模型。

    语言条目的 ocr_rec 可以是 None（默认模型）、"default" 或模型文件名。
    configured（配置 ocr.rec_model）优先。
    """
    if configured:
        path = _find_named_model(configured)
        if path is not None:
            return path
    if not lang:
        return None
    info = langs.LANGUAGES.get(lang)
    if not info:
        return None
    rec_key = info.get("ocr_rec")
    if not rec_key or rec_key == "default":
        return None
    return _find_named_model(str(rec_key))


def _is_cjk_char(char: str) -> bool:
    return bool(char) and bool(
        "\u3400" <= char <= "\u9fff"
        or "\u3040" <= char <= "\u30ff"
        or "\uac00" <= char <= "\ud7af"
    )


def _needs_space(prev_text: str, next_text: str, gap: float, median_h: float) -> bool:
    if not prev_text or not next_text:
        return False
    if _is_cjk_char(prev_text[-1]) and _is_cjk_char(next_text[0]):
        return False
    if next_text[0] in ",.!?;:%，。！？；：、)）]】":
        return False
    if prev_text[-1] in "([（【":
        return False
    if prev_text.endswith("-"):
        return False
    return gap > max(1.5, median_h * 0.12)


class _OcrItem:
    __slots__ = ("x0", "y0", "x1", "y1", "text", "score")

    def __init__(self, x0: float, y0: float, x1: float, y1: float, text: str, score: float):
        self.x0, self.y0, self.x1, self.y1 = x0, y0, x1, y1
        self.text = text
        self.score = score

    @property
    def center_y(self) -> float:
        return (self.y0 + self.y1) / 2.0


def group_ocr_lines(result: Any, min_score: float = 0.5) -> str:
    """把 RapidOCR 的文本框按坐标重新排成阅读顺序。

    小字号截图常被检测成多个单词框；直接按返回顺序换行会把一行拆成多行。
    这里按垂直中心聚类成行、行内按 x 排序，并把行间大间距视为段落分隔。
    """
    items: list[_OcrItem] = []
    for item in result or []:
        try:
            box = item[0]
            text = str(item[1]).strip()
            score = float(item[2])
        except (IndexError, TypeError, ValueError):
            continue
        if not text or score < min_score:
            continue
        try:
            xs = [float(point[0]) for point in box]
            ys = [float(point[1]) for point in box]
        except (TypeError, ValueError, IndexError):
            continue
        if not xs or not ys:
            continue
        items.append(
            _OcrItem(min(xs), min(ys), max(xs), max(ys), text, score)
        )
    if not items:
        return ""

    heights = sorted(item.y1 - item.y0 for item in items if item.y1 > item.y0)
    median_h = heights[len(heights) // 2] if heights else 12.0
    row_tolerance = max(6.0, median_h * 0.6)

    items.sort(key=lambda entry: (entry.center_y, entry.x0))
    rows: list[list[_OcrItem]] = []
    row_centers: list[float] = []
    for item in items:
        if rows and abs(item.center_y - row_centers[-1]) <= row_tolerance:
            rows[-1].append(item)
            row_centers[-1] = sum(entry.center_y for entry in rows[-1]) / len(rows[-1])
        else:
            rows.append([item])
            row_centers.append(item.center_y)

    lines: list[str] = []
    previous_bottom: float | None = None
    for row in rows:
        row.sort(key=lambda entry: entry.x0)
        row_top = min(entry.y0 for entry in row)
        row_bottom = max(entry.y1 for entry in row)
        if previous_bottom is not None and row_top - previous_bottom > max(
            8.0, median_h * 1.3
        ):
            lines.append("")
        parts: list[str] = []
        previous: _OcrItem | None = None
        for entry in row:
            if previous is not None:
                gap = entry.x0 - previous.x1
                if _needs_space(previous.text, entry.text, gap, median_h):
                    parts.append(" ")
            parts.append(entry.text)
            previous = entry
        line = "".join(parts).strip()
        if line:
            lines.append(line)
        previous_bottom = row_bottom if previous_bottom is None else max(
            previous_bottom, row_bottom
        )
    return "\n".join(lines)


def model_status() -> tuple[bool, list[str]]:
    """检查三个 OCR 模型是否齐全，返回 (是否齐全, 缺失说明)。"""
    problems: list[str] = []
    for kind in ("det", "cls", "rec"):
        try:
            _find_model(kind)
        except OCRError as exc:
            problems.append(str(exc))
    return (not problems, problems)


def _find_package_config() -> Path | None:
    """定位 rapidocr 包自带的默认 YAML 配置，作为生成自定义配置的模板。"""
    try:
        import rapidocr_onnxruntime

        pkg_dir = Path(rapidocr_onnxruntime.__file__).resolve().parent
    except Exception:  # pragma: no cover - 依赖缺失时由调用方报错
        return None
    for candidate in (
        pkg_dir / "config.yaml",
        pkg_dir / "config" / "config.yaml",
        pkg_dir / "default_config.yaml",
    ):
        if candidate.exists():
            return candidate
    yamls = sorted(pkg_dir.rglob("*.yaml")) + sorted(pkg_dir.rglob("*.yml"))
    return yamls[0] if yamls else None


def _set_section_model(config: dict[str, Any], section: str, model_path: str) -> bool:
    """在 rapidocr 配置字典中设置指定 section 的 model_path（递归查找）。"""
    target = section.lower()
    changed = False

    def walk(node: dict[str, Any]) -> None:
        nonlocal changed
        for key, value in node.items():
            if isinstance(value, dict):
                if str(key).lower() == target:
                    value["model_path"] = model_path
                    changed = True
                walk(value)

    walk(config)
    return changed


class OCREngine:
    """线程安全的 OCR 引擎包装（按语言懒加载识别模型，缓存多个引擎）。"""

    def __init__(self, min_score: float = 0.5, det_model: str = "", rec_model: str = ""):
        self.min_score = float(min_score or 0.5)
        self.det_model = det_model or ""
        self.rec_model = rec_model or ""
        self._engines: dict[str, Any] = {}
        self._lock = threading.Lock()
        self._temp_configs: list[str] = []

    def _engine_key(self, rec_path: Path | None) -> str:
        return str(rec_path) if rec_path else "default"

    def _ensure_engine(self, rec_path: Path | None) -> Any:
        key = self._engine_key(rec_path)
        engine = self._engines.get(key)
        if engine is not None:
            return engine
        with self._lock:
            engine = self._engines.get(key)
            if engine is not None:
                return engine
            det_path = _find_model("det", self.det_model)
            cls_path = _find_model("cls")
            rec = rec_path or _find_model("rec")
            try:
                from rapidocr_onnxruntime import RapidOCR

                config_path = self._build_config(det_path, cls_path, rec)
                if config_path is not None:
                    try:
                        engine = RapidOCR(config_path=str(config_path))
                    except TypeError:
                        engine = RapidOCR()
                else:
                    engine = RapidOCR()
            except ImportError as exc:
                raise OCRError(
                    "未安装 OCR 依赖（rapidocr-onnxruntime）。请重新安装运行环境。"
                ) from exc
            except OCRError:
                raise
            except Exception as exc:
                raise OCRError(f"OCR 初始化失败：{exc}") from exc
            self._engines[key] = engine
            return engine

    def _build_config(self, det: Path, cls: Path, rec: Path) -> Path | None:
        template = _find_package_config()
        if template is None:
            return None
        try:
            import yaml

            with template.open("r", encoding="utf-8") as fh:
                config = yaml.safe_load(fh) or {}
            if not isinstance(config, dict):
                return None
            changed = False
            changed |= _set_section_model(config, "Det", str(det))
            changed |= _set_section_model(config, "Cls", str(cls))
            changed |= _set_section_model(config, "Rec", str(rec))
            if not changed:
                return None
            fd, tmp_path = tempfile.mkstemp(prefix="snaptrans_ocr_", suffix=".yaml")
            with io.open(fd, "w", encoding="utf-8") as fh:
                yaml.safe_dump(config, fh, allow_unicode=True, sort_keys=False)
            self._temp_configs.append(tmp_path)
            return Path(tmp_path)
        except Exception:
            return None

    def recognize(self, image: Any, lang: str | None = None) -> str:
        """识别 PIL.Image / PNG bytes，返回按行合并的文本。

        lang 为语言代码时，按 langs.py 的 ocr_rec 映射选择识别模型（默认中英模型）。
        """
        rec_path = rec_model_for_language(lang, self.rec_model)
        engine = self._ensure_engine(rec_path)
        try:
            from PIL import Image
            import numpy as np

            if isinstance(image, (bytes, bytearray)):
                pil = Image.open(io.BytesIO(image)).convert("RGB")
            elif isinstance(image, Image.Image):
                pil = image.convert("RGB")
            else:
                pil = image
            array = np.array(pil)
        except ImportError as exc:
            raise OCRError("缺少 Pillow/numpy 依赖，请重新安装运行环境") from exc
        except Exception as exc:
            raise OCRError(f"图像处理失败：{exc}") from exc

        try:
            result, _elapsed = engine(array)
        except Exception as exc:
            raise OCRError(f"OCR 识别失败：{exc}") from exc

        return group_ocr_lines(result, self.min_score)

    def close(self) -> None:
        self._engines.clear()
