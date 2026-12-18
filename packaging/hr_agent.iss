; HR-Agent o'rnatuvchisi (Inno Setup 6). Avval PyInstaller bilan dist\HR-Agent papkasini yarating.
; Kompilyatsiya: ISCC.exe /DAppVer=X.Y.Z packaging\hr_agent.iss  (build_windows.bat versiyani recruiter\__init__.py dan oladi)
;
; Avtomatik yangilanish: ilova (recruiter/updater.py) shu o'rnatuvchini
;   /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS /AUTORELAUNCH
; bilan ishga tushiradi va o'zi yopiladi. /AUTORELAUNCH bo'lsa o'rnatuvchi ilova jarayoni tugashini
; (AppRunningMutex yo'qolishini) kutadi, yangilaydi va HR-Agent.exe ni qayta ochadi.
;
; 3.10.0: bir kompyuterda bir nechta alohida agent dasturi. Nusxa kodi /INSTANCE=<kod> parametridan yoki
; o'rnatuvchi yonidagi agent paketi (.hragent) nomidan olinadi. Kod bo'lsa: AppId, papka, ma'lumotlar
; (%LOCALAPPDATA%\HR-Agent-<kod>), mutex, yorliqlar va «Windows bilan birga» qiymati shu kod bilan alohida bo'ladi va
; {app}\instance.txt ga yoziladi (ilova recruiter/instance.py orqali o'qiydi). Kod bo'lmasa — hammasi avvalgidek.
#ifndef AppVer
  #error AppVer berilmagan: ISCC /DAppVer=X.Y.Z (yoki packaging\build_windows.bat) bilan kompilyatsiya qiling
#endif
#define AppName "HR-Agent"
#define AppVersion AppVer
#define AppPublisher "HR-Agent"
; recruiter/__main__.py INSTANCE_MUTEX bilan bir xil bo'lishi shart
#define AppRunningMutex "HR-Agent-App-Running"

[Setup]
AppId={{6B1F3C2E-5A7D-4C1B-9E2A-3D8F0A9C7B41}{code:InstSuffix}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={localappdata}\Programs\{#AppName}{code:InstSuffix}
DefaultGroupName={#AppName}{code:InstTitle}
UninstallDisplayName={#AppName}{code:InstTitle}
; AppId kodli (har nusxa alohida) bo'lgani uchun Inno Setup buni talab qiladi
UsePreviousLanguage=no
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
; (recruiter/handover.py: %LOCALAPPDATA%\HR-Agent[-<kod>]\import). Paket bo'lmasa (oddiy o'rnatish, yangilanish) — hech narsa.
Source: "{src}\*.hragent"; DestDir: "{localappdata}\HR-Agent{code:InstSuffix}\import"; Flags: external skipifsourcedoesntexist ignoreversion

[Icons]
Name: "{group}\{#AppName}{code:InstTitle}"; Filename: "{app}\HR-Agent.exe"
Name: "{group}\{cm:UninstallProgram,{#AppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}{code:InstTitle}"; Filename: "{app}\HR-Agent.exe"; Tasks: desktopicon
Name: "{userstartup}\{#AppName}{code:InstTitle}"; Filename: "{app}\HR-Agent.exe"; Parameters: "--background"; Tasks: autostart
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
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "HR-Agent{code:InstSuffix}"; Flags: uninsdeletevalue dontcreatekey

[Code]
var
  InstId: String;
  InstIdReady: Boolean;
  NeedKill: Boolean;

{ recruiter/instance.py clean() bilan bir xil qoida: kichik lotin harf va raqam, qolgani '-', 30 belgigacha }
function SanitizeId(S: String): String;
var
  I: Integer;
  C: Char;
  R: String;
begin
  R := '';
  S := Lowercase(S);
  for I := 1 to Length(S) do
  begin
    C := S[I];
    if ((C >= 'a') and (C <= 'z')) or ((C >= '0') and (C <= '9')) then
      R := R + C
    else if (Length(R) > 0) and (R[Length(R)] <> '-') then
      R := R + '-';
  end;
  while (Length(R) > 0) and (R[Length(R)] = '-') do
    Delete(R, Length(R), 1);
  if Length(R) > 30 then
    R := Copy(R, 1, 30);
  while (Length(R) > 0) and (R[Length(R)] = '-') do
    Delete(R, Length(R), 1);
  Result := R;
end;

function InstanceId(): String;
var
  P: String;
  FR: TFindRec;
begin
  if not InstIdReady then
  begin
    P := ExpandConstant('{param:INSTANCE|}');
    if P = '' then
      if FindFirst(ExpandConstant('{src}\*.hragent'), FR) then
      begin
        try
          P := ChangeFileExt(FR.Name, '');
        finally
          FindClose(FR);
        end;
      end;
    InstId := SanitizeId(P);
    InstIdReady := True;
  end;
  Result := InstId;
end;

function InstSuffix(Param: String): String;
begin
  if InstanceId() = '' then Result := '' else Result := '-' + InstanceId();
end;

function InstTitle(Param: String): String;
begin
  if InstanceId() = '' then Result := '' else Result := ' (' + InstanceId() + ')';
end;

function AppMutex(): String;
begin
  Result := '{#AppRunningMutex}' + InstSuffix('');
end;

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
  I: Integer;
begin
  Result := True;
  NeedKill := False;
  { Ilova o'zini to'g'ri yopishi (Telegram, qo'ng'iroqlar uzilishi) uchun 30 soniyagacha kutamiz. Faqat shu
    nusxaning mutexi kutiladi: yonidagi boshqa agent dasturlari ishlashda davom etadi. }
  if AutoRelaunch() then
  begin
    I := 0;
    while CheckForMutexes(AppMutex()) and (I < 60) do
    begin
      Sleep(500);
      I := I + 1;
    end;
    NeedKill := CheckForMutexes(AppMutex());
  end;
end;

{ Yopilish osilib qolsa — faqat SHU papkadagi HR-Agent.exe majburan yopiladi (boshqa nusxalar tegilmaydi).
  /T ishlatilmaydi — o'rnatuvchining o'zi HR-Agent.exe ning bolasi, daraxt bilan yopsak o'zini ham o'ldiradi. }
procedure KillOwnApp();
var
  Exe, Cmd: String;
  ResultCode, I: Integer;
begin
  Exe := ExpandConstant('{app}\HR-Agent.exe');
  StringChangeEx(Exe, '''', '''''', True);
  Cmd := '-NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "Get-Process -Name ''HR-Agent'' -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq ''' + Exe + ''' } | Stop-Process -Force"';
  Log('HR-Agent 30 soniyada yopilmadi - shu papkadagi jarayon majburan yopilmoqda');
  if not Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'), Cmd, '', SW_HIDE, ewWaitUntilTerminated, ResultCode) then
    if InstanceId() = '' then
      Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM HR-Agent.exe', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  I := 0;
  while CheckForMutexes(AppMutex()) and (I < 20) do
  begin
    Sleep(500);
    I := I + 1;
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if NeedKill then
    KillOwnApp();
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  F: String;
begin
  if CurStep = ssPostInstall then
  begin
    F := ExpandConstant('{app}\instance.txt');
    if InstanceId() <> '' then
      SaveStringToFile(F, InstanceId(), False)
    else
      DeleteFile(F);
  end;
end;

// Foydalanuvchi ma'lumotlari (%LOCALAPPDATA%\HR-Agent) o'chirishda saqlanib qoladi — nomzodlar va sozlamalar yo'qolmaydi.
