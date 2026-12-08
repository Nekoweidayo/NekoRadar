"""The app icon, drawn with Pillow so no binary asset has to be shipped."""
from __future__ import annotations

from pathlib import Path


def make_icon(size: int = 256):
    from PIL import Image, ImageDraw

    s = size * 4  # supersample, then shrink for smooth edges
    grad = Image.new("RGBA", (s, s))
    top, bottom = (124, 92, 255), (255, 92, 170)
    px = grad.load()
    for y in range(s):
        for x in range(s):
            t = (x + y) / (2 * s)
            px[x, y] = tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)) + (255,)
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, s - 1, s - 1), radius=int(s * 0.23), fill=255)
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    img.paste(grad, (0, 0), mask)

    d = ImageDraw.Draw(img)
    w = (255, 255, 255, 255)
    # price tag body with cat ears
    body = (s * 0.20, s * 0.30, s * 0.80, s * 0.80)
    d.rounded_rectangle(body, radius=int(s * 0.12), fill=w)
    d.polygon([(s * 0.24, s * 0.40), (s * 0.30, s * 0.16), (s * 0.46, s * 0.32)], fill=w)
    d.polygon([(s * 0.76, s * 0.40), (s * 0.70, s * 0.16), (s * 0.54, s * 0.32)], fill=w)
    # percent sign in the accent colour
    ink = (124, 92, 255, 255)
    r = s * 0.065
    for cx, cy in ((s * 0.38, s * 0.47), (s * 0.62, s * 0.67)):
        d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=ink, width=int(s * 0.035))
    d.line((s * 0.64, s * 0.42, s * 0.36, s * 0.72), fill=ink, width=int(s * 0.045))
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
