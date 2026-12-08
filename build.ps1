# Build NekoRadar.exe (folder build in dist\NekoRadar) and a portable zip.
# Usage: powershell -ExecutionPolicy Bypass -File build.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

# Needs Python 3.13 (py -3.13). Packages are pinned in requirements-build.txt.
if (-not (Test-Path ".venv\Scripts\python.exe")) {
    py -3.13 -m venv .venv
    .\.venv\Scripts\python -m pip install -r requirements-build.txt
}
$py = ".\.venv\Scripts\python.exe"

& $py -m unittest discover -s tests
if ($LASTEXITCODE -ne 0) { throw "tests failed" }

& $py -m nekoradar.gui.icon nekoradar\gui\web\icon.ico | Out-Null

& $py tools\version_info.py build\version_info.txt | Out-Null

& $py -m PyInstaller --noconfirm --clean --windowed --onedir --name NekoRadar `
    --icon nekoradar\gui\web\icon.ico `
    --version-file build\version_info.txt `
    --add-data "nekoradar\gui\web;nekoradar\gui\web" `
    --add-data "config.example.toml;." `
    --hidden-import pystray._win32 `
    --collect-submodules nekoradar `
    NekoRadar.pyw
if ($LASTEXITCODE -ne 0) { throw "pyinstaller failed" }

& $py tools\collect_licenses.py dist\NekoRadar\licenses
if ($LASTEXITCODE -ne 0) { throw "license collection failed" }

# Uninstall.exe: a small one-file exe (standard library only) next to NekoRadar.exe
& $py -m PyInstaller --noconfirm --windowed --onefile --name Uninstall `
    --icon "$PSScriptRoot\nekoradar\gui\web\icon.ico" `
    --version-file "$PSScriptRoot\build\version_info.txt" `
    --distpath build\uninstall --workpath build\uninstall-work --specpath build `
    nekoradar\uninstall.py
if ($LASTEXITCODE -ne 0) { throw "uninstaller build failed" }

Copy-Item README.md, LICENSE, build\uninstall\Uninstall.exe dist\NekoRadar\

$version = (& $py -c "import nekoradar; print(nekoradar.__version__)").Trim()
$zip = "dist\NekoRadar-$version-win64.zip"
if (Test-Path $zip) { Remove-Item $zip }
Compress-Archive -Path dist\NekoRadar -DestinationPath $zip
Write-Output "built dist\NekoRadar\NekoRadar.exe and $zip"
