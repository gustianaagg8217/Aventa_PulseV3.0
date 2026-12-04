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

#define AppExeName "AventaPulse.exe"

[Setup]
AppId={{748AFB0C-492A-4C65-A7D4-2A4D7B5D9C08}
AppName=Aventa Pulse
AppVersion=3.0
AppPublisher=Aventa
DefaultDirName={localappdata}\Programs\AventaPulse
DefaultGroupName=Aventa Pulse
UninstallDisplayName=Aventa Pulse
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
Name: "{group}\Aventa Pulse"; Filename: "{app}\{#AppExeName}"
Name: "{autodesktop}\Aventa Pulse"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "Jalankan Aventa Pulse"; Flags: postinstall nowait skipifsilent
