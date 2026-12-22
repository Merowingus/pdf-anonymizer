@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title PDF Anonymizer - Setup
echo ========================================================================
echo  PDF Anonymizer - one-time setup
echo  Installs what is missing: Python, the PDF library, Tesseract OCR and
echo  English OCR language data.
echo  Needs internet. Windows may ask ONE time for permission (Tesseract).
echo  The tool itself goes only into the "app" folder.
echo ========================================================================
echo.

set "TESSFAIL="
set "LANGFAIL="

rem ---- 1. Python 3.10 or newer (install it if missing) ---------------------
call :find_python
if defined PY goto :have_python

echo  [1/5] Python 3.10 or newer not found - installing Python 3.12 ...
where winget >nul 2>&1
if not errorlevel 1 (
    echo        using winget ...
    winget install -e --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements
    call :find_python
)
if defined PY goto :python_installed

echo        downloading the installer from python.org ...
set "PYEXE=%TEMP%\python-3.12.8-amd64.exe"
curl.exe -L -f -s -S -o "%PYEXE%" "https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe"
if errorlevel 1 goto :python_manual
"%PYEXE%" /quiet InstallAllUsers=0 PrependPath=1 Include_test=0
call :find_python
if defined PY goto :python_installed
goto :python_manual

:python_manual
echo.
echo  Python could not be installed automatically.
echo  Please install it by hand:
echo    1. The download page will open now: https://www.python.org/downloads/
echo    2. Run the installer. On the first screen TICK "Add python.exe to PATH".
echo    3. When it is finished, double-click 1-SETUP-Windows.bat again.
echo.
start "" "https://www.python.org/downloads/"
pause
exit /b 1

:python_installed
echo        Python was installed.

:have_python
for /f "delims=" %%v in ('%PY% -c "import platform; print(platform.python_version())"') do set "PYVER=%%v"
echo  [1/5] Python %PYVER% found.

rem ---- 2. Private Python environment inside app\.venv ---------------------
if exist "app\.venv\Scripts\python.exe" (
    echo  [2/5] Private environment already exists - reusing it.
) else (
    echo  [2/5] Creating a private Python environment in app\.venv ...
    %PY% -m venv "app\.venv"
    if errorlevel 1 goto :fail
)

rem ---- 3. Install the PDF library ------------------------------------------
echo  [3/5] Installing the PDF library PyMuPDF - needs internet, about 1 minute ...
"app\.venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r "app\requirements.txt"
if errorlevel 1 goto :fail

rem ---- 4. Tesseract OCR (install it if missing) -----------------------------
call :find_tess
if defined TESS (
    echo  [4/5] Tesseract OCR found.
    goto :tess_done
)
echo  [4/5] Tesseract OCR not found - installing it ...
echo        Windows will ask for permission once: click Yes.
where winget >nul 2>&1
if not errorlevel 1 (
    echo        using winget ...
    winget install -e --id UB-Mannheim.TesseractOCR --silent --accept-package-agreements --accept-source-agreements
    call :find_tess
)
if defined TESS goto :tess_done

echo        downloading the installer from the Tesseract project ...
set "TESSEXE=%TEMP%\tesseract-ocr-w64-setup.exe"
curl.exe -L -f -s -S -o "%TESSEXE%" "https://github.com/tesseract-ocr/tesseract/releases/download/5.5.3/tesseract-ocr-w64-setup-5.5.3.20260724.exe"
if not errorlevel 1 (
    start /wait "" "%TESSEXE%" /S
    call :find_tess
)
if not defined TESS set "TESSFAIL=1"

:tess_done
if defined TESSFAIL echo        Tesseract could NOT be installed automatically.

rem ---- 5. OCR language data into app\tessdata -------------------------------
echo  [5/5] English OCR language data ...
where curl.exe >nul 2>&1
if errorlevel 1 (
    set "LANGFAIL=1"
    echo        curl.exe is missing - needs Windows 10 version 1803 or newer.
    goto :lang_done
)
if not exist "app\tessdata" mkdir "app\tessdata"
call :get_lang eng
:lang_done

echo.
"app\.venv\Scripts\python.exe" "app\launcher.py" check
echo.
if defined TESSFAIL goto :incomplete
if defined LANGFAIL goto :incomplete
echo  SETUP FINISHED.
echo  Next: double-click PDF-Anonymizer-Windows.bat to open the program.
echo.
pause
exit /b 0

:incomplete
echo  SETUP INCOMPLETE - scanned PDFs will NOT work yet.
if defined TESSFAIL (
    echo    Tesseract: install it by hand from https://github.com/UB-Mannheim/tesseract/wiki
    echo               ^(default options, keep English ticked^), then run this setup again.
)
if defined LANGFAIL (
    echo    Language data: check the internet connection and run this setup again.
)
echo.
pause
exit /b 1

:fail
echo.
echo  SETUP FAILED. Read the red/error lines above.
echo  Common causes: no internet connection, or a company firewall blocking pypi.org.
echo  See "START HERE.txt", section "If something goes wrong".
echo.
pause
exit /b 1

rem ======================= helper routines ==================================

:find_python
set "PY="
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if not errorlevel 1 set "PY=py -3"
if defined PY exit /b 0
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if not errorlevel 1 set "PY=python"
if defined PY exit /b 0
rem Fresh installs are not on PATH in this window yet: look in the usual places.
for %%V in (313 312 311 310) do call :try_python "%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe"
if defined PY exit /b 0
for %%V in (313 312 311 310) do call :try_python "%ProgramFiles%\Python%%V\python.exe"
exit /b 0

:try_python
if defined PY exit /b 0
if not exist %1 exit /b 0
%1 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if not errorlevel 1 set PY=%1
exit /b 0

:find_tess
set "TESS="
where tesseract >nul 2>&1
if not errorlevel 1 set "TESS=1"
if exist "%ProgramFiles%\Tesseract-OCR\tesseract.exe" set "TESS=1"
if exist "%ProgramFiles(x86)%\Tesseract-OCR\tesseract.exe" set "TESS=1"
if exist "%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe" set "TESS=1"
exit /b 0

:get_lang
if exist "app\tessdata\%1.traineddata" exit /b 0
echo        downloading language %1 ...
curl.exe -L -f -s -S -o "app\tessdata\%1.traineddata.part" "https://github.com/tesseract-ocr/tessdata_fast/raw/main/%1.traineddata"
if errorlevel 1 (
    del "app\tessdata\%1.traineddata.part" >nul 2>&1
    echo        FAILED to download language %1
    set "LANGFAIL=1"
    exit /b 1
)
move /y "app\tessdata\%1.traineddata.part" "app\tessdata\%1.traineddata" >nul
exit /b 0
