#define MyAppName "TGDisk"
#define MyAppVersion "1.0.0"
#define MyAppPublisher "TGDisk"
#define MyAppExeName "TGDisk.exe"
#define MyAppId "{{7C1D3A52-6B7E-4F0B-9D24-3F6A8E1C5B90}"

[Setup]
AppId={#MyAppId}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=output
OutputBaseFilename=TGDisk-Setup
SetupIconFile=..\assets\tgdisk.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ShowLanguageDialog=no
CloseApplications=yes
RestartApplications=no
VersionInfoVersion=1.0.0.0
VersionInfoProductName={#MyAppName}
VersionInfoDescription=TGDisk — виртуальный диск 1 ПБ в Telegram

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"

[Tasks]
Name: "desktopicon"; Description: "Создать ярлык на рабочем столе"; GroupDescription: "Ярлыки:"; Flags: unchecked
Name: "autostart"; Description: "Запускать TGDisk при входе в Windows"; GroupDescription: "Автозапуск:"; Flags: checkedonce

[Files]
Source: "staging\TGDisk.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "staging\bin\tgdisk.exe"; DestDir: "{app}\bin"; Flags: ignoreversion
Source: "staging\tools\passthrough\tgdisk-fs.exe"; DestDir: "{app}\tools\passthrough"; Flags: ignoreversion
Source: "staging\tools\passthrough\winfsp-x64.dll"; DestDir: "{app}\tools\passthrough"; Flags: ignoreversion
Source: "prereq\winfsp-2.1.25156.msi"; DestDir: "{tmp}"; Flags: deleteafterinstall; Check: not IsWinFspInstalled
Source: "..\README.md"; DestDir: "{app}"; DestName: "README.md"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion skipifsourcedoesntexist

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"
Name: "{group}\Удалить {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{userdesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Environment"; ValueType: expandsz; ValueName: "Path"; ValueData: "{olddata};{app}\bin"; Check: NeedsAddPath('{app}\bin')

[Run]
Filename: "{tmp}\winfsp-2.1.25156.msi"; Parameters: "/qn /norestart"; StatusMsg: "Установка драйвера WinFsp…"; Flags: waituntilterminated; Check: not IsWinFspInstalled
Filename: "{app}\{#MyAppExeName}"; Description: "Запустить {#MyAppName}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/F /IM TGDisk.exe"; Flags: runhidden; RunOnceId: "KillTGDisk"
Filename: "{sys}\taskkill.exe"; Parameters: "/F /IM tgdisk-fs.exe"; Flags: runhidden; RunOnceId: "KillFs"

[Code]
function IsWinFspInstalled(): Boolean;
begin
  Result :=
    FileExists(ExpandConstant('{commonpf32}\WinFsp\bin\winfsp-x64.dll')) or
    RegKeyExists(HKLM, 'SOFTWARE\WOW6432Node\WinFsp') or
    RegKeyExists(HKLM, 'SOFTWARE\WinFsp');
end;

function NeedsAddPath(Param: string): Boolean;
var
  OrigPath: string;
begin
  if not RegQueryStringValue(HKCU, 'Environment', 'Path', OrigPath) then
  begin
    Result := True;
    exit;
  end;
  Result := Pos(';' + Uppercase(Param) + ';', ';' + Uppercase(OrigPath) + ';') = 0;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
begin
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM TGDisk.exe', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM tgdisk-fs.exe', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Result := '';
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  FileName: string;
begin
  if CurStep = ssPostInstall then
  begin
    if WizardIsTaskSelected('autostart') then
    begin
      FileName := ExpandConstant('{userstartup}\tgdisk-drive.cmd');
      SaveStringToFile(
        FileName,
        '@echo off' + #13#10 +
        'start "" /D "' + ExpandConstant('{app}') + '" "' + ExpandConstant('{app}\TGDisk.exe') + '"' + #13#10,
        False);
    end;
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  OrigPath, AppPath, NewPath: string;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    DeleteFile(ExpandConstant('{userstartup}\tgdisk-drive.cmd'));
    AppPath := ExpandConstant('{app}\bin');
    if RegQueryStringValue(HKCU, 'Environment', 'Path', OrigPath) then
    begin
      NewPath := ';' + OrigPath + ';';
      StringChangeEx(NewPath, ';' + AppPath + ';', ';', True);
      if (Length(NewPath) > 0) and (NewPath[1] = ';') then
        Delete(NewPath, 1, 1);
      if (Length(NewPath) > 0) and (NewPath[Length(NewPath)] = ';') then
        NewPath := Copy(NewPath, 1, Length(NewPath) - 1);
      RegWriteExpandStringValue(HKCU, 'Environment', 'Path', NewPath);
    end;
  end;
end;
