from __future__ import annotations

from app.core import textproc


def test_strip_html_and_entities_from_source() -> None:
    raw = "The <em>core</em> &amp; <b>main</b> value."
    assert textproc.prepare_source_text(raw) == "The core & main value."


def test_strip_em_from_translation() -> None:
    translated = "本游戏遵循<em>核心玩法逻辑</em>，将卡牌作为核心载体。"
    assert textproc.clean_translation(translated) == "本游戏遵循核心玩法逻辑，将卡牌作为核心载体。"


def test_reflow_pdf_hard_wraps() -> None:
    raw = (
        "The early sailing challenges were praised by the players for\n"
        "their strong strategic nature and vivid scenery. \"Coastal Log:\n"
        "Northern Shore\" serves as a benchmark of this type.\n"
    )
    cleaned = textproc.prepare_source_text(raw)
    assert "\n" not in cleaned
    assert "players for their strong strategic nature" in cleaned
    assert "Coastal Log: Northern Shore" in cleaned


def test_overlap_lines_are_trimmed() -> None:
    raw = (
        "the game serves as a benchmark of this type\n"
        "of this type, but similar domestic games still lack references\n"
        "references for development\n"
    )
    cleaned = textproc.prepare_source_text(raw)
    assert cleaned.count("of this type") == 1
    assert cleaned.count("references") == 1
    assert "benchmark of this type, but similar domestic games" in cleaned


def test_pdf_paragraph_recovery_without_blank_lines() -> None:
    raw = (
        "ABSTRACT\n"
        "At a small coastal station, researchers compared the records from the lighthouse\n"
        "with weather notes collected by sailors. The first set of measurements came from\n"
        "a paper log in the harbor office. We studied the original color charts to see\n"
        "whether the change in water color could reveal the approach of a storm long\n"
        "before the wind picked up. The same readings were later used in a classroom\n"
        "survival game.\n"
        "Each student was asked to steer a boat to the nearest safe harbor by following a\n"
        "series of clues from the lighthouse. The simulator displayed a map of the coastline\n"
        "and a compass. Each time a new reading arrived the map would show its location\n"
        "beside the ship. We implemented the map and the controls using the standard\n"
        "UGUI system.\n"
    )
    cleaned = textproc.prepare_source_text(raw)
    paragraphs = [part for part in cleaned.split("\n\n") if part]
    assert paragraphs[0] == "ABSTRACT"
    assert len(paragraphs) >= 3
    assert any("survival game." in part for part in paragraphs)
    assert any("UGUI system." in part for part in paragraphs)


def test_ocr_partial_blank_lines_do_not_disable_paragraph_recovery() -> None:
    """OCR 偶尔只识别出一个空行（如标题前），不能因此让其它段落粘在一起。"""
    raw = (
        "ABSTRACT\n"
        "At a small coastal station, researchers compared the records from the lighthouse\n"
        "with weather notes collected by sailors. The first set of measurements came from\n"
        "a paper log in the harbor office. We studied the original color charts to see\n"
        "whether the change in water color could reveal the approach of a storm long\n"
        "before the wind picked up. The same readings were later used in a classroom\n"
        "survival game.\n"
        "Each student was asked to steer a boat to the nearest safe harbor by following a\n"
        "series of clues from the lighthouse. The simulator displayed a map of the coastline\n"
        "and a compass. Each time a new reading arrived the map would show its location\n"
        "beside the ship. We implemented the map and the controls using the standard\n"
        "UGUI system.\n"
        "Most students found the nearest harbor. We repeated the exercise with a new\n"
        "map and no weather reports to see how the available information affected the\n"
        "choice of route.\n"
        "\n"
        "Key words: Unity;Coastal Navigation;Weather;Survival Game\n"
    )
    cleaned = textproc.prepare_source_text(raw)
    paragraphs = [part for part in cleaned.split("\n\n") if part]
    assert paragraphs[0] == "ABSTRACT"
    assert any(part.endswith("survival game.") for part in paragraphs), paragraphs
    assert any(part.endswith("UGUI system.") for part in paragraphs), paragraphs
    assert paragraphs[-1].startswith("Key words: Unity;"), paragraphs
    # 三个正文段落不能又被压成一段
    body = [part for part in paragraphs[1:] if not part.startswith("Key words:")]
    assert len(body) >= 3, paragraphs


def test_long_keywords_line_is_kept_as_heading() -> None:
    """Key words 后面可能跟很长的关键词列表，仍应独立成段。"""
    raw = (
        "Tests show that the game provides a reusable reference solution for similar projects.\n"
        "Keywords: Unity;backpack system;toolbar;card management;survival game;offline OCR\n"
    )
    cleaned = textproc.prepare_source_text(raw)
    paragraphs = [part for part in cleaned.split("\n\n") if part]
    assert len(paragraphs) == 2, cleaned
    assert paragraphs[-1].startswith("Keywords: Unity;")


def test_heading_kept_separate_from_body() -> None:
    raw = "ABSTRACT\nCard-driven survival games are widely recognized by players.\n"
    cleaned = textproc.prepare_source_text(raw)
    assert cleaned.startswith("ABSTRACT\n\n")
    assert "Card-driven survival games" in cleaned


def test_dehyphenate_line_break() -> None:
    raw = "survival-\ngame\n"
    assert textproc.prepare_source_text(raw) == "survivalgame"


def test_blank_line_preserves_paragraphs() -> None:
    raw = "First paragraph line one.\nline two.\n\nSecond paragraph.\n"
    cleaned = textproc.prepare_source_text(raw)
    paragraphs = cleaned.split("\n\n")
    assert len(paragraphs) == 2
    assert paragraphs[0].startswith("First paragraph line one.")
    assert paragraphs[1] == "Second paragraph."


def test_bullets_kept_separate() -> None:
    raw = "Features:\n- Fast startup\n- Offline OCR\n- Global hotkey\n"
    cleaned = textproc.prepare_source_text(raw)
    assert "Features:" in cleaned
    for item in ("Fast startup", "Offline OCR", "Global hotkey"):
        assert item in cleaned


def test_cjk_lines_join_without_extra_space() -> None:
    raw = "第一句中文\n第二句中文\n"
    assert textproc.prepare_source_text(raw) == "第一句中文第二句中文"


def test_translation_preserves_soft_line_breaks() -> None:
    translated = "卡牌驱动型生存游戏因其\n浓厚的策略性而广受认可。\n"
    assert textproc.clean_translation(translated) == "卡牌驱动型生存游戏因其\n浓厚的策略性而广受认可。"


def test_translation_keeps_paragraph_break() -> None:
    translated = "第一段。\n\n第二段。\n"
    assert textproc.clean_translation(translated) == "第一段。\n\n第二段。"


def test_empty_inputs() -> None:
    assert textproc.prepare_source_text("") == ""
    assert textproc.clean_translation("   \n  ") == ""
