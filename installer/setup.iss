; 통화녹음 요약 - 설치파일 스크립트 (Inno Setup 6)
#ifndef MyAppVersion
  #define MyAppVersion "0.0.0"
#endif
#define MyAppName "통화녹음 요약"
#define MyAppExe "CallSummary.exe"

[Setup]
AppId={{B7E2C3A4-5D61-4F8A-9E2B-3C4D5E6F7A81}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher=CallSummary
DefaultDirName={autopf}\CallSummary
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
; 관리자 권한 없이 내 계정에만 설치 (회사 PC에서도 설치 가능)
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\installer_output
OutputBaseFilename=CallSummary-Setup-{#MyAppVersion}
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\{#MyAppExe}
UninstallDisplayName={#MyAppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Languages]
Name: "korean"; MessagesFile: "Korean.isl"

[Tasks]
Name: "desktopicon"; Description: "바탕화면에 아이콘 만들기"; GroupDescription: "추가 아이콘:"

[Files]
Source: "..\dist\CallSummary\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\mobile\Code.gs"; DestDir: "{app}\휴대폰앱"; Flags: ignoreversion
Source: "..\mobile\index.html"; DestDir: "{app}\휴대폰앱"; Flags: ignoreversion
Source: "..\mobile\guide.txt"; DestDir: "{app}\휴대폰앱"; DestName: "설정방법.txt"; Flags: ignoreversion
Source: "..\docs\manual.txt"; DestDir: "{app}"; DestName: "사용설명서.txt"; Flags: ignoreversion isreadme

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"
Name: "{autoprograms}\{#MyAppName} 사용설명서"; Filename: "{app}\사용설명서.txt"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExe}"; Description: "통화녹음 요약 실행"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/F /IM {#MyAppExe}"; Flags: runhidden; RunOnceId: "KillApp"

[UninstallDelete]
Type: files; Name: "{userstartup}\통화녹음요약_자동실행.vbs"
