"""faster-whisper 模型规格、安装检测与断点续传下载。

模型不打包进 exe：默认使用 Systran 的 CTranslate2 转换版，首次在设置页
点击下载时保存到 ``%APPDATA%\\DaFeiYi\\models\\faster-whisper\\<id>``。
默认从 ``hf-mirror.com`` 下载（当前网络无法直连 huggingface.co），
下载器支持取消、断点续传和进度回调。
"""
from __future__ import annotations

import os
import re
import shutil
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import requests

from .. import __version__
from ..respath import user_data_dir

DEFAULT_ENDPOINT = "https://hf-mirror.com"
DEFAULT_MODEL_ID = "small"
USER_AGENT = (
    f"DaFeiYi/{__version__} (Windows; live subtitle model downloader)"
)


class ModelError(Exception):
    """模型目录/下载校验失败。"""


class DownloadCancelled(ModelError):
    """用户取消下载。"""


@dataclass(frozen=True)
class ModelSpec:
    id: str
    repo: str
    files: tuple[str, ...]
    size_bytes: int
    label: str
    note: str = ""

    @property
    def size_text(self) -> str:
        return human_size(self.size_bytes)

    @property
    def title(self) -> str:
        return f"{self.id} · {self.size_text} · {self.label}"


MODEL_SPECS: dict[str, ModelSpec] = {
    "tiny": ModelSpec(
        id="tiny",
        repo="Systran/faster-whisper-tiny",
        files=("config.json", "model.bin", "tokenizer.json", "vocabulary.txt"),
        size_bytes=75_000_000,
        label="最快，准确率较低",
        note="只适合快速验证；日语识别错误会明显偏多。",
    ),
    "base": ModelSpec(
        id="base",
        repo="Systran/faster-whisper-base",
        files=("config.json", "model.bin", "tokenizer.json", "vocabulary.txt"),
        size_bytes=145_000_000,
        label="较快，准确率一般",
        note="低配 CPU 的折中选择。",
    ),
    "small": ModelSpec(
        id="small",
        repo="Systran/faster-whisper-small",
        files=("config.json", "model.bin", "tokenizer.json", "vocabulary.txt"),
        size_bytes=485_000_000,
        label="推荐，CPU 可用",
        note="默认模型：日语准确率与 CPU 速度比较均衡。",
    ),
    "medium": ModelSpec(
        id="medium",
        repo="Systran/faster-whisper-medium",
        files=("config.json", "model.bin", "tokenizer.json", "vocabulary.txt"),
        size_bytes=1_533_000_000,
        label="更准，CPU 较慢",
        note="识别更准，但 CPU 上可能接近/超过实时速度；建议有 GPU 时使用。",
    ),
    "large-v3": ModelSpec(
        id="large-v3",
        repo="Systran/faster-whisper-large-v3",
        files=(
            "config.json",
            "model.bin",
            "preprocessor_config.json",
            "tokenizer.json",
            "vocabulary.json",
        ),
        size_bytes=3_100_000_000,
        label="最准，需要 GPU/耐心",
        note="约 3GB；CPU 上延迟很高，适合有 NVIDIA GPU 的环境。",
    ),
}

MODEL_IDS = tuple(MODEL_SPECS)


def model_spec(model_id: str) -> ModelSpec:
    spec = MODEL_SPECS.get(str(model_id or ""))
    if spec is None:
        raise ModelError(f"未知识别模型：{model_id}")
    return spec


def human_size(value: int | float) -> str:
    number = float(value)
    for unit in ("B", "KB", "MB", "GB"):
        if abs(number) < 1024.0 or unit == "GB":
            if unit == "B":
                return f"{int(number)} B"
            return f"{number:.1f} {unit}"
        number /= 1024.0
    return f"{number:.1f} GB"


def models_root() -> Path:
    path = user_data_dir() / "models" / "faster-whisper"
    path.mkdir(parents=True, exist_ok=True)
    return path


def model_dir(spec: ModelSpec, configured: str = "") -> Path:
    """返回模型目录；``configured`` 非空时作为完整模型目录使用。"""
    if str(configured or "").strip():
        return Path(str(configured).strip())
    return models_root() / spec.id


def missing_files(path: str | Path, spec: ModelSpec | None = None) -> list[str]:
    directory = Path(path)
    files = spec.files if spec is not None else ("model.bin", "config.json")
    missing: list[str] = []
    for name in files:
        file = directory / name
        if not file.is_file() or file.stat().st_size <= 0:
            missing.append(name)
    model_bin = directory / "model.bin"
    if model_bin.is_file() and model_bin.stat().st_size < 1_000_000:
        missing.append("model.bin（文件过小）")
    return missing


def is_installed(path: str | Path, spec: ModelSpec | None = None) -> bool:
    directory = Path(path)
    return directory.is_dir() and not missing_files(directory, spec)


def installed_models(configured: str = "") -> dict[str, bool]:
    result: dict[str, bool] = {}
    for model_id, spec in MODEL_SPECS.items():
        result[model_id] = is_installed(model_dir(spec, configured), spec)
    return result


