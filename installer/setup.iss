#define MyAppName "Neha Captcha"
#ifndef MyAppVersion
  #define MyAppVersion "0.0.0"
#endif

[Setup]
AppId={{6C7F6475-FD94-4FAD-8512-FFD59D255EF8}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher=Lukeabreu
AppPublisherURL=https://github.com/Lukeabreu/neha-captcha
AppSupportURL=https://github.com/Lukeabreu/neha-captcha/issues
AppUpdatesURL=https://github.com/Lukeabreu/neha-captcha/releases/latest
DefaultDirName={localappdata}\Programs\Neha Captcha
DefaultGroupName=Neha Captcha
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=neha-captcha-setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\neha-captcha.exe
CloseApplications=force
RestartApplications=no

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional shortcuts:"; Flags: unchecked

[Files]
Source: "..\dist\neha-captcha.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "installed.flag"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\vendor\USBip-0.9.8.1-x64.exe"; DestDir: "{tmp}"; Flags: deleteafterinstall
Source: "..\vendor\USBIP-LICENSE.txt"; DestDir: "{app}\licenses"; Flags: ignoreversion
Source: "..\vendor\VIIPER-LICENSE.txt"; DestDir: "{app}\licenses"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\Neha Captcha"; Filename: "{app}\neha-captcha.exe"
Name: "{autodesktop}\Neha Captcha"; Filename: "{app}\neha-captcha.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\neha-captcha.exe"; Description: "Launch Neha Captcha"; Flags: nowait postinstall skipifsilent shellexec
Filename: "{app}\neha-captcha.exe"; Flags: nowait runasoriginaluser shellexec; Check: AutoUpdateLaunch

[Code]
function UsbipInstalled: Boolean;
var
  Version, InstallDir: String;
begin
  Result := RegQueryStringValue(
    HKEY_LOCAL_MACHINE_64,
    'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\{199505b0-b93d-4521-a8c7-897818e0205a}_is1',
    'DisplayVersion', Version
  );
  if not Result then
    Exit;
  if not RegQueryStringValue(
    HKEY_LOCAL_MACHINE_64,
    'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\{199505b0-b93d-4521-a8c7-897818e0205a}_is1',
    'InstallLocation', InstallDir
  ) or (Trim(InstallDir) = '') then
    InstallDir := ExpandConstant('{commonpf64}\USBip');
  Result := FileExists(AddBackslash(Trim(InstallDir)) + 'usbip.exe');
end;

function PrepareToInstall(var NeedsRestart: Boolean): string;
var
  ResultCode: Integer;
begin
  Result := '';
  if UsbipInstalled then
    Exit;

  ExtractTemporaryFile('USBip-0.9.8.1-x64.exe');
  if not ShellExec(
    'runas', ExpandConstant('{tmp}\USBip-0.9.8.1-x64.exe'),
    '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /COMPONENTS="main,client" /TASKS="vcredist"',
    '', SW_HIDE, ewWaitUntilTerminated, ResultCode
  ) then
  begin
    Result := 'usbip-win2 could not be started. Allow the administrator prompt to enable virtual USB input. ' +
      SysErrorMessage(ResultCode);
    Exit;
  end;
  if not UsbipInstalled then
    Result := 'usbip-win2 did not finish installing. Neha Captcha was not changed; see the USBip setup log.';
end;

function AutoUpdateLaunch: Boolean;
begin
  Result := WizardSilent and (ExpandConstant('{param:NOAUTORUN|0}') <> '1');
end;
