@echo off
setlocal
cd /d "%~dp0"
title PDF Anonymizer - Debug report
set "PYTHONUTF8=1"
if not exist "app\.venv\Scripts\python.exe" goto :nosetup
"app\.venv\Scripts\python.exe" "app\launcher.py" debug
echo.
pause
exit /b 0

:nosetup
echo  The tool is not installed yet.
echo  Double-click 1-SETUP-Windows.bat first, then run this again.
echo.
pause
exit /b 1
