; NekoRadar installer (Inno Setup 7). Built by build.ps1:
;   ISCC /DAppVersion=0.1.1 installer.iss  ->  dist\NekoRadar-0.1.1-setup.exe
; Installs for the current user only (no administrator rights needed).

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{6F3C2A51-8E4D-4B7A-9C1E-5D2B7A9F4E30}
AppName=NekoRadar
AppVersion={#AppVersion}
AppVerName=NekoRadar {#AppVersion}
AppPublisher=Nekoweidayo
AppPublisherURL=https://github.com/Nekoweidayo/NekoRadar
AppSupportURL=https://github.com/Nekoweidayo/NekoRadar/issues
AppUpdatesURL=https://github.com/Nekoweidayo/NekoRadar/releases/latest
AppCopyright=Copyright (C) 2026 Nekoweidayo
VersionInfoVersion={#AppVersion}
PrivilegesRequired=lowest
DefaultDirName={autopf}\NekoRadar
DisableDirPage=no
DisableProgramGroupPage=yes
UsePreviousAppDir=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=dist
OutputBaseFilename=NekoRadar-{#AppVersion}-setup
SetupIconFile=nekoradar\gui\web\icon.ico
UninstallDisplayIcon={app}\NekoRadar.exe
UninstallDisplayName=NekoRadar
LicenseFile=LICENSE
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=force

[Languages]
Name: "zh_tw"; MessagesFile: "compiler:Languages\ChineseTraditional.isl"

[Tasks]
Name: "desktopicon"; Description: "建立桌面捷徑"; GroupDescription: "其他選項："

[Files]
Source: "dist\NekoRadar\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
; old builds: files that newer versions no longer ship
Type: filesandordirs; Name: "{app}\_internal"
Type: files; Name: "{app}\Uninstall.exe"

[Icons]
Name: "{autoprograms}\NekoRadar"; Filename: "{app}\NekoRadar.exe"
Name: "{autodesktop}\NekoRadar"; Filename: "{app}\NekoRadar.exe"; Tasks: desktopicon

[Run]
; normal install (also over an existing one): 「啟動 NekoRadar」 box on the last page, ticked
Filename: "{app}\NekoRadar.exe"; Description: "啟動 NekoRadar"; Flags: nowait postinstall skipifsilent runasoriginaluser
; /SILENT or /VERYSILENT (下載並安裝 in nekoradar/selfupdate.py, or by hand): no last page, so open
; NekoRadar here; /NOLAUNCH=1 leaves it closed. runasoriginaluser: never as administrator
Filename: "{app}\NekoRadar.exe"; Flags: nowait runasoriginaluser; Check: LaunchAfterSilentInstall

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/f /im NekoRadar.exe"; Flags: runhidden; RunOnceId: "StopApp"

[Code]
procedure StopApp();
var
  Code: Integer;
begin
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/f /im NekoRadar.exe', '', SW_HIDE, ewWaitUntilTerminated, Code);
end;

function RelaunchAfterUpdate(): Boolean;
begin
  Result := WizardSilent() and (ExpandConstant('{param:RELAUNCH|0}') = '1');
end;

function LaunchAfterSilentInstall(): Boolean;
begin
  Result := WizardSilent() and (ExpandConstant('{param:NOLAUNCH|0}') <> '1');
end;

procedure WaitForApp();
var
  I: Integer;
begin
  { 下載並安裝: NekoRadar started this setup and is closing itself; give it up to 20 seconds
    to save and let go of its single-instance mutex (nekoradar/gui/app.py) before taskkill }
  for I := 1 to 40 do
  begin
    if not CheckForMutexes('Local\NekoRadar.SingleInstance') then
      Exit;
    Sleep(500);
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  if RelaunchAfterUpdate() then
    WaitForApp();
  StopApp();  { NekoRadar keeps running in the tray: close it before replacing its files }
  Result := '';
end;

{ 下載並安裝: if this silent update stops before the files are in place (cancelled, blocked, failed),
  NekoRadar has already closed itself, so open the old version again and let it say so. }
var
  InstallStarted: Boolean;  { from ssInstall on, [InstallDelete] has removed the old _internal folder }
  InstallDone: Boolean;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssInstall then
    InstallStarted := True;
  if (CurStep = ssPostInstall) or (CurStep = ssDone) then
    InstallDone := True;
end;

function InstalledExe(): String;
var
  Dir: String;
begin
  Result := '';
  try
    Dir := ExpandConstant('{app}');
  except
    Dir := '';  { setup stopped before it knew where NekoRadar is: ask the previous install }
  end;
  if (Dir = '') and not RegQueryStringValue(HKEY_CURRENT_USER,
      'Software\Microsoft\Windows\CurrentVersion\Uninstall\{6F3C2A51-8E4D-4B7A-9C1E-5D2B7A9F4E30}_is1', 'InstallLocation', Dir) then
    Exit;
  Dir := AddBackslash(Dir);
  if FileExists(Dir + 'NekoRadar.exe') and DirExists(Dir + '_internal') then
    Result := Dir + 'NekoRadar.exe';
end;

procedure DeinitializeSetup();
var
  Exe: String;
  Code: Integer;
begin
  if InstallDone or not RelaunchAfterUpdate() then
    Exit;
  { stopped halfway through copying: the old files are partly gone, opening them would only show a
    Python error. Leave it closed; running the installer again (or 前往下載) repairs it. }
  if InstallStarted then
    Exit;
  Exe := InstalledExe();
  if Exe <> '' then
    Exec(Exe, '--update-failed', '', SW_SHOWNORMAL, ewNoWait, Code);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Data: String;
  Owner: String;
begin
  if CurUninstallStep = usUninstall then
  begin
    { "start with Windows" is written by the app itself }
    RegDeleteValue(HKEY_CURRENT_USER, 'Software\Microsoft\Windows\CurrentVersion\Run', 'NekoRadar');
    RegDeleteValue(HKEY_CURRENT_USER, 'Software\Microsoft\Windows\CurrentVersion\Run', 'NekoDeals');
    { the nekoradar: link type behind a notification's 「我已經有了」 button, also written by the app }
    { only when NekoRadar wrote it (nekoradar/protocol.py marks it); another program's key stays }
    if (RegQueryStringValue(HKEY_CURRENT_USER, 'Software\Classes\nekoradar', 'NekoRadar.Owner', Owner) and (Owner = 'NekoRadar'))
       or (RegQueryStringValue(HKEY_CURRENT_USER, 'Software\Classes\nekoradar', '', Owner) and (Owner = 'URL:NekoRadar')) then
      RegDeleteKeyIncludingSubkeys(HKEY_CURRENT_USER, 'Software\Classes\nekoradar');
  end;
  if CurUninstallStep = usPostUninstall then
  begin
    Data := ExpandConstant('{userappdata}\NekoRadar');
    if DirExists(Data) and not UninstallSilent() then
      if MsgBox('要一起刪除你的設定和資料嗎？' + #13#10#13#10 +
                '包含提醒規則、通知方式、價格紀錄和 Steam 登入。' + #13#10 +
                '選「否」會保留，之後重新安裝可以繼續使用。' + #13#10#13#10 + '位置：' + Data,
                mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(Data, True, True, True);
  end;
end;
