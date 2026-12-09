"""The GitHub Release notes for a version: README.md's 「### <version>」 section plus the files' SHA-256.

usage: python tools/release_notes.py <version> [SHA256SUMS]  →  prints the notes to paste into the Release.
SHA256SUMS defaults to dist\SHA256SUMS, which build.ps1 writes; it is read with the same parser the
app's 下載並安裝 uses (selfupdate.parse_sums), so a file the notes accept is one the app accepts.

0.1.0 shows the notes as plain text in a 260px box and cuts them at 2000 characters, so the
README section keeps short items with a blank line between them (tests/test_changelog.py checks it).
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from nekoradar import changelog, selfupdate  # noqa: E402


def body(version: str, readme: str, sums: str) -> str:
    notes = changelog.section(readme, version)
    # the hash on its own line: 0.1.0's box is too narrow for a name and 64 hex digits side by side
    files = "\n\n".join(f"- {name}\n  {digest}" for name, digest in selfupdate.parse_sums(sums).items())
    return f"{notes}\n\n{changelog.FILES_HEADING}\n{files}\n" if files else f"{notes}\n"


def main(argv: list[str]) -> int:
    version = argv[0]
    sums_path = argv[1] if len(argv) > 1 else ROOT / "dist" / "SHA256SUMS"
    text = body(version, (ROOT / "README.md").read_text(encoding="utf-8"), Path(sums_path).read_text(encoding="utf-8"))
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
