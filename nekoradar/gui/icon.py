"""The app icon (web/icon.png, 512 px) in the sizes Windows needs.

At 32 px and below the full tile is too busy to read, so small sizes use a
tighter crop around the cat with a little more contrast.
"""
from __future__ import annotations

from pathlib import Path

SOURCE = Path(__file__).resolve().parent / "web" / "icon.png"
SIZES = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)


def make_icon(size: int = 256):
    from PIL import Image, ImageDraw, ImageEnhance

    src = Image.open(SOURCE).convert("RGBA")
    if size > 32:
        return src.resize((size, size), Image.LANCZOS)
    w = src.width
    inner = src.crop((round(w * 0.0835), round(w * 0.0835), round(w * 0.9165), round(w * 0.9165)))
    rgb = inner.resize((size, size), Image.LANCZOS).convert("RGB")
    rgb = ImageEnhance.Brightness(ImageEnhance.Contrast(rgb).enhance(1.25)).enhance(1.15)
    big = size * 4
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, big - 1, big - 1), radius=big * 0.22, fill=255)
    out = rgb.convert("RGBA")
    out.putalpha(mask.resize((size, size), Image.LANCZOS))
    return out


def write_ico(path: Path) -> Path:
    images = [make_icon(n) for n in SIZES]
    path.parent.mkdir(parents=True, exist_ok=True)
    images[-1].save(path, format="ICO", sizes=[(n, n) for n in SIZES], append_images=images[:-1])
    return path


if __name__ == "__main__":
    import sys
    print(write_ico(Path(sys.argv[1] if len(sys.argv) > 1 else "icon.ico")))
