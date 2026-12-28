; Inno Setup script: makes "Valuation Records Setup.exe", the setup wizard.
; Build with packaging\build.ps1: it runs PyInstaller first, passes the version from app\version.py,
; and then signs the wizard into an update file.
;
; The same wizard installs the first time and updates later: it keeps the install folder and choices,
; closes the program if it is open, and opens it again when done. Records are never touched.

#define AppName "Valuation Records"
#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
#define Publisher "Joy Patel"
#define AppModel "ValuationRecords.Desktop"

[Setup]
AppId={{7E3B6B1C-5A8E-4C1D-9F0B-2D6A9E4F1A37}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#Publisher}
VersionInfoVersion={#AppVersion}
VersionInfoDescription={#AppName} setup
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; on an update the folder page is skipped: it goes where it went before
DisableDirPage=auto
DisableReadyPage=yes
; Installs for this Windows user only: no administrator password needed
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=Valuation Records Setup
#if FileExists(AddBackslash(SourcePath) + "..\brand\app.ico")
SetupIconFile=..\brand\app.ico
#else
SetupIconFile=..\app\static\app.ico
#endif
UninstallDisplayIcon={app}\{#AppName}.exe
UninstallDisplayName={#AppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
WizardImageFile=..\build\wizard-large-100.bmp,..\build\wizard-large-200.bmp
WizardSmallImageFile=..\build\wizard-small-100.bmp,..\build\wizard-small-200.bmp
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=force
RestartApplications=no
ChangesAssociations=yes

[Tasks]
Name: "desktopicon"; Description: "Put an icon on the desktop"; GroupDescription: "Icons:"

[Files]
Source: "..\dist\{#AppName}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
; an update replaces the program's own files completely, so nothing old is left behind
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppName}.exe"; AppUserModelID: "{#AppModel}"; Comment: "Valuation cases, reports and records"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppName}.exe"; AppUserModelID: "{#AppModel}"; Tasks: desktopicon

[Registry]
; double-clicking an update file opens it in the program, which offers to install it
Root: HKCU; Subkey: "Software\Classes\.vrupdate"; ValueType: string; ValueName: ""; ValueData: "ValuationRecords.Update"; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\Classes\ValuationRecords.Update"; ValueType: string; ValueName: ""; ValueData: "{#AppName} update"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\ValuationRecords.Update\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\{#AppName}.exe,0"
Root: HKCU; Subkey: "Software\Classes\ValuationRecords.Update\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppName}.exe"" ""%1"""

[Run]
Filename: "{app}\{#AppName}.exe"; Description: "Open {#AppName} now"; Flags: nowait postinstall skipifsilent
; after an update (run silently by the program itself) it opens again on its own
Filename: "{app}\{#AppName}.exe"; Parameters: "--updated"; Flags: nowait; Check: WizardSilent

[Messages]
WelcomeLabel1=Welcome to {#AppName}
WelcomeLabel2=This puts {#AppName} on this computer, with everything it needs. Nothing is downloaded.%n%nAfterwards, find it like any other program: type "Valuation" in the Start menu search.%n%nIf it is already installed, this updates it. Your records stay as they are.
FinishedHeadingLabel=All done
FinishedLabel={#AppName} is installed. Find it in the Start menu by typing "Valuation", or on the desktop.
FinishedLabelNoIcons={#AppName} is installed. Find it in the Start menu by typing "Valuation".
; His records are in %LOCALAPPDATA%\Valuation Records and are never removed by uninstalling.
UninstalledAll=%1 was removed. Your records, documents and backups were kept in your AppData\Local\Valuation Records folder.
