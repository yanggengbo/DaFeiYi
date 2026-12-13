"""开发诊断：检查 OCR 原文的段落/换行是否被 textproc 正确保留。

用法：.venv\\Scripts\\python.exe scripts\\diag_ocr_layout.py <图片路径> [左/上/宽/高裁剪]
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402

from app.core import ocr, textproc  # noqa: E402


def main() -> int:
    if len(sys.argv) < 2:
        print("用法: diag_ocr_layout.py <图片> [x y w h]")
        return 2
    path = Path(sys.argv[1])
    image = Image.open(path).convert("RGB")
    if len(sys.argv) >= 6:
        x, y, w, h = (int(v) for v in sys.argv[2:6])
        image = image.crop((x, y, x + w, y + h))
    print(f"IMAGE {image.size[0]}x{image.size[1]}")

    engine = ocr.OCREngine()
    raw = engine.recognize(image)
    print("\n===== RAW OCR =====")
    for index, line in enumerate(raw.split("\n"), 1):
        print(f"{index:02d} [{len(line):3d}] {line!r}")

    prepared = textproc.prepare_source_text(raw)
    print("\n===== PREPARED =====")
    for index, para in enumerate(prepared.split("\n\n"), 1):
        print(f"--- 段落 {index} ({len(para)} 字符) ---")
        print(para)

    print("\n===== STATS =====")
    print("raw_chars=", len(raw), "prepared_chars=", len(prepared))
    print("raw_newlines=", raw.count("\n"), "prepared_paragraphs=", len(prepared.split("\n\n")))
    engine.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
