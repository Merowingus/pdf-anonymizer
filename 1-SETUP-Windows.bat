@echo off
setlocal
cd /d "%~dp0"
title PDF Anonymizer - Setup
echo ========================================================================
echo  PDF Anonymizer - one-time setup
echo  This installs the tool into the "app" folder. Nothing else is changed.
echo ========================================================================
echo.

rem ---- 1. Find Python 3.10 or newer --------------------------------------
set "PY="
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if not errorlevel 1 set "PY=py -3"
if defined PY goto :have_python
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if not errorlevel 1 set "PY=python"
if defined PY goto :have_python

echo  Python 3.10 or newer was NOT found on this computer.
echo.
echo  Please install it:
echo    1. The download page will open now: https://www.python.org/downloads/
echo    2. Run the installer. On the first screen TICK "Add python.exe to PATH".
echo    3. When it is finished, double-click 1-SETUP-Windows.bat again.
echo.
start "" "https://www.python.org/downloads/"
pause
exit /b 1

:have_python
for /f "delims=" %%v in ('%PY% -c "import platform; print(platform.python_version())"') do set "PYVER=%%v"
echo  [1/3] Python %PYVER% found.

rem ---- 2. Private Python environment inside app\.venv ---------------------
if exist "app\.venv\Scripts\python.exe" (
    echo  [2/3] Private environment already exists - reusing it.
) else (
    echo  [2/3] Creating a private Python environment in app\.venv ...
    %PY% -m venv "app\.venv"
    if errorlevel 1 goto :fail
)

rem ---- 3. Install the PDF library ------------------------------------------
echo  [3/3] Installing the PDF library PyMuPDF - needs internet, about 1 minute ...
"app\.venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r "app\requirements.txt"
if errorlevel 1 goto :fail

echo.
"app\.venv\Scripts\python.exe" "app\launcher.py" check
echo.
echo  SETUP FINISHED.
echo  Next: put PDF files into the "input" folder and double-click 2-RUN-Windows.bat
echo.
pause
exit /b 0

:fail
echo.
echo  SETUP FAILED. Read the red/error lines above.
echo  Common causes: no internet connection, or a company firewall blocking pypi.org.
echo  See "START HERE.txt", section "If something goes wrong".
echo.
pause
exit /b 1
