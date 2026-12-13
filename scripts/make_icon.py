"""将项目现有的透明 icon.png 封装成多尺寸 Windows ICO，保留 PNG 原件。"""
from __future__ import annotations

from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps

RESOURCES = Path(__file__).resolve().parents[1] / "app" / "resources"
SIZES = (16, 20, 24, 28, 32, 36, 40, 48, 56, 64, 72, 80, 96, 128, 256)


def main() -> None:
    source = RESOURCES / "icon.png"
    target = RESOURCES / "icon.ico"
    sizes = [(size, size) for size in SIZES]
    with Image.open(source) as artwork:
        side = max(artwork.size)
        if side < max(SIZES):
            raise ValueError("icon.png 的长边至少需要 256 像素")
        # ICO 的每一档均为正方形。短边只补透明留白，避免头像变形或被裁剪。
        square = ImageOps.pad(artwork.convert("RGBA"), (side, side), color=(0, 0, 0, 0))
        data = BytesIO()
        square.save(data, format="ICO", sizes=sizes)

    data.seek(0)
    with Image.open(data) as package:
        if package.info["sizes"] != set(sizes):
            raise ValueError("ICO 尺寸不完整")
    target.write_bytes(data.getvalue())
    print(f"Created {target.name} ({len(sizes)} sizes)")


if __name__ == "__main__":
    main()
