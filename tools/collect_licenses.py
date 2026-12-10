"""Copy the license texts of everything bundled into NekoRadar.exe into <dest>.

Usage: python tools/collect_licenses.py dist/NekoRadar/licenses [--with-epic]
--with-epic: the build bundles the optional Epic auto-claim packages (build.ps1 -WithEpicAutoClaim).
"""
from __future__ import annotations

import shutil
import sys
from importlib.metadata import distribution
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUNDLED = ["pywebview", "pystray", "pillow", "bottle", "proxy_tools", "pythonnet", "clr_loader",
           "cffi", "pycparser", "six", "typing_extensions", "pyinstaller"]  # pyinstaller: its bootloader
EPIC = ["playwright", "greenlet"]  # requirements-epic.txt
MARKERS = ("LICENSE", "LICENCE", "COPYING", "NOTICE", "AUTHORS")


def main(dest: Path, with_epic: bool = False) -> None:
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    lines = ["NekoRadar is free software under the GNU General Public License v3.0 (see NekoRadar-LICENSE.txt).",
             "", "It bundles the following third-party software, each under its own license:", ""]
    shutil.copy(ROOT / "LICENSE", dest / "NekoRadar-LICENSE.txt")

    py_license = Path(sys.base_prefix) / "LICENSE.txt"
    if py_license.exists():
        shutil.copy(py_license, dest / "Python-LICENSE.txt")
    lines.append(f"- Python {sys.version.split()[0]}: PSF License (Python-LICENSE.txt)")

    for name in BUNDLED + (EPIC if with_epic else []):
        d = distribution(name)
        meta = d.metadata
        lic = meta.get("License-Expression") or (meta.get("License") or "").splitlines()[0:1]
        lic = lic if isinstance(lic, str) else (lic[0] if lic else "see files")
        copied = []
        for f in d.files or []:
            if any(m in f.name.upper() for m in MARKERS) and ".dist-info" in str(f):
                target = dest / f"{meta['Name']}-{f.name}"
                shutil.copy(f.locate(), target)
                copied.append(target.name)
        url = meta.get("Home-page") or next((u.split(", ", 1)[-1] for u in meta.get_all("Project-URL") or []), "")
        lines.append(f"- {meta['Name']} {meta['Version']}: {lic[:80]} {url}".rstrip()
                     + (f" ({', '.join(copied)})" if copied else ""))
        if not copied:
            lines.append("  (the package ships no license file; see its project page)")

    if with_epic:  # Playwright's driver ships Node.js and its own third-party notices
        import playwright
        drv = Path(playwright.__file__).parent / "driver"
        for src, name in ((drv / "LICENSE", "Playwright-driver-Node.js-LICENSE.txt"),
                          (drv / "package" / "ThirdPartyNotices.txt", "Playwright-ThirdPartyNotices.txt")):
            if src.exists():
                shutil.copy(src, dest / name)
                lines.append(f"  ({name})")
    lines += ["- Microsoft Edge WebView2 SDK (Microsoft.Web.WebView2.Core.dll, Microsoft.Web.WebView2.WinForms.dll,",
              "  shipped with pywebview): Microsoft WebView2 SDK license, https://www.nuget.org/packages/Microsoft.Web.WebView2/License",
              "", "Source code: available on the project page this program was downloaded from (see README.md)."]
    (dest / "THIRD-PARTY-NOTICES.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"licenses -> {dest}")


if __name__ == "__main__":
    main(Path(sys.argv[1]), "--with-epic" in sys.argv[2:])
