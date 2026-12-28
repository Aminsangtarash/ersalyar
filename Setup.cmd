@echo off
setlocal EnableExtensions
rem Internal legacy installer. Prefer build_release.cmd for customer EXE. See devtools\installer\
cd /d "%~dp0"
title Eitaa Sender Desktop - Windows setup
set "GUI_MODE="
if /I "%~1"=="--gui" set "GUI_MODE=1"

echo Eitaa Sender Desktop - first-time setup and executable build (64-bit Windows)
echo.
echo This setup may install Python, Google Chrome, PySide6, Playwright and PyInstaller.
echo Downloads use WinGet and Python Package Index. No Chromium download is needed.
echo Existing Eitaa sessions will not be copied or exported.
echo.
set "APPDIR=%LOCALAPPDATA%\EitaaSenderDesktop"
set "BUILDDIR=%LOCALAPPDATA%\EitaaSenderDesktopBuild"
if not exist "%APPDIR%" mkdir "%APPDIR%"
if not exist "%BUILDDIR%" mkdir "%BUILDDIR%"
set "LOGFILE=%APPDIR%\setup.log"
set "PIP_NO_INPUT=1"
echo Installing prerequisites and building the executable automatically...
echo Installation log: %LOGFILE%
echo Please wait; the program opens automatically after successful setup.
call :INSTALL > "%LOGFILE%" 2>&1
set "RESULT=%ERRORLEVEL%"
if not "%RESULT%"=="0" (
    echo Setup failed. Opening the installation log...
    if not defined GUI_MODE start "" notepad.exe "%LOGFILE%"
    exit /b %RESULT%
)
echo Setup complete. Starting Eitaa Sender Desktop...
if not defined GUI_MODE start "" "%APPDIR%\bin\EitaaSenderDesktop.exe"
exit /b 0

:INSTALL
call :STAGE 1 "Checking Python"
set "PYEXE="
for /f "usebackq delims=" %%P in (`py -3 -c "import sys; print(sys.executable)" 2^>nul`) do set "PYEXE=%%P"
if not defined PYEXE for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do if not defined PYEXE if exist "%%D\python.exe" set "PYEXE=%%D\python.exe"
if not defined PYEXE if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PYEXE=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not defined PYEXE if exist "%ProgramFiles%\Python312\python.exe" set "PYEXE=%ProgramFiles%\Python312\python.exe"
if not defined PYEXE (
    echo Installing Python 3.12 using WinGet...
    where winget >nul 2>nul || goto :NOWINGET
    winget install --id Python.Python.3.12 --exact --accept-package-agreements --accept-source-agreements --silent --disable-interactivity
    if errorlevel 1 goto :FAIL
    if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PYEXE=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
    if exist "%ProgramFiles%\Python312\python.exe" set "PYEXE=%ProgramFiles%\Python312\python.exe"
)
if not defined PYEXE (
    echo Python installation could not be located. Close this window and run Setup.cmd again.
    goto :FAIL
)
"%PYEXE%" -c "import sys,struct; assert sys.version_info >= (3,10); assert struct.calcsize('P') == 8; print(sys.version)"
if errorlevel 1 goto :FAIL
call :STAGE 2 "Checking Google Chrome"
set "CHROME="
if exist "%ProgramFiles%\Google\Chrome\Application\chrome.exe" set "CHROME=1"
if exist "%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe" set "CHROME=1"
if exist "%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe" set "CHROME=1"
if not defined CHROME (
    echo Installing Google Chrome using WinGet...
    where winget >nul 2>nul || goto :NOWINGET
    winget install --id Google.Chrome --exact --accept-package-agreements --accept-source-agreements --silent --disable-interactivity
    if errorlevel 1 goto :FAIL
)
call :STAGE 3 "Creating isolated build environment"
echo Creating isolated build environment...
if not exist "%BUILDDIR%\venv\Scripts\python.exe" "%PYEXE%" -m venv "%BUILDDIR%\venv"
if errorlevel 1 goto :FAIL
set "VPY=%BUILDDIR%\venv\Scripts\python.exe"
call :STAGE 4 "Installing Python packages"
echo Installing required Python packages from PyPI...
"%VPY%" -m pip install --no-input --upgrade pip
if errorlevel 1 goto :FAIL
"%VPY%" -m pip install --no-input "playwright>=1.55,<2" "PySide6>=6.8,<7" "pyinstaller>=6.15,<7" "jdatetime>=5.0,<6" "openpyxl>=3.1,<4"
if errorlevel 1 goto :FAIL
call :STAGE 5 "Building desktop executable"
echo Building desktop executable for Windows...
"%VPY%" -m PyInstaller --noconfirm --clean --onefile --windowed --name EitaaSenderDesktop --collect-all playwright --collect-all jdatetime --icon "%~dp0app.ico" --add-data "%~dp0app.ico;." --add-data "%~dp0fonts;fonts" --distpath "%APPDIR%\bin" --workpath "%BUILDDIR%\work" --specpath "%BUILDDIR%" "%~dp0desktop.py"
if errorlevel 1 goto :FAIL
if not exist "%APPDIR%\bin\EitaaSenderDesktop.exe" goto :FAIL
call :STAGE 6 "Finalizing installation"
copy /y "%APPDIR%\bin\EitaaSenderDesktop.exe" "%~dp0EitaaSenderDesktop.exe" >nul
powershell.exe -NoProfile -Command "$d=[Environment]::GetFolderPath('Desktop'); $w=New-Object -ComObject WScript.Shell; $s=$w.CreateShortcut((Join-Path $d 'Eitaa Sender Desktop.lnk')); $s.TargetPath=(Join-Path $env:LOCALAPPDATA 'EitaaSenderDesktop\bin\EitaaSenderDesktop.exe'); $s.WorkingDirectory=(Join-Path $env:LOCALAPPDATA 'EitaaSenderDesktop\bin'); $s.Save()"
echo.
echo Setup complete. Executable installed in:
echo %APPDIR%\bin\EitaaSenderDesktop.exe
echo A copy is also stored in this setup folder.
call :STAGE 7 "Installation complete"
exit /b 0
:STAGE
echo [Stage %~1] %~2
if defined EITAA_SETUP_PROGRESS >>"%EITAA_SETUP_PROGRESS%" echo %~1
exit /b 0
:NOWINGET
echo WinGet is not available. Install Microsoft App Installer or install Python 3.12 and Chrome manually, then run Setup.cmd again.
goto :FAIL
:FAIL
echo.
echo Setup stopped. Review this log. No messages have been sent.
exit /b 1
