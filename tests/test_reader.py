"""阅读模式纯逻辑测试：画面指纹、文本相似度、配置解析。"""
from __future__ import annotations

from PySide6 import QtCore, QtGui

from app import reader
from app.config import Config


def _image(color: str, size: int = 160) -> QtGui.QImage:
    image = QtGui.QImage(size, size, QtGui.QImage.Format.Format_RGB32)
    image.fill(QtGui.QColor(color))
    return image


def _noise_image(seed: int = 0, size: int = 64) -> QtGui.QImage:
    raw = bytes(
        (x * 7 + y * 13 + seed * 31) % 256 for y in range(size) for x in range(size)
    )
    image = QtGui.QImage(
        raw, size, size, size, QtGui.QImage.Format.Format_Grayscale8
    )
    return image.copy()


def test_frame_signature_is_stable_for_same_image():
    image = _noise_image(1)
    assert reader.frame_signature(image) == reader.frame_signature(image.copy())
    assert len(reader.frame_signature(image)) == reader.SAMPLE_SIZE * reader.SAMPLE_SIZE


def test_frame_signature_empty_image():
    assert reader.frame_signature(QtGui.QImage()) == b""
    assert reader.frame_signature(None) == b""


def test_frame_difference_same_and_different():
    first = reader.frame_signature(_noise_image(1))
    same = reader.frame_signature(_noise_image(1))
    other = reader.frame_signature(_noise_image(2))
    blank = reader.frame_signature(_image("#000000"))
    assert reader.frame_difference(first, same) == 0.0
    assert reader.frame_difference(first, other) > 0.5
    assert reader.frame_difference(first, blank) > 0.5
    assert reader.frame_difference(b"", blank) == 1.0


def test_texts_similar_ignores_whitespace_and_small_changes():
    page = "The quick brown fox jumps over the lazy dog. " * 3
    assert reader.texts_similar("", page) is False
    assert reader.texts_similar(page, "  ".join(page.split())) is True
    typo = page.replace("quick", "qu1ck")
    assert reader.texts_similar(page, typo) is True
    assert reader.texts_similar(page, "完全不同的另一页内容，和上一页没有关系。") is False
    assert reader.texts_similar("短", page) is False


def test_reader_settings_from_config_defaults():
    settings = reader.ReaderSettings.from_config(Config())
    assert settings.region is None
    assert settings.interval_ms == 800
    assert settings.settle_ms == 700
    assert settings.sensitivity == "medium"
    assert settings.auto_read is False
    assert settings.auto_scroll is True
    assert settings.newest_on_top is False
    assert settings.show_frame is True
    assert settings.keep_entries == 30


def test_reader_settings_clamps_invalid_values():
    config = Config()
    config.set("reader.interval_ms", 10)
    config.set("reader.settle_ms", 99999)
    config.set("reader.sensitivity", "crazy")
    config.set("reader.keep_entries", 0)
    config.set("reader.auto_scroll", False)
    config.set("reader.newest_on_top", True)
    config.set("reader.show_frame", False)
    config.set("reader.region", [10, 20, 300, 200])
    config.set("reader.panel_geometry", {"x": 1, "y": 2, "w": 430, "h": 600})
    settings = reader.ReaderSettings.from_config(config)
    assert settings.interval_ms == 300
    assert settings.settle_ms == 2000
    assert settings.sensitivity == "medium"
    assert settings.keep_entries == 5
    assert settings.auto_scroll is False
    assert settings.newest_on_top is True
    assert settings.show_frame is False
    assert settings.region == QtCore.QRect(10, 20, 300, 200)
    assert settings.panel_geometry == QtCore.QRect(1, 2, 430, 600)


def test_reader_settings_rejects_bad_region():
    config = Config()
    for bad in (
        [1, 2, 3],  # 长度不对
        "not-a-rect",
        [0, 0, 5, 5],  # 太小
        {"bad": 1},
    ):
        config.set("reader.region", bad)
        assert reader.ReaderSettings.from_config(config).region is None


def test_controller_refreshes_ocr_and_engine_chain(tmp_path):
    """设置里切换翻译引擎后，阅读模式不能继续用旧引擎链。"""
    app = QtCore.QCoreApplication.instance() or QtCore.QCoreApplication([])
    config = Config(path=tmp_path / "config.json")
    old_ocr, old_chain = object(), object()
    controller = reader.ReaderController(app, config, old_ocr, old_chain)
    try:
        assert controller._chain is old_chain
        new_ocr, new_chain = object(), object()
        controller.apply_config(ocr=new_ocr, chain=new_chain)
        assert controller._ocr is new_ocr
        assert controller._chain is new_chain
    finally:
        controller.shutdown()
