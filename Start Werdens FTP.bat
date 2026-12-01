@echo off
rem Start Werdens FTP. Het beheerdashboard opent vanzelf in de browser.
rem Dit venster moet openblijven zolang de server draait; sluiten = stoppen.
cd /d "%~dp0"
echo Werdens FTP start...
echo.
echo   Dashboard: er opent zo een browservenster
echo   Stoppen:   sluit dit venster, of druk op Ctrl+C
echo.
"WerdensFTP.exe" --map "%APPDATA%\WerdensFTP" %*
pause
