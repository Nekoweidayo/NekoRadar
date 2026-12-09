"""What changed in this version, read from README.md's 「更新紀錄」 so the notes are written once.

The README ships inside the program (build.ps1 bundles it), so the window shows the same
text as GitHub. Release notes from GitHub go through the same ``blocks`` parser.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .updates import version_tuple

_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_BULLET = re.compile(r"^\s*[-*+]\s+(.*)$")
_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")


def readme_candidates() -> list[Path]:
    out = []
    if getattr(sys, "frozen", False):
        if getattr(sys, "_MEIPASS", None):
            out.append(Path(sys._MEIPASS) / "README.md")
        out.append(Path(sys.executable).resolve().parent / "README.md")
    out.append(Path(__file__).resolve().parents[1] / "README.md")
    return out


def readme_text() -> str:
    for p in readme_candidates():
        try:
            return p.read_text(encoding="utf-8-sig")
        except OSError:
            continue
    return ""


def section(text: str, version: str) -> str:
    """The markdown under 「### <version>」, without the heading; "" when there is none."""
    version = version.strip().lstrip("vV")
    lines = text.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    inside = False
    for line in lines:
        m = _HEADING.match(line)
        if m and len(m.group(1)) <= 3:
            if inside:
                break
            inside = len(m.group(1)) == 3 and m.group(2).strip().lstrip("vV") == version
            continue
        if inside:
            out.append(line)
    return "\n".join(out).strip()


def _inline(s: str) -> str:
    s = _LINK.sub(r"\1", s)
    return s.replace("**", "").replace("`", "").strip()


def blocks(markdown: str) -> list[dict[str, Any]]:
    """Markdown → plain blocks the UI draws as text (never as HTML).

    {"type": "heading", "text"} for # headings and for a short line standing alone right above a
    list (README's 「新功能」「修正」), {"type": "list", "items": [...]}, {"type": "text", "text"}.
    A ``` code block stays as it is, up to the closing ```, as one text block.
    """
    out: list[dict[str, Any]] = []
    para: list[str] = []
    code: list[str] | None = None   # inside a ``` block

    def flush() -> None:
        if para:
            out.append({"type": "text", "text": "\n".join(para)})
            para.clear()

    for raw in (markdown or "").replace("\r\n", "\n").split("\n"):
        if code is not None:
            if raw.strip().startswith("```"):
                out.append({"type": "text", "text": "\n".join(code)})
                code = None
            else:
                code.append(raw)
            continue
        if raw.strip().startswith("```"):
            flush()
            code = []
            continue
        if not raw.strip():
            flush()
            continue
        if m := _HEADING.match(raw):
            flush()
            out.append({"type": "heading", "text": _inline(m.group(2))})
        elif m := _BULLET.match(raw):
            if _list_title(para):  # 「新功能」 alone right above its list is the list's title
                title = para.pop()
                out.append({"type": "heading", "text": title})
            flush()
            if not out or out[-1]["type"] != "list":
                out.append({"type": "list", "items": []})
            out[-1]["items"].append(_inline(m.group(1)))
        elif out and out[-1]["type"] == "list" and raw.startswith((" ", "\t")):
            out[-1]["items"][-1] += " " + _inline(raw)  # a wrapped list item
        else:
            para.append(_inline(raw))
    flush()
    if code:  # a ``` block never closed: keep what it had
        out.append({"type": "text", "text": "\n".join(code)})
    return out


FILES_HEADING = "檔案 SHA-256"   # tools/release_notes.py adds it to the Release notes; for GitHub only


def for_app(bl: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The blocks the windows show: without the 「檔案 SHA-256」 section (hashes mean nothing there)."""
    out, skip = [], False
    for b in bl:
        if b["type"] == "heading":
            skip = b["text"].strip() == FILES_HEADING
        if not skip:
            out.append(b)
    return out


def _list_title(para: list[str]) -> bool:
    """「新功能」 is a title; 「這次修好了下面幾件事。」 or a longer paragraph is just text."""
    return len(para) == 1 and len(para[0]) <= 20 and not para[0].endswith(("。", ".", "：", ":", "！", "!", "？", "?"))


def notes(version: str = __version__, text: str | None = None) -> list[dict[str, Any]]:
    return for_app(blocks(section(readme_text() if text is None else text, version)))


def should_show(ui: dict[str, Any], version: str = __version__) -> bool:
    """Open the notes by themselves once per version, after an update.

    A fresh install gets the 快速上手 guide instead. 0.1.0 never wrote seen_changelog,
    so seen_intro without it means the program was updated from 0.1.0.
    """
    seen = str(ui.get("seen_changelog") or "")
    if not seen:
        return bool(ui.get("seen_intro"))
    return version_tuple(seen) < version_tuple(version)
