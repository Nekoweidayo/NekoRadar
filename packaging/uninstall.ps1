# Uninstall NekoRadar: close it, remove the start-up entry, optionally the settings
# and data, then delete the program folder. Started by Uninstall.cmd.
$ErrorActionPreference = 'SilentlyContinue'
$Host.UI.RawUI.WindowTitle = '解除安裝 NekoRadar'
$app = Split-Path -Parent $PSScriptRoot          # the folder that holds NekoRadar.exe
$exe = Join-Path $app 'NekoRadar.exe'
$data = Join-Path $env:APPDATA 'NekoRadar'
$run = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
Set-Location $env:TEMP

function Finish($text) {
    if ($text) { Write-Host "  $text" }
    Write-Host ''
    [void](Read-Host '  按 Enter 關閉')
    exit
}

Write-Host ''
Write-Host '  這會從這台電腦移除 NekoRadar。'
Write-Host "  程式位置：$app"
Write-Host ''
if ((Read-Host '  確定要解除安裝嗎？(Y/N)') -notmatch '^\s*[Yy]') { Finish '已取消，沒有做任何變更。' }
if (-not (Test-Path $exe)) { Finish '這個資料夾裡找不到 NekoRadar.exe，沒有做任何變更。' }

Write-Host ''
Write-Host '  關閉 NekoRadar...'
Get-Process NekoRadar | Where-Object { $_.Path -and $_.Path -like "$app\*" } | Stop-Process -Force
Start-Sleep -Milliseconds 800

Write-Host '  移除開機自動執行...'
foreach ($name in 'NekoRadar', 'NekoDeals') {
    $value = (Get-ItemProperty -Path $run -Name $name).$name
    if ($value -and ($name -eq 'NekoDeals' -or $value -like "*$app*")) { Remove-ItemProperty -Path $run -Name $name }
}

if (Test-Path $data) {
    Write-Host ''
    Write-Host '  你的設定和資料（提醒規則、通知方式、價格紀錄、Steam 登入）在：'
    Write-Host "  $data"
    if ((Read-Host '  要一起刪除嗎？選 N 會保留，之後重新安裝可以繼續使用。(Y/N)') -match '^\s*[Yy]') {
        Remove-Item -LiteralPath $data -Recurse -Force
        if (Test-Path $data) { Write-Host '  有些檔案刪不掉，請之後手動刪除上面的資料夾。' } else { Write-Host '  已刪除設定和資料。' }
    } else {
        Write-Host '  保留設定和資料。'
    }
}

Write-Host ''
Write-Host '  NekoRadar 已解除安裝。關閉這個視窗後，程式資料夾會被刪除。'
Write-Host ''
[void](Read-Host '  按 Enter 關閉')
Start-Process -FilePath cmd.exe -WindowStyle Hidden -WorkingDirectory $env:TEMP `
    -ArgumentList "/c timeout /t 2 /nobreak >nul & rmdir /s /q `"$app`""
