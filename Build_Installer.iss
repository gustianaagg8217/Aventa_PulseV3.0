#ifndef BuildExePath
  #error "BuildExePath must point to the PyInstaller executable."
#endif
#ifndef BuildTunerExePath
  #error "BuildTunerExePath must point to the Backtest Tuner executable."
#endif
#ifndef BuildNumber
  #define BuildNumber "0001"
#endif
#ifndef BuildTimestamp
  #define BuildTimestamp "00000000_000000"
#endif

#define AppExeName "AventaPulse3.exe"

[Setup]
AppId={{cbc0daa0-7aa7-4d77-9d85-9fbb7d73ce50}
AppName=Aventa Pulse 3.0
AppVersion=3.0
AppPublisher=Aventa
DefaultDirName={localappdata}\Programs\AventaPulse3.0
DefaultGroupName=Aventa Pulse 3.0
UninstallDisplayName=Aventa Pulse 3.0
UninstallDisplayIcon={app}\{#AppExeName}
PrivilegesRequired=lowest
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
OutputDir=dist
OutputBaseFilename=AventaPulse_Setup_Build{#BuildNumber}_{#BuildTimestamp}
SetupIconFile=iconavpulse.ico
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Tasks]
Name: "desktopicon"; Description: "Buat shortcut di Desktop"; GroupDescription: "Shortcut tambahan:"

[Files]
Source: "{#BuildExePath}"; DestDir: "{app}"; DestName: "{#AppExeName}"; Flags: ignoreversion
Source: "{#BuildTunerExePath}"; DestDir: "{app}"; DestName: "BacktestTuner.exe"; Flags: ignoreversion

[Icons]
Name: "{group}\Aventa Pulse 3.0"; Filename: "{app}\{#AppExeName}"
Name: "{autodesktop}\Aventa Pulse 3.0"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "Jalankan Aventa Pulse 3.0"; Flags: postinstall nowait skipifsilent
