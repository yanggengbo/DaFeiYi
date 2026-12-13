from __future__ import annotations

from app.core.hotkey import (
    MOD_ALT,
    MOD_CONTROL,
    MOD_SHIFT,
    format_hotkey,
    parse_hotkey,
)


def test_parse_common_hotkeys() -> None:
    assert parse_hotkey("Ctrl+Alt+S") == (MOD_CONTROL | MOD_ALT, 0x53)
    assert parse_hotkey("ctrl+shift+f2") == (MOD_CONTROL | MOD_SHIFT, 0x71)
    assert parse_hotkey("Alt+Space") == (MOD_ALT, 0x20)


def test_parse_invalid_hotkeys() -> None:
    assert parse_hotkey("") is None
    assert parse_hotkey("S") is None  # 没有修饰键
    assert parse_hotkey("Ctrl+Alt") is None  # 没有主键
    assert parse_hotkey("Ctrl+Alt+Unknown") is None
    assert parse_hotkey("Ctrl+A+B") is None  # 多个主键


def test_format_hotkey_roundtrip() -> None:
    assert format_hotkey("ctrl+alt+s") == "Ctrl+Alt+S"
    assert format_hotkey(parse_and_format("Ctrl+Shift+F1")) == "Ctrl+Shift+F1"


def parse_and_format(spec: str) -> str:
    parsed = parse_hotkey(spec)
    assert parsed is not None
    mods, vk = parsed
    names = []
    if mods & MOD_CONTROL:
        names.append("Ctrl")
    if mods & MOD_ALT:
        names.append("Alt")
    if mods & MOD_SHIFT:
        names.append("Shift")
    return "+".join(names + [format_hotkey(spec).split("+")[-1]])
