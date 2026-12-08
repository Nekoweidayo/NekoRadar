"""Is there a newer NekoRadar on GitHub? Reads the latest release, nothing else."""
from __future__ import annotations

import re
import time
from typing import Any

from . import REPO, __version__
from .net import Http, HttpError

LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES = f"https://github.com/{REPO}/releases"
_cache: dict[str, Any] = {}


def version_tuple(v: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", v.split("-")[0].split("+")[0])
    return tuple(int(n) for n in nums[:3]) or (0,)


def check(http: Http | None = None, force: bool = False, now: float | None = None) -> dict[str, Any]:
    """{"current", "latest", "newer", "url", "notes", "checked"}; latest is "" when nothing is released yet."""
    now = time.time() if now is None else now
    if not force and _cache and now - _cache["checked"] < 12 * 3600:
        return dict(_cache)
    http = http or Http(min_interval=0, retries=1)
    try:
        data = http.get_json(LATEST, headers={"Accept": "application/vnd.github+json"})
    except HttpError as e:
        if e.status != 404:  # 404 = no release published yet
            raise
        data = {}
    tag = str(data.get("tag_name") or "")
    _cache.clear()
    _cache.update(current=__version__, latest=tag.lstrip("vV"),
                  newer=bool(tag) and version_tuple(tag) > version_tuple(__version__),
                  url=data.get("html_url") or RELEASES, notes=str(data.get("body") or "")[:2000],
                  checked=now)
    return dict(_cache)
