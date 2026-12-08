# Build NekoDeals.exe (folder build in dist\NekoDeals) and a portable zip.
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

& $py -m nekodeals.gui.icon nekodeals\gui\web\icon.ico | Out-Null

& $py -m PyInstaller --noconfirm --clean --windowed --onedir --name NekoDeals `
    --icon nekodeals\gui\web\icon.ico `
    --add-data "nekodeals\gui\web;nekodeals\gui\web" `
    --add-data "config.example.toml;." `
    --hidden-import pystray._win32 `
    --collect-submodules nekodeals `
    NekoDeals.pyw
if ($LASTEXITCODE -ne 0) { throw "pyinstaller failed" }

& $py tools\collect_licenses.py dist\NekoDeals\licenses
if ($LASTEXITCODE -ne 0) { throw "license collection failed" }
Copy-Item README.md, LICENSE dist\NekoDeals\

$version = (& $py -c "import nekodeals; print(nekodeals.__version__)").Trim()
$zip = "dist\NekoDeals-$version-win64.zip"
if (Test-Path $zip) { Remove-Item $zip }
Compress-Archive -Path dist\NekoDeals -DestinationPath $zip
Write-Output "built dist\NekoDeals\NekoDeals.exe and $zip"
