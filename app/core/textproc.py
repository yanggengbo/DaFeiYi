"""文本清理与排版修复。

PDF 阅读器、网页、OCR 常常产生「硬换行、重叠行、HTML 标记、零宽字符」等噪声。
这些噪声会严重破坏 MyMemory 这类按行处理的翻译引擎（出现重复短语、断句），
因此在送入翻译引擎前统一做清理，并在展示译文前清理引擎输出的标记。

主要入口：
    prepare_source_text(text)   清理待翻译原文（去标记/去零宽/去除相邻行重叠/重排段落）
    clean_translation(text)     清理译文（去掉 <em> 等标记、合并软换行）
"""
from __future__ import annotations

import html
import re
import unicodedata

_ZERO_WIDTH = dict.fromkeys(
    map(ord, "\u200b\u200c\u200d\u200e\u200f\u2060\ufeff\u00ad"), None
)
_LINE_TAGS = re.compile(r"<br\s*/?>", re.IGNORECASE)
_TAG = re.compile(r"</?[A-Za-z][^<>]{0,80}>")
_BULLET = re.compile(r"^\s*(?:[-*•·▪◦]|\d+[.)、]|[①-⑳])\s+")
_SENTENCE_END_RE = re.compile(r'["”’）)\]]*[.!?。！？]["”’）)\]]*$')
# 常见论文/文章小标题开头：即使后面跟着较长的关键词列表，也应独立成段
_HEADING_PREFIX_RE = re.compile(
    r"^(?:abstract|key\s*words?|keywords|introduction|background|related\s+work|"
    r"method(?:ology|s)?|results?|discussion|conclusions?|references?|"
    r"acknowledg(?:e)?ments?|摘要|关键词|引言|背景|相关工作|方法|结果|讨论|结论|参考文献)\b",
    re.IGNORECASE,
)
_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")
_CJK_PUNCT = "。！？；：，、（）《》【】“”‘’…—"
_SPACE_AFTER_CJK_PUNCT = re.compile(r"(?<=[。！？；：，、])[ \t\u00a0\u3000]+")
_SPACE_BETWEEN_CJK = re.compile(
    r"(?<=[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af])"
    r"[ \t\u00a0\u3000]+"
    r"(?=[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af])"
)
_SPACE_RE = re.compile(r"[ \u00a0\u3000]+")
_MULTI_NEWLINE = re.compile(r"\n{3,}")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?。！？])\s+")


def _is_cjk_char(char: str) -> bool:
    return bool(char) and bool(_CJK_RE.match(char))


def _join_text(left: str, right: str) -> str:
    """按语言习惯连接两段文本（中日韩之间不加空格，标点前不加空格）。"""
    left = left.rstrip()
    right = right.lstrip()
    if not left:
        return right
    if not right:
        return left
    if right[0] in ",.!?;:%，。！？；：、)）]】":
        return left + right
    if _is_cjk_char(left[-1]) and _is_cjk_char(right[0]):
        return left + right
    return f"{left} {right}"


def _normalized_key(text: str) -> str:
    return _SPACE_RE.sub(" ", text).strip().casefold()


def _strip_markup(text: str) -> str:
    text = _LINE_TAGS.sub("\n", text)
    text = _TAG.sub("", text)
    return html.unescape(text)


def _trim_overlap(previous: str, current: str) -> str:
    """去掉当前行开头与上一行结尾重叠的片段（PDF 复制常见噪声）。"""
    prev = previous.strip()
    curr = current.strip()
    if not prev or not curr:
        return curr
    if _BULLET.match(curr):
        return curr

    prev_words = [token.casefold() for token in re.findall(r"[\w']+", prev)]
    curr_matches = list(re.finditer(r"[\w']+", curr))
    curr_words = [match.group(0).casefold() for match in curr_matches]
    max_k = min(len(prev_words), len(curr_words), 24)
    for k in range(max_k, 0, -1):
        overlap_words = " ".join(curr_words[:k])
        # 至少要有 6 个字符的实质重叠，避免误删常见虚词
        if len(overlap_words) < 6:
            continue
        if prev_words[-k:] == curr_words[:k]:
            cut = curr_matches[k - 1].end()
            return curr[cut:].lstrip(" ")

    # 无空格语言（中文等）按字符判断重叠
    if _CJK_RE.search(curr) and " " not in curr and " " not in prev:
        max_chars = min(len(prev), len(curr), 40)
        for k in range(max_chars, 3, -1):
            if prev.endswith(curr[:k]):
                return curr[k:]
    return curr


def _ends_sentence(line: str) -> bool:
    return bool(_SENTENCE_END_RE.search(line.strip()))


def _is_prefix_heading(line: str) -> bool:
    """常见小标题开头（ABSTRACT / Key words / 摘要 等）。需要调用方判断是否在段首。"""
    text = line.strip()
    if not text or _ends_sentence(text):
        return False
    prefix = _HEADING_PREFIX_RE.match(text)
    if not prefix:
        return False
    rest = text[prefix.end() :].strip()
    if not rest or rest[0] in ":：":
        return True
    return len(text) <= 48


def _is_colon_prefix_heading(line: str) -> bool:
    """「Key words:Unity;...」这类带冒号的标题，即使夹在段落中间也应独立成段。"""
    text = line.strip()
    if not text or _ends_sentence(text):
        return False
    prefix = _HEADING_PREFIX_RE.match(text)
    if not prefix:
        return False
    rest = text[prefix.end() :].strip()
    return bool(rest) and rest[0] in ":："


