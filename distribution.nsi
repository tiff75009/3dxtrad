Unicode true
SetCompressor /SOLID lzma
RequestExecutionLevel user
ManifestDPIAware true

!include "MUI2.nsh"
!include "WinVer.nsh"
!include "x64.nsh"
!include "FileFunc.nsh"

Var UpdatePid

Name "3dxtrad"
OutFile "${OUTPUT_FILE}"
InstallDir "$LOCALAPPDATA\Programs\RommIA\3dxtrad"
InstallDirRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\RommIA3dxtrad" "InstallLocation"
VIProductVersion "${APP_VERSION}.0"
VIAddVersionKey /LANG=1036 "ProductName" "3dxtrad"
VIAddVersionKey /LANG=1036 "FileDescription" "Installation de 3dxtrad"
VIAddVersionKey /LANG=1036 "FileVersion" "${APP_VERSION}"
VIAddVersionKey /LANG=1036 "ProductVersion" "${APP_VERSION}"
VIAddVersionKey /LANG=1036 "LegalCopyright" "RommIA"

!define UNINSTALL_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\RommIA3dxtrad"
!define MUI_ICON "${APP_ICON}"
!define MUI_UNICON "${APP_ICON}"
!define MUI_ABORTWARNING
!define MUI_FINISHPAGE_RUN "$INSTDIR\3dxtrad.exe"
!define MUI_FINISHPAGE_RUN_TEXT "Ouvrir 3dxtrad"
!define MUI_FINISHPAGE_SHOWREADME "$INSTDIR\Mode d'emploi.txt"
!define MUI_FINISHPAGE_SHOWREADME_TEXT "Lire le mode d'emploi"
!define MUI_FINISHPAGE_SHOWREADME_NOTCHECKED

!define MUI_PAGE_CUSTOMFUNCTION_PRE SkipUpdatePage
!insertmacro MUI_PAGE_WELCOME
!define MUI_PAGE_CUSTOMFUNCTION_PRE SkipUpdatePage
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!define MUI_PAGE_CUSTOMFUNCTION_PRE SkipUpdatePage
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "French"

Function .onInit
  ${IfNot} ${AtLeastWin10}
  ${OrIfNot} ${RunningX64}
    MessageBox MB_OK|MB_ICONSTOP "3dxtrad nécessite Windows 10 ou 11 en 64 bits."
    Abort
  ${EndIf}
  ${GetParameters} $0
  ${GetOptions} $0 "/UPDATEPID=" $UpdatePid
  ${If} $UpdatePid != ""
    System::Call 'kernel32::OpenProcess(i 0x00100000, i 0, i $UpdatePid) p .r0'
    ${If} $0 != 0
      System::Call 'kernel32::WaitForSingleObject(p r0, i 30000) i .r1'
      System::Call 'kernel32::CloseHandle(p r0)'
      ${If} $1 != 0
        SetErrorLevel 1
        MessageBox MB_OK|MB_ICONSTOP "Ferme 3dxtrad avant de réessayer la mise à jour."
        Abort
      ${EndIf}
    ${EndIf}
  ${EndIf}
FunctionEnd

Function SkipUpdatePage
  ${If} $UpdatePid != ""
    Abort
  ${EndIf}
FunctionEnd

Function .onInstSuccess
  ${If} $UpdatePid != ""
    Exec '"$INSTDIR\3dxtrad.exe" --cleanup-update "$EXEPATH"'
  ${EndIf}
FunctionEnd

Section "Traducteur"
  SetShellVarContext current
  SetOutPath "$INSTDIR"
  ClearErrors
  File /r "${PAYLOAD_ROOT}\*"
  IfErrors install_failed
  WriteUninstaller "$INSTDIR\Desinstaller.exe"
  CreateShortcut "$SMPROGRAMS\3dxtrad.lnk" "$INSTDIR\3dxtrad.exe"
  CreateShortcut "$DESKTOP\3dxtrad.lnk" "$INSTDIR\3dxtrad.exe"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayName" "3dxtrad"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayVersion" "${APP_VERSION}"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "Publisher" "RommIA"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "UninstallString" '"$INSTDIR\Desinstaller.exe"'
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayIcon" "$INSTDIR\3dxtrad.exe"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoRepair" 1
  Return
  install_failed:
    SetErrorLevel 1
    MessageBox MB_OK|MB_ICONSTOP "L’installation de 3dxtrad a échoué. Vérifie que le traducteur est fermé et relance l’installateur."
    Abort
SectionEnd

Section "Uninstall"
  SetShellVarContext current
  Delete "$SMPROGRAMS\3dxtrad.lnk"
  Delete "$DESKTOP\3dxtrad.lnk"
  DeleteRegKey HKCU "${UNINSTALL_KEY}"
  RMDir /r "$INSTDIR\runtime"
  RMDir /r "$INSTDIR\Licences"
  Delete "$INSTDIR\Mode d'emploi.txt"
  Delete "$INSTDIR\3dxtrad.exe"
  Delete "$INSTDIR\vcruntime140.dll"
  Delete "$INSTDIR\Desinstaller.exe"
  RMDir "$INSTDIR"
SectionEnd
