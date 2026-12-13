# Build NekoRadar.exe (folder build in dist\NekoRadar) and a portable zip.
# Usage: powershell -ExecutionPolicy Bypass -File build.ps1 [-WithEpicAutoClaim]
#
# -WithEpicAutoClaim: bundle Playwright (requirements-epic.txt) so Epic giveaways can be claimed
#   fully automatically. Without it Playwright is left out even if the venv has it, and the app
#   offers only the semi-automatic Epic claim (notify + open the checkout page). Playwright's
#   Windows wheel carries its own Node.js driver. Measured with Playwright 1.65.3: the app folder
#   grows from about 40 MB to 154 MB (+114 MB) and the zip from 21.7 MB to 65.3 MB (+44 MB);
#   the installer grows by a similar amount as the zip. No browser is bundled either way; it uses the system Microsoft Edge.
param([switch]$WithEpicAutoClaim)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

# Needs Python 3.13 (py -3.13). Packages are pinned in requirements-build.txt.
if (-not (Test-Path ".venv\Scripts\python.exe")) {
    py -3.13 -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw "creating .venv failed (is Python 3.13 installed? py -3.13)" }
}
$py = ".\.venv\Scripts\python.exe"
# Every build, also with an existing .venv: bring its packages to the pinned versions, so a changed
# requirements file never builds (and tests) with old packages. Pins only, no --upgrade: pip
# installs exactly the listed versions and leaves them alone when they already match.
& $py -m pip install --disable-pip-version-check -r requirements-build.txt
if ($LASTEXITCODE -ne 0) { throw "installing requirements-build.txt failed" }
if ($WithEpicAutoClaim) {
    & $py -m pip install --disable-pip-version-check -r requirements-epic.txt
    if ($LASTEXITCODE -ne 0) { throw "installing requirements-epic.txt failed" }
    $epicArgs = @("--collect-all", "playwright")
} else {
    $epicArgs = @("--exclude-module", "playwright", "--exclude-module", "greenlet")
}

& $py -m unittest discover -s tests
if ($LASTEXITCODE -ne 0) { throw "tests failed" }

& $py -m nekoradar.gui.icon nekoradar\gui\web\icon.ico | Out-Null

& $py tools\version_info.py build\version_info.txt | Out-Null

& $py -m PyInstaller --noconfirm --clean --windowed --onedir --name NekoRadar `
    --icon nekoradar\gui\web\icon.ico `
    --version-file build\version_info.txt `
    --add-data "nekoradar\gui\web;nekoradar\gui\web" `
    --add-data "config.example.toml;." `
    --add-data "README.md;." `
    --hidden-import pystray._win32 `
    --collect-submodules nekoradar `
    @epicArgs `
    NekoRadar.pyw
if ($LASTEXITCODE -ne 0) { throw "pyinstaller failed" }

$licenseArgs = @("dist\NekoRadar\licenses")
if ($WithEpicAutoClaim) { $licenseArgs += "--with-epic" }
& $py tools\collect_licenses.py @licenseArgs
if ($LASTEXITCODE -ne 0) { throw "license collection failed" }

Copy-Item README.md, LICENSE dist\NekoRadar\

$version = (& $py -c "import nekoradar; print(nekoradar.__version__)").Trim()
$zip = "dist\NekoRadar-$version-win64.zip"
if (Test-Path $zip) { Remove-Item $zip }
Compress-Archive -Path dist\NekoRadar -DestinationPath $zip
# The installer (Inno Setup 7: winget install --id JRSoftware.InnoSetup.7 -e)
$iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 7\ISCC.exe", "$env:ProgramFiles\Inno Setup 7\ISCC.exe") |
    Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw "Inno Setup 7 not found (ISCC.exe)" }
& $iscc /Q "/DAppVersion=$version" installer.iss
if ($LASTEXITCODE -ne 0) { throw "installer build failed" }
# SHA256SUMS goes on the Release next to both files: the app's download-and-install refuses an
# installer without it, and tools\release_notes.py lists it in the notes. sha256sum format, LF.
$setup = "dist\NekoRadar-$version-setup.exe"
$sums = foreach ($f in @($setup, $zip)) {
    "{0}  {1}" -f (Get-FileHash -Algorithm SHA256 $f).Hash.ToLower(), (Split-Path $f -Leaf)
}
[IO.File]::WriteAllText((Join-Path $PSScriptRoot "dist\SHA256SUMS"), (($sums -join "`n") + "`n"))
Write-Output "built $setup, $zip and dist\SHA256SUMS"
