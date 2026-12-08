"""The app icon, drawn with Pillow so no binary asset has to be shipped."""
from __future__ import annotations

from pathlib import Path


def make_icon(size: int = 256):
    """Flat orange tile with a white price tag that has cat ears."""
    from PIL import Image, ImageDraw

    s = size * 4  # supersample, then shrink for smooth edges
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    bg = (232, 108, 44, 255)
    d.rounded_rectangle((0, 0, s - 1, s - 1), radius=int(s * 0.22), fill=bg)
    w = (255, 255, 255, 255)
    d.rounded_rectangle((s * 0.20, s * 0.34, s * 0.80, s * 0.80), radius=int(s * 0.10), fill=w)
    d.polygon([(s * 0.22, s * 0.46), (s * 0.27, s * 0.17), (s * 0.47, s * 0.35)], fill=w)
    d.polygon([(s * 0.78, s * 0.46), (s * 0.73, s * 0.17), (s * 0.53, s * 0.35)], fill=w)
    r = s * 0.055  # eyes
    for cx in (s * 0.39, s * 0.61):
        d.ellipse((cx - r, s * 0.55 - r, cx + r, s * 0.55 + r), fill=bg)
    return img.resize((size, size), Image.LANCZOS)


def write_ico(path: Path) -> Path:
    img = make_icon(256)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    return path


if __name__ == "__main__":
    import sys
    out = write_ico(Path(sys.argv[1] if len(sys.argv) > 1 else "icon.ico"))
    make_icon(256).save(out.with_suffix(".png"))
    print(out)
