[Setup]
AppName=Gy Studio
AppVersion=1.0.0
AppPublisher=Gy Studio
DefaultDirName={autopf}\Gy Studio
DefaultGroupName=Gy Studio
OutputDir=installer_output
OutputBaseFilename=GyStudio_Setup
SetupIconFile=assets\gy_icon_hd.ico
UninstallDisplayIcon={app}\Gy Studio.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=admin

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a Desktop shortcut"; GroupDescription: "Shortcuts:"
Name: "installffmpeg"; Description: "Download & Install FFmpeg (for Video Studio audio playback & export merge)"; GroupDescription: "Optional Components (Internet Required):"; Flags: unchecked

[Files]
Source: "dist\Gy Studio\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "assets\gy_icon_hd.ico"; DestDir: "{app}\assets"; Flags: ignoreversion

[Icons]
Name: "{group}\Gy Studio"; Filename: "{app}\Gy Studio.exe"; IconFilename: "{app}\assets\gy_icon_hd.ico"
Name: "{group}\Uninstall Gy Studio"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Gy Studio"; Filename: "{app}\Gy Studio.exe"; IconFilename: "{app}\assets\gy_icon_hd.ico"; Tasks: desktopicon

[Run]
; User ne permission (checkbox tick) di ho tabhi FFmpeg install hoga
Filename: "winget"; Parameters: "install -e --id Gyan.FFmpeg --accept-source-agreements --accept-package-agreements"; StatusMsg: "Installing FFmpeg (Video Studio Audio Engine)..."; Tasks: installffmpeg; Flags: runhidden waituntilterminated skipifsilent

; Finish page par app launch option
Filename: "{app}\Gy Studio.exe"; Description: "Launch Gy Studio now"; Flags: nowait postinstall skipifsilent