from __future__ import annotations

from app.core import ocr


def test_rec_model_for_language_default() -> None:
    assert ocr.rec_model_for_language(None) is None
    assert ocr.rec_model_for_language("en") is None
    assert ocr.rec_model_for_language("zh-CN") is None
    assert ocr.rec_model_for_language("unknown-language") is None


def test_rec_model_for_language_missing_file_falls_back() -> None:
    # 注册表中未登记的语言或文件不存在时，回退到默认中英模型
    assert ocr.rec_model_for_language("ja", configured="") is None
    assert ocr.rec_model_for_language("en", configured="no_such_model.onnx") is None


def test_model_status_when_models_present() -> None:
    ok, problems = ocr.model_status()
    # 在测试前运行 scripts/download_models.bat，复制依赖包自带的三个模型
    assert ok, "; ".join(problems)


def _item(text: str, x: float, y: float, width: float, height: float, score: float = 0.95):
    box = [
        [x, y],
        [x + width, y],
        [x + width, y + height],
        [x, y + height],
    ]
    return [box, text, score]


def test_group_ocr_fragments_into_single_line() -> None:
    result = [
        _item("Card-driven", 10, 10, 95, 20),
        _item("survival", 112, 10, 65, 20),
        _item("games", 184, 10, 55, 20),
        _item("second line", 10, 40, 120, 20),
    ]
    text = ocr.group_ocr_lines(result)
    lines = text.splitlines()
    assert lines[0] == "Card-driven survival games"
    assert lines[1] == "second line"


def test_group_ocr_cjk_without_spaces() -> None:
    result = [
        _item("中文", 10, 10, 40, 20),
        _item("测试", 51, 10, 40, 20),
    ]
    assert ocr.group_ocr_lines(result) == "中文测试"


def test_group_ocr_vertical_gap_creates_paragraph() -> None:
    result = [
        _item("first block", 10, 10, 100, 20),
        _item("second block", 10, 120, 100, 20),
    ]
    text = ocr.group_ocr_lines(result)
    assert text.splitlines()[0] == "first block"
    assert text.splitlines()[1] == ""
    assert text.splitlines()[2] == "second block"


def test_group_ocr_filters_low_confidence() -> None:
    result = [
        _item("keep this", 10, 10, 100, 20, score=0.9),
        _item("drop this", 10, 40, 100, 20, score=0.2),
    ]
    assert ocr.group_ocr_lines(result) == "keep this"
