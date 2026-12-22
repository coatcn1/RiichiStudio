Unicode true
RequestExecutionLevel user
Name "雀研室 Riichi Studio"
OutFile "dist\RiichiStudio-1.0.0-win-x64-Setup.exe"
InstallDir "$LOCALAPPDATA\Programs\RiichiStudio"
SetCompressor zlib

!define KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\RiichiStudio"
Page instfiles
UninstPage uninstConfirm
UninstPage instfiles
Section
  SetOutPath "$INSTDIR"
  File /r /x __pycache__ "dist\RiichiStudio\*"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  IfSilent done
  CreateDirectory "$SMPROGRAMS\雀研室"
  CreateShortcut "$SMPROGRAMS\雀研室\雀研室.lnk" "$INSTDIR\RiichiStudio.exe"
  CreateShortcut "$DESKTOP\雀研室.lnk" "$INSTDIR\RiichiStudio.exe"
  CreateShortcut "$SMPROGRAMS\雀研室\浏览器插件目录.lnk" "$INSTDIR\table_extension"
  CreateShortcut "$SMPROGRAMS\雀研室\安装说明.lnk" "$INSTDIR\安装说明.txt"
  WriteRegStr HKCU "${KEY}" "DisplayName" "雀研室 Riichi Studio"
  WriteRegStr HKCU "${KEY}" "DisplayVersion" "1.0.0"
  WriteRegStr HKCU "${KEY}" "DisplayIcon" "$INSTDIR\RiichiStudio.exe"
  WriteRegStr HKCU "${KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  ExecShell "open" "$INSTDIR\安装说明.txt"
  done:
SectionEnd
Section "Uninstall"
  !include "dist\uninstall-files.nsh"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  IfSilent done
  Delete "$DESKTOP\雀研室.lnk"
  Delete "$SMPROGRAMS\雀研室\雀研室.lnk"
  Delete "$SMPROGRAMS\雀研室\浏览器插件目录.lnk"
  Delete "$SMPROGRAMS\雀研室\安装说明.lnk"
  RMDir "$SMPROGRAMS\雀研室"
  DeleteRegKey HKCU "${KEY}"
  done:
SectionEnd