def _is_heading_line(line: str) -> bool:
    """标题样式：短、不以句末标点结尾，全大写或以冒号结尾。"""
    text = line.strip()
    if not text or _BULLET.match(text):
        return False
    if _ends_sentence(text):
        return False
    if len(text) > 48:
        return False
    if text.endswith((":", "：")):
        return True
    letters = [char for char in text if char.isalpha()]
    return bool(letters) and all(char.isupper() for char in letters)


def _reflow_lines(lines: list[str]) -> list[str]:
    """把 PDF/OCR 硬换行重排成自然段落（空行分隔段落，列表逐项保留）。

    没有空行分隔时，用「短行且以句末标点结束」推断段落边界（PDF 每段最后一行通常
    明显短于版心宽度）；同时把短的全大写行/冒号行识别为标题，避免标题与正文粘连。
    """
    has_blank = any(not line.strip() for line in lines)
    # 忽略首尾空行（复制文本常在末尾多一个换行），它们不代表段落分隔
    trimmed = list(lines)
    while trimmed and not trimmed[0].strip():
        trimmed.pop(0)
    while trimmed and not trimmed[-1].strip():
        trimmed.pop()
    has_blank = any(not line.strip() for line in trimmed)
    widths = [
        len(line)
        for line in trimmed
        if line.strip() and not _BULLET.match(line) and not _is_heading_line(line)
    ]
    widths.sort()
    full_width = widths[len(widths) // 2] if widths else 0

    paragraphs: list[str] = []
    current: list[str] = []

    def flush() -> None:
        nonlocal current
        if current:
            merged = current[0]
            for piece in current[1:]:
                merged = _join_text(merged, piece)
            if merged.strip():
                paragraphs.append(merged.strip())
        current = []

    def is_paragraph_end(line: str) -> bool:
        if not _ends_sentence(line):
            return False
        # 没有空行提示时，允许用绝对短行判断段落结尾；
        # 有空行提示时只认「明显短于版心宽度」的行，避免把对话/短句拆散。
        if not has_blank and len(line) <= 28:
            return True
        return full_width > 40 and len(line) <= full_width * 0.82

    for index, raw_line in enumerate(trimmed):
        line = raw_line.strip()
        if not line:
            flush()
            continue
        if _BULLET.match(line):
            flush()
            paragraphs.append(line)
            continue
        # 小标题只在段首识别（避免把正文中间恰好以 Results/Introduction 开头的一行拆开）；
        # 带冒号的 Key words:/关键词: 列表是强信号，任何时候都独立成段。
        if (
            _is_heading_line(line)
            or (not current and _is_prefix_heading(line))
            or _is_colon_prefix_heading(line)
        ):
            flush()
            paragraphs.append(line)
            continue
        current.append(line)
        # 即使 OCR 只识别出部分空行（常见：标题前有空行、段落之间没有），
        # 也要继续用「短行结尾」推断没有空行提示的段落边界。
        if is_paragraph_end(line):
            next_line = ""
            for follow in lines[index + 1 :]:
                if follow.strip():
                    next_line = follow.strip()
                    break
            if not next_line or not _BULLET.match(next_line):
                flush()
    flush()
    return paragraphs


def _dedupe_adjacent_sentences(paragraph: str) -> str:
    """去掉连续重复的整句（部分 PDF 复制会重复整句）。"""
    sentences = _SENTENCE_SPLIT.split(paragraph)
    if len(sentences) <= 1:
        return paragraph
    kept: list[str] = []
    previous_key = ""
    for sentence in sentences:
        key = _normalized_key(sentence)
        if key and key == previous_key:
            continue
        kept.append(sentence.strip())
        previous_key = key
    return " ".join(part for part in kept if part)


def prepare_source_text(text: str) -> str:
    """清理待翻译文本：去除标记/零宽字符、修复断词、去除重叠行、重排硬换行。"""
    if not text:
        return ""
    text = unicodedata.normalize("NFKC", text)
    text = text.translate(_ZERO_WIDTH)
    text = _strip_markup(text)
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    # 行末连字符断词：survival-\ngame -> survivalgame
    text = re.sub(r"(?<=[A-Za-z])-\s*\n\s*(?=[a-z])", "", text)

    raw_lines = [_SPACE_RE.sub(" ", line).strip() for line in text.split("\n")]
    lines: list[str] = []
    for line in raw_lines:
        if not line:
            lines.append("")
            continue
        if lines and lines[-1]:
            if _normalized_key(line) == _normalized_key(lines[-1]):
                continue  # 完全重复的相邻行
            line = _trim_overlap(lines[-1], line)
            if not line:
                continue
        lines.append(line)

    paragraphs = _reflow_lines(lines)
    cleaned = "\n\n".join(
        _dedupe_adjacent_sentences(paragraph) for paragraph in paragraphs
    )
    cleaned = _MULTI_NEWLINE.sub("\n\n", cleaned)
    return cleaned.strip()


def clean_translation(text: str) -> str:
    """清理译文：去 HTML 标记（如 MyMemory 返回的 <em>），保留引擎给出的换行/段落。"""
    if not text:
        return ""
    text = text.translate(_ZERO_WIDTH)
    text = _strip_markup(text)
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    lines = [_SPACE_RE.sub(" ", line).strip() for line in text.split("\n")]

    cleaned_lines: list[str] = []
    blank_pending = False
    for line in lines:
        if not line:
            if cleaned_lines and not blank_pending:
                cleaned_lines.append("")
                blank_pending = True
            continue
        cleaned_lines.append(line)
        blank_pending = False
    while cleaned_lines and cleaned_lines[-1] == "":
        cleaned_lines.pop()
    result = "\n".join(cleaned_lines).strip()
    # 中文排版：去掉句末标点后的多余空格与汉字之间的空格（不影响换行）
    result = _SPACE_AFTER_CJK_PUNCT.sub("", result)
    result = _SPACE_BETWEEN_CJK.sub("", result)
    return result
