; Установщик «Экранного переводчика» (Inno Setup 6).
;   iscc /DAppVersion=1.0.0 /DFull=1 packaging\installer.iss   — полный (с моделями), ScreenTranslator-Setup-1.0.0.exe
;   iscc /DAppVersion=1.0.0 packaging\installer.iss            — обновление без моделей, ScreenTranslator-Update-1.0.0.exe
; Ставится в профиль пользователя (%LOCALAPPDATA%\Programs\ScreenTranslator) без прав администратора.
; Настройки и словари пользователя лежат в %APPDATA%\ScreenTranslator и не удаляются.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\ScreenTranslator"
#endif

#define AppName "Экранный переводчик"
#define ExeName "ScreenTranslator.exe"

[Setup]
AppId={{6F0C1E9B-5B7A-4C1E-9B8E-2B7C3A4D5E61}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=CrazyDex
AppPublisherURL=https://github.com/CrazyDex/screen-translator
DefaultDirName={localappdata}\Programs\ScreenTranslator
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\{#ExeName}
UninstallDisplayName={#AppName}
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
LZMANumBlockThreads=4
CloseApplications=no
RestartApplications=no
OutputDir=..\out
#ifdef Full
OutputBaseFilename=ScreenTranslator-Setup-{#AppVersion}
#else
OutputBaseFilename=ScreenTranslator-Update-{#AppVersion}
#endif
VersionInfoVersion={#AppVersion}
VersionInfoProductName={#AppName}
VersionInfoDescription={#AppName} — установка

[Languages]
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"

[Tasks]
Name: "desktopicon"; Description: "Создать значок на рабочем столе"; GroupDescription: "Значки:"

[InstallDelete]
; Старые файлы программы убираем, чтобы от прошлой версии не осталось лишних библиотек. Модели не трогаем.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
#ifdef Full
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
#else
Source: "{#SourceDir}\*"; DestDir: "{app}"; Excludes: "\models\*"; Flags: recursesubdirs createallsubdirs ignoreversion
#endif

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#ExeName}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#ExeName}"; Tasks: desktopicon

[Run]
; Обычная установка — галочка «Запустить» в конце. Тихая (обновление из программы) — перезапуск сам.
Filename: "{app}\{#ExeName}"; Description: "Запустить {#AppName}"; Flags: nowait postinstall skipifsilent
Filename: "{app}\{#ExeName}"; Flags: nowait skipifnotsilent; Check: ShouldRelaunch

[UninstallDelete]
Type: filesandordirs; Name: "{app}"

[Code]
function HasParam(const Name: String): Boolean;
var
  I: Integer;
begin
  Result := False;
  for I := 1 to ParamCount do
    if CompareText(ParamStr(I), Name) = 0 then
      Result := True;
end;

function ShouldRelaunch: Boolean;
begin
  Result := not HasParam('/NORUN');
end;

function InitializeSetup: Boolean;
var
  I, Code: Integer;
begin
  { Программа сама закрывается перед обновлением; ждём её выхода до 20 секунд. }
  I := 0;
  while CheckForMutexes('ScreenTranslatorRunning') and (I < 40) do
  begin
    Sleep(500);
    I := I + 1;
  end;
  if CheckForMutexes('ScreenTranslatorRunning') then
  begin
    if WizardSilent then
      Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM {#ExeName}', '', SW_HIDE, ewWaitUntilTerminated, Code)
    else if MsgBox('Экранный переводчик сейчас запущен. Закрыть его и продолжить установку?',
                   mbConfirmation, MB_YESNO) = IDYES then
      Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM {#ExeName}', '', SW_HIDE, ewWaitUntilTerminated, Code)
    else
    begin
      Result := False;
      exit;
    end;
    Sleep(1000);
  end;
  Result := True;
end;

#ifndef Full
function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if not FileExists(ExpandConstant('{app}\models\opus-mt-tc-big-en-ru\model.bin')) then
    Result := 'Это обновление ставится поверх уже установленной программы. ' +
              'Сначала установите полную версию: ScreenTranslator-Setup-{#AppVersion}.exe.';
end;
#endif