def _request_url(endpoint: str, spec: ModelSpec, filename: str) -> str:
    base = str(endpoint or DEFAULT_ENDPOINT).strip().rstrip("/")
    return f"{base}/{spec.repo}/resolve/main/{filename}"


def _safe_name(filename: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", filename) or "file"


def download_model(
    spec: ModelSpec,
    target_dir: str | Path,
    *,
    endpoint: str = DEFAULT_ENDPOINT,
    progress: Callable[[dict], None] | None = None,
    cancel: threading.Event | None = None,
) -> Path:
    """下载/修复模型，返回模型目录。

    ``progress`` 会收到 ``percent/downloaded/total/speed/filename/message``。
    下载失败时保留 ``.part`` 文件，下次点击会断点续传。
    """
    directory = Path(target_dir)
    directory.mkdir(parents=True, exist_ok=True)
    try:
        free = shutil.disk_usage(directory).free
        if free < spec.size_bytes * 1.1:
            raise ModelError(
                f"磁盘空间不足：需要约 {human_size(spec.size_bytes)}，"
                f"当前可用 {human_size(free)}"
            )
    except OSError as exc:
        raise ModelError(f"检查磁盘空间失败：{exc}") from exc

    total = int(spec.size_bytes)
    downloaded = 0
    started = time.monotonic()
    last_report = 0.0
    endpoint = str(endpoint or DEFAULT_ENDPOINT).strip().rstrip("/")

    def report(filename: str, message: str = "", *, force: bool = False) -> None:
        nonlocal last_report
        now = time.monotonic()
        if not force and now - last_report < 0.12:
            return
        last_report = now
        elapsed = max(0.001, now - started)
        speed = downloaded / elapsed
        percent = 100.0 if message == "完成" else min(99.0, downloaded / max(1, total) * 100.0)
        if progress is not None:
            try:
                progress(
                    {
                        "percent": round(percent, 1),
                        "downloaded": int(downloaded),
                        "total": total,
                        "speed": speed,
                        "filename": filename,
                        "message": message,
                        "model": spec.id,
                    }
                )
            except Exception:  # noqa: BLE001 - 进度回调异常不影响下载
                pass

    def check_cancel() -> None:
        if cancel is not None and cancel.is_set():
            raise DownloadCancelled("已取消模型下载")

    try:
        for filename in spec.files:
            check_cancel()
            destination = directory / filename
            if destination.is_file() and destination.stat().st_size > 0:
                downloaded += destination.stat().st_size
                report(filename, "已存在")
                continue

            url = _request_url(endpoint, spec, filename)
            part = directory / (_safe_name(filename) + ".part")
            local_size = part.stat().st_size if part.is_file() else 0
            headers = {"User-Agent": USER_AGENT}
            if local_size > 0:
                headers["Range"] = f"bytes={local_size}-"

            try:
                response = requests.get(
                    url,
                    headers=headers,
                    stream=True,
                    timeout=(15, 120),
                    allow_redirects=True,
                )
            except requests.RequestException as exc:
                raise ModelError(f"下载 {filename} 失败（网络）：{exc}") from exc

            if response.status_code == 416:
                try:
                    part.unlink()
                except OSError:
                    pass
                raise ModelError(f"下载 {filename} 的续传位置无效，请重试")

            if response.status_code not in (200, 206):
                detail = response.text[:180].replace("\n", " ")
                raise ModelError(
                    f"下载 {filename} 失败：HTTP {response.status_code} {detail}"
                )

            if local_size > 0 and response.status_code == 206:
                mode = "ab"
                downloaded += local_size
            else:
                mode = "wb"
                local_size = 0
                downloaded = max(0, downloaded)

            report(filename, f"下载 {filename}")
            try:
                with part.open(mode) as handle:
                    for chunk in response.iter_content(chunk_size=64 * 1024):
                        check_cancel()
                        if not chunk:
                            continue
                        handle.write(chunk)
                        downloaded += len(chunk)
                        report(filename, f"下载 {filename}")
            except DownloadCancelled:
                raise
            except OSError as exc:
                raise ModelError(f"写入 {filename} 失败：{exc}") from exc
            finally:
                try:
                    response.close()
                except Exception:  # noqa: BLE001
                    pass

            try:
                os.replace(part, destination)
            except OSError as exc:
                raise ModelError(f"保存 {filename} 失败：{exc}") from exc

        check_cancel()
        missing = missing_files(directory, spec)
        if missing:
            raise ModelError("模型文件不完整：" + "、".join(missing))
        report(spec.files[-1] if spec.files else "", "完成", force=True)
        return directory
    except DownloadCancelled:
        raise
    except ModelError:
        raise
    except OSError as exc:
        raise ModelError(f"模型下载失败：{exc}") from exc


def model_status(spec: ModelSpec, configured: str = "") -> dict:
    directory = model_dir(spec, configured)
    missing = missing_files(directory, spec)
    size = 0
    if directory.is_dir():
        for file in directory.rglob("*"):
            if file.is_file():
                try:
                    size += file.stat().st_size
                except OSError:
                    pass
    return {
        "model": spec.id,
        "dir": str(directory),
        "installed": not missing,
        "missing": missing,
        "size": size,
        "size_text": human_size(size) if size else "",
    }
