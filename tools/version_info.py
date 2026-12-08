"""Write the Windows version resource for NekoRadar.exe (File > Properties > Details)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import nekoradar  # noqa: E402

v = tuple(int(n) for n in nekoradar.__version__.split(".")[:3]) + (0,)
text = f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={v}, prodvers={v}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040404b0', [
      StringStruct('CompanyName', '{nekoradar.AUTHOR}'),
      StringStruct('FileDescription', 'NekoRadar'),
      StringStruct('FileVersion', '{nekoradar.__version__}'),
      StringStruct('InternalName', 'NekoRadar'),
      StringStruct('LegalCopyright', 'Copyright (C) {nekoradar.YEAR} {nekoradar.AUTHOR}. GPL-3.0'),
      StringStruct('OriginalFilename', 'NekoRadar.exe'),
      StringStruct('ProductName', 'NekoRadar'),
      StringStruct('ProductVersion', '{nekoradar.__version__}')])]),
    VarFileInfo([VarStruct('Translation', [0x0404, 1200])])
  ]
)
"""
out = Path(sys.argv[1] if len(sys.argv) > 1 else "build/version_info.txt")
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(text, encoding="utf-8")
print(out)
