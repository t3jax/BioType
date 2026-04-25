; installer.iss — Inno Setup script for BioType
; Place this file in D:\BioType_v8\
; Requirements: download Inno Setup free from https://jrsoftware.org/isinfo.php
; 
; BEFORE running this:
;   1. Run PyInstaller first:  pyinstaller biotype.spec
;   2. Confirm dist\BioType\BioType.exe exists
;   3. Open this file in Inno Setup Compiler and click Build > Compile

#define MyAppName      "BioType"
#define MyAppVersion   "1.0.0"
#define MyAppPublisher "Your Name"
#define MyAppURL       "https://github.com/yourname/biotype"
#define MyAppExeName   "BioType.exe"
#define MyAppDesc      "Cognitive Fatigue Monitor"

[Setup]
; Unique ID — regenerate this if you fork the project
; To generate a new one: Tools > Generate GUID in Inno Setup
AppId={{A3F2B1C4-9D8E-4F7A-B5C6-2E1D0F3A8B9C}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}
AppComments={#MyAppDesc}

; Install to user's AppData (no admin required — matches our registry approach)
DefaultDirName={userappdata}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=no

; Output — installer will be saved here
OutputDir=installer_output
OutputBaseFilename=BioType_Setup_v{#MyAppVersion}

; Visual
;SetupIconFile=assets\icon.ico   ; comment out if you don't have an icon yet
; SetupIconFile=                 ; uncomment this line instead if no icon
WizardStyle=modern
WizardSizePercent=110

; Compression
Compression=lzma2/ultra64
SolidCompression=yes
LZMAUseSeparateProcess=yes

; No admin needed (uses user-level install)
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog

; Minimum Windows version: Windows 10
MinVersion=10.0

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
; Desktop shortcut — checked by default
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; \
  GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

; Launch at Windows startup — uses our startup_manager registry approach
; (The app handles this itself via Settings > Launch at Login)

[Files]
; Copy entire PyInstaller output folder
Source: "dist\BioType\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs

; Preserve user data on upgrade — don't overwrite biotype.db if it exists
Source: "data\.gitkeep"; DestDir: "{app}\data"; \
  Flags: ignoreversion onlyifdoesntexist

[Icons]
; Start Menu shortcut
Name: "{group}\{#MyAppName}";          Filename: "{app}\{#MyAppExeName}"; \
  Comment: "{#MyAppDesc}"
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"

; Desktop shortcut (only if user selected the task above)
Name: "{userdesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; \
  Tasks: desktopicon; Comment: "{#MyAppDesc}"

[Run]
; Offer to launch the app after install
Filename: "{app}\{#MyAppExeName}"; \
  Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; \
  Flags: nowait postinstall skipifsilent

[UninstallRun]
; Kill the process before uninstalling (it runs in the tray)
Filename: "taskkill.exe"; Parameters: "/f /im {#MyAppExeName}"; \
  Flags: runhidden; RunOnceId: "KillBioType"

[UninstallDelete]
; Clean up generated model files on uninstall
; NOTE: We intentionally DO NOT delete data\biotype.db — user keeps their data
Type: files;     Name: "{app}\data\if_model.joblib"
Type: files;     Name: "{app}\data\if_scaler.joblib"
Type: files;     Name: "{app}\data\rf_model.joblib"
Type: files;     Name: "{app}\data\rf_scaler.joblib"
Type: files;     Name: "{app}\data\baseline.joblib"
Type: files;     Name: "{app}\data\model_meta.json"

[Code]
// Show a message if an older version is already running
function InitializeSetup(): Boolean;
var
  ResultCode: Integer;
begin
  // Kill any running instance before install
  Exec('taskkill.exe', '/f /im BioType.exe', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Result := True;
end;
