; Tiberius — установщик для Windows (собирается makensis на Linux или Windows: studio/setup/build.sh)
Unicode true
ManifestDPIAware true
SetCompressor /SOLID lzma
RequestExecutionLevel user

!define NAME "Tiberius"
!define VERSION "1.4.82"
!define UNKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\TiberiusStudio"
!ifndef PAYLOAD
  !define PAYLOAD "payload"
!endif

Name "${NAME}"
Caption "${NAME} — установка"
OutFile "Tiberius-Setup-${VERSION}.exe"
InstallDir "$LOCALAPPDATA\Programs\Tiberius"
InstallDirRegKey HKCU "${UNKEY}" "InstallLocation"
BrandingText "Tiberius · локальный ИИ"

VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "${NAME}"
VIAddVersionKey "FileDescription" "Установщик ${NAME}"
VIAddVersionKey "CompanyName" "Tiberius"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "Tiberius"

!include "MUI2.nsh"
SetFont "Segoe UI" 11
!define MUI_ICON "tiberius.ico"
!define MUI_UNICON "tiberius.ico"
!define MUI_WELCOMEFINISHPAGE_BITMAP "welcome.bmp"
!define MUI_UNWELCOMEFINISHPAGE_BITMAP "welcome.bmp"
!define MUI_HEADERIMAGE
!define MUI_HEADERIMAGE_RIGHT
!define MUI_HEADERIMAGE_BITMAP "header.bmp"
!define MUI_HEADERIMAGE_BITMAP_STRETCH "AspectFitHeight"
!define MUI_WELCOMEFINISHPAGE_BITMAP_STRETCH "AspectFitHeight"
!define MUI_BGCOLOR "111114"
!define MUI_TEXTCOLOR "ECE9E2"
!define MUI_ABORTWARNING
!define MUI_ABORTWARNING_TEXT "Прервать установку Tiberius?"

!define MUI_WELCOMEPAGE_TITLE "Tiberius"
!define MUI_WELCOMEPAGE_TEXT "Свой ИИ на этом компьютере: разговор, документы, картинки, фото и голос — без облака. Данные никуда не уходят.$\r$\n$\r$\nСейчас поставится Tiberius. Он подберёт модели под эту машину и с вашего разрешения установит всё сам."
!define MUI_PAGE_CUSTOMFUNCTION_SHOW WelcomeShow
!insertmacro MUI_PAGE_WELCOME
!define MUI_LICENSEPAGE_TEXT_TOP "Прочитайте, что делает программа и как устроены лицензии моделей."
!define MUI_LICENSEPAGE_BUTTON "Принимаю"
!insertmacro MUI_PAGE_LICENSE "license.txt"
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_TITLE "Tiberius установлен"
!define MUI_FINISHPAGE_TEXT_LARGE
!define MUI_FINISHPAGE_TEXT "Дальше откроется Tiberius: поставить его сюда или подключиться к Tiberius в сети студии.$\r$\n$\r$\nПозже — ярлык «Tiberius» на рабочем столе."
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_FUNCTION OpenWizard
!define MUI_FINISHPAGE_RUN_TEXT "Открыть Tiberius"
!define MUI_PAGE_CUSTOMFUNCTION_SHOW FinishShow
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "Russian"

Function WelcomeShow
  CreateFont $0 "Segoe UI Semibold" 20 600
  SendMessage $mui.WelcomePage.Title ${WM_SETFONT} $0 1
FunctionEnd

Function FinishShow
  CreateFont $0 "Segoe UI Semibold" 20 600
  SendMessage $mui.FinishPage.Title ${WM_SETFONT} $0 1
  ; галочка «Открыть мастер»: у темы Windows текст всегда тёмный — снимаю тему, чтобы взялся светлый цвет
  System::Call 'uxtheme::SetWindowTheme(p $mui.FinishPage.Run, w " ", w " ")'
  SetCtlColors $mui.FinishPage.Run ECE9E2 111114
FunctionEnd

Function OpenWizard
  Exec '"$INSTDIR\python\pythonw.exe" "$INSTDIR\app\studio\install_gui.py"'
FunctionEnd

Section "Tiberius" SecMain
  SectionIn RO
  SetOutPath "$INSTDIR"
  RMDir /r "$INSTDIR\app"
  File /r "${PAYLOAD}\*.*"
  File "tiberius.ico"
  WriteUninstaller "$INSTDIR\Удалить Tiberius.exe"
  ; ярлыки прошлых версий («Тиберий Студия»)
  Delete "$DESKTOP\Тиберий — установка и обслуживание.lnk"
  RMDir /r "$SMPROGRAMS\Тиберий"
  Delete "$INSTDIR\Удалить Тиберий Студию.exe"
  Delete "$DESKTOP\Tiberius — установка и обслуживание.lnk"
  Delete "$SMPROGRAMS\Tiberius\Tiberius — установка и обслуживание.lnk"
  Delete "$DESKTOP\Tiberius — менеджер.lnk"
  Delete "$SMPROGRAMS\Tiberius\Tiberius — менеджер.lnk"

  CreateDirectory "$SMPROGRAMS\Tiberius"
  CreateShortcut "$SMPROGRAMS\Tiberius\Tiberius.lnk" "$INSTDIR\python\pythonw.exe" '"$INSTDIR\app\studio\install_gui.py"' "$INSTDIR\tiberius.ico" 0 SW_SHOWNORMAL "" "Чат, сервер, нейросети, доступ"
  CreateShortcut "$SMPROGRAMS\Tiberius\Удалить Tiberius.lnk" "$INSTDIR\Удалить Tiberius.exe"
  CreateShortcut "$DESKTOP\Tiberius.lnk" "$INSTDIR\python\pythonw.exe" '"$INSTDIR\app\studio\install_gui.py"' "$INSTDIR\tiberius.ico" 0 SW_SHOWNORMAL "" "Чат, сервер, нейросети, доступ"

  WriteRegStr HKCU "${UNKEY}" "DisplayName" "${NAME}"
  WriteRegStr HKCU "${UNKEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNKEY}" "Publisher" "Tiberius"
  WriteRegStr HKCU "${UNKEY}" "DisplayIcon" "$INSTDIR\tiberius.ico"
  WriteRegStr HKCU "${UNKEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNKEY}" "UninstallString" '"$INSTDIR\Удалить Tiberius.exe"'
  WriteRegDWORD HKCU "${UNKEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNKEY}" "NoRepair" 1
SectionEnd

Section "Uninstall"
  Delete "$DESKTOP\Tiberius.lnk"
  Delete "$DESKTOP\Tiberius — менеджер.lnk"
  Delete "$DESKTOP\Tiberius — установка и обслуживание.lnk"
  RMDir /r "$SMPROGRAMS\Tiberius"
  RMDir /r "$INSTDIR\app"
  RMDir /r "$INSTDIR\python"
  Delete "$INSTDIR\tiberius.ico"
  Delete "$INSTDIR\Удалить Tiberius.exe"
  RMDir "$INSTDIR"
  DeleteRegKey HKCU "${UNKEY}"
SectionEnd
