; Bo cai SMT Jig Manager (Inno Setup 6)
; Dich: iscc /DAppVersion=0.2.0 installer\SMTJigManager.iss
; Dau vao: thu muc dist\SMTJigManager (PyInstaller). Dau ra: dist\SMTJigManager-Setup-<ver>.exe
; Du lieu nguoi dung o %APPDATA%\SMTJigManager -> KHONG bi xoa khi go/cai lai.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#define AppName "SMT Jig Manager"
#define AppExe "SMTJigManager.exe"

[Setup]
AppId={{6C1E2B7A-4F0D-4E1B-9A57-3B9E1D2C5A10}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=SMT Jig
DefaultDirName={autopf}\SMTJigManager
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; cai cho nguoi dung hien tai, khong can quyen admin (cap nhat tu dong khong hoi UAC)
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\dist
OutputBaseFilename=SMTJigManager-Setup-{#AppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\{#AppExe}
CloseApplications=yes
CloseApplicationsFilter={#AppExe}
VersionInfoVersion={#AppVersion}

[Tasks]
Name: "desktopicon"; Description: "Tao bieu tuong tren man hinh (Desktop)"; GroupDescription: "Bieu tuong:"

[InstallDelete]
; xoa thu vien cu cua ban truoc de tranh lan phien ban
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\SMTJigManager\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\Go cai dat {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "Mo {#AppName}"; Flags: nowait postinstall skipifsilent
; cap nhat tu dong (chay /SILENT): mo lai phan mem sau khi cai xong
Filename: "{app}\{#AppExe}"; Flags: nowait; Check: WizardSilent
