; HR-Agent o'rnatuvchisi (Inno Setup 6). Avval PyInstaller bilan dist\HR-Agent papkasini yarating.
; Kompilyatsiya: ISCC.exe /DAppVer=X.Y.Z packaging\hr_agent.iss  (build_windows.bat versiyani recruiter\__init__.py dan oladi)
;
; Avtomatik yangilanish: ilova (recruiter/updater.py) shu o'rnatuvchini
;   /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS /AUTORELAUNCH
; bilan ishga tushiradi va o'zi yopiladi. /AUTORELAUNCH bo'lsa o'rnatuvchi ilova jarayoni tugashini
; (AppRunningMutex yo'qolishini) kutadi, yangilaydi va HR-Agent.exe ni qayta ochadi.
#ifndef AppVer
  #error AppVer berilmagan: ISCC /DAppVer=X.Y.Z (yoki packaging\build_windows.bat) bilan kompilyatsiya qiling
#endif
#define AppName "HR-Agent"
#define AppVersion AppVer
#define AppPublisher "HR-Agent"
; recruiter/__main__.py INSTANCE_MUTEX bilan bir xil bo'lishi shart
#define AppRunningMutex "HR-Agent-App-Running"

[Setup]
AppId={{6B1F3C2E-5A7D-4C1B-9E2A-3D8F0A9C7B41}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
OutputDir=..\dist
OutputBaseFilename=HR-Agent-Setup-{#AppVersion}
SetupIconFile=hr_agent.ico
UninstallDisplayIcon={app}\HR-Agent.exe
Compression=lzma2/ultra
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Jim yangilashda fayllarni ushlab turgan HR-Agent jarayonini Restart Manager yopadi (qayta ochishni o'zimiz qilamiz)
CloseApplications=yes
CloseApplicationsFilter=*.exe,*.dll,*.pyd
RestartApplications=no

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "autostart"; Description: "Windows bilan birga ishga tushirish / Запускать вместе с Windows"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
; 3.1.0: agent yozgan topshiriqlarni Claude Desktop bajaradi (MCP). Claude Desktop sozlamasiga faqat shu belgilansa yoziladi.
Name: "claude"; Description: "Claude Desktop'ga ulash (MCP) / Подключить к Claude Desktop (MCP)"; GroupDescription: "Claude"; Flags: unchecked

[Files]
Source: "..\dist\HR-Agent\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; 3.7.0: alohida dastur — o'rnatuvchi yonida agent paketi (.hragent) bo'lsa, ilova birinchi ochilishda uni o'qiydi
; (recruiter/handover.py: %LOCALAPPDATA%\HR-Agent\import). Paket bo'lmasa (oddiy o'rnatish, yangilanish) — hech narsa.
Source: "{src}\*.hragent"; DestDir: "{localappdata}\HR-Agent\import"; Flags: external skipifsourcedoesntexist ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\HR-Agent.exe"
Name: "{group}\{cm:UninstallProgram,{#AppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\HR-Agent.exe"; Tasks: desktopicon
Name: "{userstartup}\{#AppName}"; Filename: "{app}\HR-Agent.exe"; Parameters: "--background"; Tasks: autostart
; 3.1.0: Claude Desktop'ga ulashni keyin ham bir bosishda qilish (natija oynada ko'rsatiladi)
Name: "{group}\Connect HR-Agent to Claude Desktop"; Filename: "{app}\HR-Agent-MCP.exe"; Parameters: "--install-claude"

[Run]
Filename: "{app}\HR-Agent.exe"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
; Ilova ichidan jim yangilash: jim rejimda ham ishlaydi (skipifsilent yo'q), faqat /AUTORELAUNCH bilan.
; Oynasiz (--background) qaytadi: agent ishlashda davom etadi, belgi soat yonida. Yangilanish panelda «Hozir o'rnatish»
; bilan boshlangan bo'lsa, ilova updates\reopen_panel belgisini ko'rib panel oynasini o'zi ochadi.
Filename: "{app}\HR-Agent.exe"; Parameters: "--background"; WorkingDir: "{app}"; Flags: nowait; Check: AutoRelaunch

Filename: "{app}\HR-Agent-MCP.exe"; Parameters: "--install-claude --quiet"; Flags: runhidden waituntilterminated; Tasks: claude

[UninstallRun]
; Claude Desktop sozlamasidan HR-Agent yozuvini olib tashlaydi (boshqa serverlar o'zgarmaydi; yozuv bo'lmasa — hech narsa)
Filename: "{app}\HR-Agent-MCP.exe"; Parameters: "--uninstall-claude --quiet"; Flags: runhidden waituntilterminated; RunOnceId: "ClaudeMcp"

[Registry]
; Panel «24/7 ishlash» → «Windows bilan birga» yozadigan qiymat o'chirishda olib tashlanadi
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "HR-Agent"; Flags: uninsdeletevalue dontcreatekey

[Code]
function AutoRelaunch(): Boolean;
var
  I: Integer;
begin
  Result := False;
  for I := 1 to ParamCount do
    if CompareText(ParamStr(I), '/AUTORELAUNCH') = 0 then
      Result := True;
end;

function InitializeSetup(): Boolean;
var
  I, ResultCode: Integer;
begin
  Result := True;
  { Ilova o'zini to'g'ri yopishi (Telegram, qo'ng'iroqlar uzilishi) uchun 30 soniyagacha kutamiz.
    Keyin ham ochiq bo'lsa (yopilish osilib qolgan) HR-Agent.exe majburan yopiladi: aks holda band fayllar
    almashtirilmaydi va jim yangilanish ko'rinmasdan o'tmay qoladi. /T ishlatilmaydi — o'rnatuvchining o'zi
    HR-Agent.exe ning bolasi, daraxt bilan yopsak o'zini ham o'ldiradi. }
  if AutoRelaunch() then
  begin
    I := 0;
    while CheckForMutexes('{#AppRunningMutex}') and (I < 60) do
    begin
      Sleep(500);
      I := I + 1;
    end;
    if CheckForMutexes('{#AppRunningMutex}') then
    begin
      Log('HR-Agent 30 soniyada yopilmadi - majburan yopilmoqda');
      Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM HR-Agent.exe', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
      I := 0;
      while CheckForMutexes('{#AppRunningMutex}') and (I < 20) do
      begin
        Sleep(500);
        I := I + 1;
      end;
    end;
  end;
end;

// Foydalanuvchi ma'lumotlari (%LOCALAPPDATA%\HR-Agent) o'chirishda saqlanib qoladi — nomzodlar va sozlamalar yo'qolmaydi.
