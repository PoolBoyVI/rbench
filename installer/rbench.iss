; SPDX-License-Identifier: GPL-3.0-or-later
; Copyright (C) 2026 The rbench contributors
;
; rbench's installer (design 8.2). Inno Setup 6.3 or later (x64compatible); CI uses the 6.7.1 of the windows-2025
; image. Built by .github/workflows/release.yml from what tools/build_dist.py assembled:
;
;   ISCC /DDist=<dist\rbench> /DOutputDir=<folder> [/DRelease] [/DProjectUrl=https://github.com/<owner>/rbench]
;        [/DSignTool=<name> /S<name>=<command>] installer\rbench.iss
;
;   Dist        the install image (rbench.exe, runtime\, app\, hookpack\, ...): everything in it is installed
;   SetupFiles  what only the installer carries (default <Dist>-setup): MicrosoftEdgeWebview2Setup.exe, the pinned
;               WebView2 Evergreen bootstrapper, run only when the WebView2 Runtime is missing
;   Release     refuse to build without the bootstrapper
;   AppVersion  default: rbench.exe's ProductVersion (launcher\build.cmd writes rbench\__init__.py's __version__)
;
; Setup switches beyond Inno's own: /WEBVIEW2=missing treats the WebView2 Runtime as missing (the embedded
; bootstrapper runs); /WEBVIEW2=offline also takes the bootstrapper's offline failure without starting it (CI's
; test of the message an install without network ends with). Updates start setup with /SILENT /CLOSEAPPLICATIONS
; /NORESTART (rbench/updates.py).

#ifndef Dist
  #define Dist AddBackslash(SourcePath) + "..\dist\rbench"
#endif
#ifndef SetupFiles
  #define SetupFiles Dist + "-setup"
#endif
#ifndef OutputDir
  #define OutputDir AddBackslash(SourcePath) + "..\dist"
#endif
#ifndef AppVersion
  #define AppVersion GetStringFileInfo(AddBackslash(Dist) + "rbench.exe", "ProductVersion")
#endif
#if AppVersion == ""
  #error rbench.exe has no ProductVersion: build the launchers with launcher\build.cmd and the image with tools\build_dist.py
#endif
#if FileExists(AddBackslash(SetupFiles) + "MicrosoftEdgeWebview2Setup.exe")
  #define HaveBootstrapper
#else
  #ifdef Release
    #error A release installer needs the WebView2 bootstrapper: tools\build_dist.py puts it into <Dist>-setup
  #endif
#endif

