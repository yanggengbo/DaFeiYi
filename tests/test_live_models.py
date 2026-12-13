from __future__ import annotations

from pathlib import Path

from app.live.models import (
    DEFAULT_MODEL_ID,
    MODEL_IDS,
    MODEL_SPECS,
    human_size,
    installed_models,
    is_installed,
    missing_files,
    model_dir,
    model_spec,
    model_status,
)


def test_model_defaults_and_files() -> None:
    assert DEFAULT_MODEL_ID == "small"
    assert "small" in MODEL_IDS
    small = MODEL_SPECS["small"]
    assert small.repo == "Systran/faster-whisper-small"
    assert "model.bin" in small.files
    assert small.size_bytes > 400_000_000
    assert small.size_text.endswith("MB") or small.size_text.endswith("GB")


def test_model_lookup_rejects_unknown() -> None:
    assert model_spec("tiny").id == "tiny"
    try:
        model_spec("nope")
    except Exception as exc:  # noqa: BLE001
        assert "未知" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("未知模型应抛错")


def test_human_size() -> None:
    assert human_size(512) == "512 B"
    assert human_size(1024) == "1.0 KB"
    assert human_size(1024 * 1024) == "1.0 MB"
    assert human_size(2 * 1024 * 1024 * 1024) == "2.0 GB"


def test_model_dir_custom_root(tmp_path: Path) -> None:
    spec = MODEL_SPECS["small"]
    assert model_dir(spec, "") == model_dir(spec, "").resolve().parent / "small"
    assert model_dir(spec, str(tmp_path)) == tmp_path


def test_missing_and_installed(tmp_path: Path) -> None:
    spec = MODEL_SPECS["small"]
    assert not is_installed(tmp_path, spec)
    assert set(missing_files(tmp_path, spec)) == set(spec.files)
    for name in spec.files:
        path = tmp_path / name
        path.write_bytes(b"x" * (1_100_000 if name == "model.bin" else 10))
    assert missing_files(tmp_path, spec) == []
    assert is_installed(tmp_path, spec)


def test_model_status_reports_size(tmp_path: Path) -> None:
    spec = MODEL_SPECS["small"]
    for name in spec.files:
        (tmp_path / name).write_bytes(b"x" * (1_100_000 if name == "model.bin" else 10))
    status = model_status(spec, str(tmp_path))
    assert status["installed"] is True
    assert status["model"] == "small"
    assert status["size"] > 1_000_000
    assert status["missing"] == []


def test_installed_models_shape(tmp_path: Path) -> None:
    result = installed_models(str(tmp_path))
    assert set(result) == set(MODEL_IDS)
    assert all(value is False for value in result.values())
