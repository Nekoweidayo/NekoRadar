"""The window's own background picture (設定 → 外觀 → 背景 → 自訂圖片).

The picked file is never shown as it is: it is checked (size, format, pixel count), decoded, shrunk
to at most MAX_SIDE pixels and saved again as a plain JPEG in the user's NekoRadar folder. So the
window only ever loads a small, known-good file (a few hundred KB, at most about 8 MB once decoded),
whatever was picked; a file that cannot be read never replaces the one in use. The window gets it
from the data server (gui/dataserver.py, route "background") and falls back to the starry default
when that answers with nothing (no picture, or a damaged one).
"""
from __future__ import annotations

import io
from pathlib import Path

from .. import paths

FILE_NAME = "background.jpg"
MAX_INPUT = 20 * 1024 * 1024        # bytes of the picked file
MAX_PIXELS = 60_000_000             # width x height of the picked picture (a 10000 x 6000 photo)
MIN_SIDE = 16
MAX_SIDE = 1920                     # the saved picture's longer side
MAX_STORED = 8 * 1024 * 1024        # a saved file bigger than this was not made here: not served
FORMATS = {"JPEG": "JPG", "MPO": "JPG", "PNG": "PNG", "WEBP": "WebP", "BMP": "BMP"}   # MPO: a camera's JPEG
DIALOG_TYPES = ("圖片 (*.jpg;*.jpeg;*.png;*.webp;*.bmp)",)
JPEG_MAGIC = b"\xff\xd8\xff"


class BackgroundError(ValueError):
    """Why a picked file cannot be the background; the message is shown to the user as it is."""


def path(home: Path) -> Path:
    return Path(home) / FILE_NAME


def install(src: Path, home: Path) -> None:
    """Check src, shrink it and save it as the background. Raises BackgroundError (the old picture,
    if any, is left as it was)."""
    from PIL import Image, ImageOps

    src = Path(src)
    try:
        size = src.stat().st_size
    except OSError as e:
        raise BackgroundError("讀不到這個檔案。") from e
    if size > MAX_INPUT:
        raise BackgroundError(f"圖片太大了（{size / 1024 / 1024:.0f} MB），請選 {MAX_INPUT // 1024 // 1024} MB 以內的。")
    if size == 0:
        raise BackgroundError("這個檔案是空的。")
    names = "、".join(dict.fromkeys(FORMATS.values()))
    try:
        with Image.open(src) as im:
            if im.format not in FORMATS:
                raise BackgroundError(f"只能用 {names} 圖片。")
            w, h = im.size
            if w * h > MAX_PIXELS:
                raise BackgroundError(f"圖片的像素太多了（{w} × {h}），請選小一點的。")
            if min(w, h) < MIN_SIDE:
                raise BackgroundError("圖片太小了，當背景會糊成一片。")
            im.draft("RGB", (MAX_SIDE, MAX_SIDE))   # JPEG: decode at a smaller size straight away
            out = ImageOps.exif_transpose(im)       # a phone photo stands the way it was taken
            out.thumbnail((MAX_SIDE, MAX_SIDE))
            if out.mode in ("RGBA", "LA", "P", "PA"):  # see-through parts: on black, as the dark theme
                out = out.convert("RGBA")
                flat = Image.new("RGB", out.size, (0, 0, 0))
                flat.paste(out, mask=out.getchannel("A"))
                out = flat
            elif out.mode in ("I;16", "I;16B", "I;16L", "I"):   # 16-bit greyscale: scale to 8 bits first
                out = out.convert("I").point(lambda v: v * (1 / 256)).convert("L").convert("RGB")
            elif out.mode != "RGB":
                out = out.convert("RGB")
            buf = io.BytesIO()
            out.save(buf, "JPEG", quality=85, optimize=True, progressive=True)
    except BackgroundError:
        raise
    except Exception as e:  # any decoder failure: a damaged or disguised file
        raise BackgroundError(f"這個檔案不是能用的圖片（可能已損壞）。請選 {names} 圖片。") from e
    paths.write_atomic(path(home), buf.getvalue())


def read(home: Path) -> bytes | None:
    """The saved picture's bytes, or None when there is none or it is not one this module made
    (wrong size or not a JPEG): the window then shows the default background."""
    p = path(home)
    try:
        if p.stat().st_size > MAX_STORED:
            return None
        data = p.read_bytes()
    except OSError:
        return None
    return data if data.startswith(JPEG_MAGIC) else None


def remove(home: Path) -> None:
    try:
        path(home).unlink()
    except FileNotFoundError:
        pass