[Setup]
; A fixed id of our own, never changed: updates find the installed rbench by it.
AppId={{7DF6CF90-DF2F-47E7-BC17-7E04EFE79581}
AppName=rbench
AppVersion={#AppVersion}
AppVerName=rbench {#AppVersion}
AppPublisher=The rbench contributors
#ifdef ProjectUrl
AppPublisherURL={#ProjectUrl}
AppSupportURL={#ProjectUrl}/issues
AppUpdatesURL={#ProjectUrl}/releases
#endif
VersionInfoVersion={#AppVersion}
VersionInfoProductName=rbench
VersionInfoDescription=rbench setup
; Per machine: the program folder must not be writable by the user (the capture broker runs elevated from it).
PrivilegesRequired=admin
DefaultDirName={autopf}\rbench
DefaultGroupName=rbench
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
CloseApplications=yes
CloseApplicationsFilter=*.exe,*.dll,*.pyd,*.zip
RestartApplications=no
OutputDir={#OutputDir}
OutputBaseFilename=rbench-{#AppVersion}-setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ShowLanguageDialog=no
SetupLogging=yes
UninstallDisplayName=rbench
UninstallDisplayIcon={app}\rbench.exe
#if FileExists(AddBackslash(SourcePath) + "..\launcher\icon.ico")
SetupIconFile={#AddBackslash(SourcePath) + "..\launcher\icon.ico"}
#endif
#ifdef SignTool
; Only once signing exists (design 8.6): the launchers are signed before build_dist, setup and uninstaller here.
SignTool={#SignTool}
SignedUninstaller=yes
#endif

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; An update installs the exact image: what an older version had in these folders goes first.
Type: filesandordirs; Name: "{app}\runtime"
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\hookpack"
Type: filesandordirs; Name: "{app}\proxy"
Type: filesandordirs; Name: "{app}\tools"
Type: filesandordirs; Name: "{app}\LICENSES"

[Dirs]
; The capture broker's staging folder and its log (design 2.6). Created here, then given an owner and a protected
; access list of their own in [Code] (SYSTEM and Administrators full, Users read): not Inno's Permissions, which only
; add entries to what ProgramData passes on ("Users may add files").
Name: "{commonappdata}\rbench"
Name: "{commonappdata}\rbench\capture"
Name: "{commonappdata}\rbench\logs"

[Files]
Source: "{#Dist}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
#ifdef HaveBootstrapper
Source: "{#SetupFiles}\MicrosoftEdgeWebview2Setup.exe"; DestDir: "{tmp}"; Flags: dontcopy
#endif

[Icons]
Name: "{autoprograms}\rbench"; Filename: "{app}\rbench.exe"; WorkingDir: "{app}"
Name: "{autodesktop}\rbench"; Filename: "{app}\rbench.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
; Not elevated: rbench itself runs as the user; only rbench-capture.exe asks for elevation.
Filename: "{app}\rbench.exe"; Description: "{cm:LaunchProgram,rbench}"; Flags: nowait postinstall skipifsilent runasoriginaluser

[UninstallDelete]
; The capture staging folder and the broker's log. The per-user data (%LOCALAPPDATA%\rbench: results, runner
; builds, settings) is kept unless the user says otherwise ([Code]).
Type: filesandordirs; Name: "{commonappdata}\rbench"
Type: dirifempty; Name: "{app}"

[Code]
const
  WebView2Guid = '{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';
  WebView2MachineKey = 'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\';
  WebView2UserKey = 'Software\Microsoft\EdgeUpdate\Clients\';
  WebView2Missing = 'rbench needs the Microsoft Edge WebView2 Runtime. Install it from Microsoft''s WebView2 page (Evergreen Standalone Installer works offline), or start rbench with --browser to use your web browser.';
  ProtectedAccess = '/inheritance:r /grant:r *S-1-5-18:(OI)(CI)F *S-1-5-32-544:(OI)(CI)F *S-1-5-32-545:(OI)(CI)RX';
  BootstrapperName = 'MicrosoftEdgeWebview2Setup.exe';

var
  WebView2Note: String;

function WebView2Mode(): String;
begin
  Result := Lowercase(ExpandConstant('{param:WEBVIEW2|}'));
end;

function UsableVersion(const Version: String): Boolean;
begin
  Result := (Version <> '') and (Version <> '0.0.0.0');
end;

{ The installed WebView2 Runtime's version, or '' (Microsoft's documented check: "pv" of the runtime's client key,
  per machine under WOW6432Node, else per user). }
function WebView2Version(): String;
var
  Version: String;
begin
  Result := '';
  if RegQueryStringValue(HKLM64, WebView2MachineKey + WebView2Guid, 'pv', Version) and UsableVersion(Version) then
    Result := Version
  else if RegQueryStringValue(HKCU, WebView2UserKey + WebView2Guid, 'pv', Version) and UsableVersion(Version) then
    Result := Version;
end;

function WebView2Forced(): Boolean;
begin
  Result := (WebView2Mode() = 'missing') or (WebView2Mode() = 'offline');
end;

procedure TellWebView2Missing(const Why: String);
begin
  Log('WebView2 Runtime not installed: ' + Why);
  Log(WebView2Missing);
  WebView2Note := WebView2Missing;
  SuppressibleMsgBox(WebView2Missing, mbInformation, MB_OK, IDOK);
end;

{ Runs the embedded, pinned Evergreen bootstrapper when the runtime is missing. Whatever happens (offline, a proxy,
  a policy), setup does not fail: it finishes with the documented message, and rbench.exe checks again at each start. }
procedure EnsureWebView2();
var
  Code: Integer;
  Started: Boolean;
begin
  if not WebView2Forced() and (WebView2Version() <> '') then
  begin
    Log('WebView2 Runtime ' + WebView2Version() + ' is installed');
    Exit;
  end;
  if WebView2Forced() then
    Log('WebView2 Runtime treated as missing (/WEBVIEW2=' + WebView2Mode() + ')');
#ifdef HaveBootstrapper
  WizardForm.StatusLabel.Caption := 'Installing the Microsoft Edge WebView2 Runtime...';
  if WebView2Mode() = 'offline' then
  begin
    Started := True;
    Code := 1;
    Log('/WEBVIEW2=offline: the bootstrapper is not started; its failure without network is assumed');
  end
  else
  begin
    ExtractTemporaryFile(BootstrapperName);
    Started := Exec(ExpandConstant('{tmp}\' + BootstrapperName), '/silent /install', '', SW_HIDE,
                    ewWaitUntilTerminated, Code);
  end;
  if not Started then
    TellWebView2Missing('the bootstrapper could not be started (' + SysErrorMessage(Code) + ')')
  else if Code <> 0 then
    TellWebView2Missing('the bootstrapper ended with code ' + IntToStr(Code))
  else if not WebView2Forced() and (WebView2Version() = '') then
    TellWebView2Missing('the bootstrapper ended without installing it')
  else
    Log('WebView2 Runtime installed by the bootstrapper ' + WebView2Version());
#else
  TellWebView2Missing('this setup carries no bootstrapper (a local build)');
#endif
end;

function RunIcacls(const Params: String): Boolean;
var
  Code: Integer;
begin
  Result := Exec(ExpandConstant('{sys}\icacls.exe'), Params, '', SW_HIDE, ewWaitUntilTerminated, Code) and (Code = 0);
  if not Result then
    Log('icacls ' + Params + ' failed with code ' + IntToStr(Code));
end;

{ Owner Administrators, nothing inherited, SYSTEM and Administrators full, Users read: the access list the capture
  broker makes its own folders with (O:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;0x1200a9;;;BU)). The broker
  refuses a staging folder others may change, so a failure here is logged, not fatal: the broker reports it. }
procedure ProtectFolder(const Folder: String);
var
  Quoted: String;
begin
  if not DirExists(Folder) and not ForceDirectories(Folder) then
  begin
    Log('could not make ' + Folder);
    Exit;
  end;
  Quoted := AddQuotes(Folder);
  if RunIcacls(Quoted + ' /setowner *S-1-5-32-544 /Q') and RunIcacls(Quoted + ' /reset /Q') and
     RunIcacls(Quoted + ' ' + ProtectedAccess + ' /Q') then
    Log('protected ' + Folder);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
  begin
    ProtectFolder(ExpandConstant('{commonappdata}\rbench'));
    ProtectFolder(ExpandConstant('{commonappdata}\rbench\capture'));
    ProtectFolder(ExpandConstant('{commonappdata}\rbench\logs'));
    EnsureWebView2();
  end;
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if (CurPageID = wpFinished) and (WebView2Note <> '') then
    WizardForm.FinishedLabel.Caption := WizardForm.FinishedLabel.Caption + #13#10#13#10 + WebView2Note;
end;

{ The per-user data: kept by default (results, runner builds, settings); a silent uninstall keeps it. }
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Data: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    Data := ExpandConstant('{localappdata}\rbench');
    if DirExists(Data) then
    begin
      if SuppressibleMsgBox('Keep your rbench data in ' + Data + '?' + #13#10#13#10 + 'It holds your results, the runner builds rbench downloaded and your settings. Choose No to delete it. Work folders you chose yourself in rbench''s settings are never deleted.', mbConfirmation, MB_YESNO, IDYES) = IDNO then
      begin
        if DelTree(Data, True, True, True) then
          Log('deleted ' + Data)
        else
          Log('could not delete all of ' + Data);
      end
      else
        Log('kept ' + Data);
    end;
  end;
end;
