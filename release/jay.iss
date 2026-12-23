; Установщик Jay-Setup.exe: распаковывает файлы во временную папку и запускает установщик Jay (install.ps1).
; Сам по себе ничего не устанавливает в систему, прав администратора не просит.
#ifndef Version
  #define Version "0"
#endif
[Setup]
AppName=Jay
AppVersion={#Version}
AppPublisher=Jay
CreateAppDir=no
Uninstallable=no
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=Jay-Setup
Compression=lzma2/max
SolidCompression=yes
DisableWelcomePage=yes
DisableReadyPage=yes
DisableFinishedPage=yes
DisableDirPage=yes
DisableProgramGroupPage=yes
ShowLanguageDialog=no
WizardStyle=modern

[Files]
Source: "..\dist\stage\*"; DestDir: "{tmp}\JaySrc"; Flags: recursesubdirs createallsubdirs ignoreversion deleteafterinstall

[Run]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -STA -WindowStyle Hidden -File ""{tmp}\JaySrc\installer\install.ps1"""; Flags: waituntilterminated
