@echo off
rem Werdens FTP als losse Windows-map bouwen (geen Python nodig voor de gebruiker).
rem Nodig: Python 3.9+ en pyinstaller  (pip install pyinstaller)
rem
rem   build_windows.bat
rem
rem Resultaat: dist\WerdensFTP\WerdensFTP.exe
setlocal
cd /d "%~dp0"

where python >nul 2>&1 || (echo [fout] Python niet gevonden. Installeer Python 3.9 of nieuwer. & exit /b 1)
python -c "import PyInstaller" >nul 2>&1 || (
  echo [info] PyInstaller installeren...
  python -m pip install --quiet --upgrade pyinstaller || exit /b 1
)

echo [info] Bouwen...
python -m PyInstaller --noconfirm --clean ^
  --name WerdensFTP ^
  --add-data "engine\web;engine\web" ^
  --hidden-import engine.zelfcert ^
  --hidden-import engine.zelfproef ^
  main.py || exit /b 1

echo.
echo [info] Zelfproef draaien op het gebouwde pakket...
"dist\WerdensFTP\WerdensFTP.exe" --selftest "dist\WerdensFTP\zelftest.txt"
if errorlevel 1 (
  echo [fout] De zelfproef mislukte. Zie dist\WerdensFTP\zelftest.txt
  type "dist\WerdensFTP\zelftest.txt"
  exit /b 1
)
type "dist\WerdensFTP\zelftest.txt"

copy /y "Start Werdens FTP.bat" "dist\WerdensFTP\" >nul
copy /y README.md "dist\WerdensFTP\" >nul
copy /y LICENSE "dist\WerdensFTP\" >nul

echo.
echo [klaar] dist\WerdensFTP\WerdensFTP.exe
endlocal
