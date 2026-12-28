@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title Eitaa Sender Desktop - release build (developer only)

set "ROOT=%~dp0"
set "VENV=%ROOT%build\venv"
set "DIST=%ROOT%dist"
set "WORK=%ROOT%build\pyinstaller-work"
set "SPEC=%ROOT%EitaaSenderDesktop.spec"

if not exist "%ROOT%build" mkdir "%ROOT%build"
if not exist "%DIST%" mkdir "%DIST%"
if not exist "%WORK%" mkdir "%WORK%"

set "PYEXE="
for /f "usebackq delims=" %%P in (`py -3 -c "import sys; print(sys.executable)" 2^>nul`) do set "PYEXE=%%P"
if not defined PYEXE (
    echo Python 3.10+ not found.
    exit /b 1
)

if not exist "%VENV%\Scripts\python.exe" (
    "%PYEXE%" -m venv "%VENV%"
    if errorlevel 1 exit /b 1
)

set "VPY=%VENV%\Scripts\python.exe"
"%VPY%" -m pip install --no-input --upgrade pip
if errorlevel 1 exit /b 1
"%VPY%" -m pip install --no-input "playwright>=1.55,<2" "PySide6>=6.8,<7" "pyinstaller>=6.15,<7" "PyJWT>=2.8,<3" "cryptography>=42,<45" "openpyxl>=3.1,<4" "jdatetime>=5.0,<6"
if errorlevel 1 exit /b 1

echo Building one-file executable...
"%VPY%" -m PyInstaller --noconfirm --clean --distpath "%DIST%" --workpath "%WORK%" "%SPEC%"
if errorlevel 1 exit /b 1

if not exist "%DIST%\EitaaSenderDesktop.exe" (
    echo Build failed: EitaaSenderDesktop.exe not found.
    exit /b 1
)

copy /y "%DIST%\EitaaSenderDesktop.exe" "%ROOT%EitaaSenderDesktop.exe" >nul

echo.
echo Release artifact: %DIST%\EitaaSenderDesktop.exe
echo Copy also at: %ROOT%EitaaSenderDesktop.exe
echo Ship to customers: EitaaSenderDesktop.exe + README_FA.txt only (no .py files).
exit /b 0