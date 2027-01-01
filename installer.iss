; DDGS Windows installer (Inno Setup 6.6+ / 7)
; Version and product metadata are read from build\windows\ddgs.exe.
#define AppExe "ddgs.exe"
#define BuildDir "build\windows"

#define AppExePath AddBackslash(SourcePath) + BuildDir + "\" + AppExe
#if !FileExists(AppExePath)
  #error AppExe is not in BuildDir: run "flet build windows" first.
#endif
#define AppName GetStringFileInfo(AppExePath, "ProductName")
#define FullVersion GetStringFileInfo(AppExePath, "ProductVersion")
#define AppVersion Copy(FullVersion, 1, Pos("+", FullVersion + "+") - 1)

[Setup]
AppId={{C72B91A4-2849-4E62-8F91-92A83827C4E1}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Kiri Research Labs
AppPublisherURL=https://kiri.ng
AppSupportURL=https://kiri.ng/support
AppUpdatesURL=https://kiri.ng/updates
AppCopyright=Copyright (C) 2026 Kiri Research Labs
VersionInfoCompany=Kiri Research Labs
VersionInfoDescription={#AppName}
VersionInfoProductName={#AppName}
VersionInfoProductVersion={#AppVersion}
VersionInfoVersion={#GetVersionNumbersString(AppExePath)}
UninstallDisplayName={#AppName}
DefaultDirName={autopf}\DDGS
DefaultGroupName=DDGS
OutputDir=build\installer
OutputBaseFilename=DDGS
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
PrivilegesRequired=lowest
SetupIconFile=src\assets\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
CloseApplications=yes
AppMutex=DDGS_Mutex
#ifdef Signed
SignTool=ddgssign
SignedUninstaller=yes
#endif

[Files]
Source: "{#BuildDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\DDGS"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\DDGS"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional icons:"; Flags: unchecked
