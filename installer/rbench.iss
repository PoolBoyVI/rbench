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
; Per machine, and only inside Program Files: the capture broker (rbench-capture.exe) runs elevated from the program
; folder, so nobody but administrators may change anything in it (design 2.1, 2.5). There is no folder page; a /DIR=
; outside Program Files is refused, and the folder gets an access list of its own before anything is installed into
; it (PrepareToInstall in [Code]).
PrivilegesRequired=admin
DefaultDirName={autopf}\rbench
DisableDirPage=yes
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
  { The program folder's own access list: nothing inherited; SYSTEM and Administrators full; Users and app containers
    read and execute, as Program Files gives them; OWNER RIGHTS read and execute, so that whoever owns a file in it
    (on some PCs what an administrator makes belongs to that account, not to Administrators) gets no right to change
    its permissions. Nobody but administrators may then change what the elevated capture broker loads from here. }
  ProgramAccess = '/inheritance:r /grant:r *S-1-5-18:(OI)(CI)F *S-1-5-32-544:(OI)(CI)F *S-1-5-32-545:(OI)(CI)RX *S-1-15-2-1:(OI)(CI)RX *S-1-15-2-2:(OI)(CI)RX *S-1-3-4:(OI)(CI)RX';
  OutsideProgramFiles = 'rbench installs only into a folder inside %1, not into %2. Its capture helper runs with administrator rights from the program folder, so only administrators may change that folder, and inside %1 Windows makes sure of that. Run setup again without /DIR=, or with /DIR= naming a folder inside %1; if an earlier rbench is installed in %2, uninstall it first.';
  ProgramFolderUnprotected = 'rbench could not give its program folder %1 the access list it needs (only administrators may change it). Nothing was installed; the setup log names the step that failed.';
  ProgramFolderLink = 'rbench''s program folder %1 holds a junction or link (%2). Setup changes no permissions through one: remove it, then run setup again. Nothing was installed.';
  { FILE_ATTRIBUTE_REPARSE_POINT and FILE_ATTRIBUTE_DIRECTORY of TFindRec.Attributes }
  ReparsePointAttribute = $400;
  DirectoryAttribute = $10;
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

{ Whether Folder lies inside Program Files (the autopf constant), where only administrators may make or change anything. A path
  with .. counts as Windows resolves it; another spelling of Program Files (an 8.3 name) is refused. }
function InsideProgramFiles(const Folder: String): Boolean;
var
  Root, Path: String;
begin
  Root := AddBackslash(Lowercase(ExpandFileName(ExpandConstant('{autopf}'))));
  Path := AddBackslash(Lowercase(ExpandFileName(Folder)));
  Result := (Length(Path) > Length(Root)) and (Copy(Path, 1, Length(Root)) = Root);
end;

{ The first junction or link inside Folder, or '' when there is none; never entered. }
function LinkInside(const Folder: String): String;
var
  FindRec: TFindRec;
  Opened, More: Boolean;
begin
  Result := '';
  Opened := FindFirst(AddBackslash(Folder) + '*', FindRec);
  More := Opened;
  while More and (Result = '') do
  begin
    if (FindRec.Name <> '.') and (FindRec.Name <> '..') then
    begin
      if (FindRec.Attributes and ReparsePointAttribute) <> 0 then
        Result := AddBackslash(Folder) + FindRec.Name
      else if (FindRec.Attributes and DirectoryAttribute) <> 0 then
        Result := LinkInside(AddBackslash(Folder) + FindRec.Name);
    end;
    if Result = '' then
      More := FindNext(FindRec);
  end;
  if Opened then
    FindClose(FindRec);
end;

{ Before anything is installed: the program folder (made here when new) gets owner Administrators and ProgramAccess,
  nothing inherited; everything an earlier version left in it loses entries of its own and inherits that list (a
  folder with a junction or link in it is refused first, so that nothing outside it changes). '' when done, else
  why not. }
function ProtectProgramFolder(const Folder: String): String;
var
  Target, Link: String;
  Made: Boolean;
begin
  Result := '';
  Made := not DirExists(Folder);
  if Made and not ForceDirectories(Folder) then
    Result := FmtMessage(ProgramFolderUnprotected, [Folder])
  else
  begin
    Link := LinkInside(Folder);
    if Link <> '' then
      Result := FmtMessage(ProgramFolderLink, [Folder, Link])
    else
    begin
      Target := AddQuotes(Folder);
      if not (RunIcacls(Target + ' /setowner *S-1-5-32-544 /Q') and RunIcacls(Target + ' /reset /T /L /Q') and
              RunIcacls(Target + ' ' + ProgramAccess + ' /Q')) then
        Result := FmtMessage(ProgramFolderUnprotected, [Folder]);
    end;
  end;
  if Result = '' then
    Log('protected ' + Folder)
  else if Made then
    RemoveDir(Folder);
end;

{ After the files: Administrators own everything in the program folder (what setup made belongs to the installing
  account), then the folder gets ProgramAccess again: a change of owner turns OWNER RIGHTS entries off, and that
  entry is what keeps whoever makes a file there later from changing its permissions. Not fatal (the files are in
  place by now); the release workflow checks the result with build_dist.py --check-install-folder. }
procedure OwnProgramFolder(const Folder: String);
var
  Tree: String;
begin
  Tree := AddQuotes(Folder);
  if RunIcacls(Tree + ' /setowner *S-1-5-32-544 /T /L /Q') and RunIcacls(Tree + ' ' + ProgramAccess + ' /Q') then
    Log('Administrators own everything in ' + Folder)
  else
    Log('could not make Administrators the owner of everything in ' + Folder + ' and give it its access list again');
end;

{ Setup stops here when the program folder is not inside Program Files or cannot get its access list: the Preparing
  to Install page shows why, a silent setup ends with exit code 7, and nothing is installed. }
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Folder: String;
begin
  Folder := ExpandConstant('{app}');
  if not InsideProgramFiles(Folder) then
    Result := FmtMessage(OutsideProgramFiles, [ExpandConstant('{autopf}'), Folder])
  else
    Result := ProtectProgramFolder(Folder);
  if Result <> '' then
    Log(Result);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
  begin
    OwnProgramFolder(ExpandConstant('{app}'));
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
      if SuppressibleMsgBox('Keep your rbench data in ' + Data + '?' + #13#10#13#10 + 'It holds your settings and can hold your results, the runner builds, the saves you play on with their backups, and the launchers that rbench took from releases, with the game files they put beside them. Choose No to delete it. A folder you chose yourself in rbench is never deleted.', mbConfirmation, MB_YESNO, IDYES) = IDNO then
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
