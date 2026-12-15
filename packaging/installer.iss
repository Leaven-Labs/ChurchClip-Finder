; Inno Setup script: makes ChurchClips-Finder-Setup.exe (Windows).
;
; Built by .github/workflows/release.yml after PyInstaller. By hand, from the repository root:
;   iscc /DAppVersion=0.0.0-alpha packaging\installer.iss
; It expects:
;   dist\ChurchClips Finder\   the PyInstaller one-folder build (packaging\ChurchClips-Finder.spec)
;   build\ffmpeg\              ffmpeg.exe, ffprobe.exe and their licenses (build_ffmpeg_windows.sh)
;   packaging\icon.ico         the app icon
;   LICENSE                    ChurchClips Finder's own license (shown during setup)
;
; The program goes to Program Files (or the user's own programs folder with "Install for me
; only"). The user's data is NOT in the program folder: the database, settings and exports are
; in Videos\ChurchClips, models in %LOCALAPPDATA%\ChurchClips. Uninstalling leaves them, so a
; reinstall or an update keeps everything.

#define AppName "ChurchClips Finder"
#define AppExe "ChurchClips Finder.exe"
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
; Never change AppId: Windows uses it to recognise an update of the same program.
AppId={{6884B37B-C163-4428-B5FA-7B01FA3DC335}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Leaven Labs
AppPublisherURL=https://github.com/Leaven-Labs/ChurchClip-Finder
AppCopyright=MIT License
LicenseFile=LICENSE
SourceDir=..
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=admin
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=dist
OutputBaseFilename=ChurchClips-Finder-Setup
SetupIconFile=packaging\icon.ico
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "dist\ChurchClips Finder\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "build\ffmpeg\*"; DestDir: "{app}\ffmpeg"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "LICENSE"; DestDir: "{app}\licenses"; DestName: "LICENSE.txt"; Flags: ignoreversion
Source: "THIRD_PARTY_LICENSES.md"; DestDir: "{app}\licenses"; Flags: ignoreversion

[InstallDelete]
; An update replaces the whole program folder content (old libraries never mix with new ones).
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "Start {#AppName} now"; Flags: nowait postinstall skipifsilent
