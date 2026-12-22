@echo off
setlocal
cd /d "%~dp0"
if not exist "app\.venv\Scripts\pythonw.exe" goto :nosetup
start "" "app\.venv\Scripts\pythonw.exe" "app\gui.py"
exit /b 0

:nosetup
echo  The tool is not installed yet.
echo  Double-click 1-SETUP-Windows.bat first, then run this again.
echo.
pause
exit /b 1
