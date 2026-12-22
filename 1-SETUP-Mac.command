#!/bin/bash
# PDF Anonymizer - one-time setup for Mac.
# Installs what is missing: Python, the PDF library, Tesseract OCR and OCR language data.
cd "$(dirname "$0")" || exit 1
echo "========================================================================"
echo " PDF Anonymizer - one-time setup"
echo " Installs what is missing: Python, the PDF library, Tesseract OCR and"
echo " English OCR language data."
echo " Needs internet. The Mac may ask for your password (Homebrew)."
echo " The tool itself goes only into the \"app\" folder."
echo "========================================================================"
echo

finish() { echo; read -n 1 -s -r -p " Press any key to close this window."; echo; exit "$1"; }

export HOMEBREW_NO_ENV_HINTS=1

# ---- helpers ---------------------------------------------------------------
load_brew() {
  local b
  for b in /opt/homebrew/bin/brew /usr/local/bin/brew; do
    if [ -x "$b" ]; then eval "$("$b" shellenv)"; return 0; fi
  done
  command -v brew >/dev/null 2>&1
}

ensure_brew() {
  load_brew && return 0
  echo "       Homebrew (the Mac package installer) is needed. Installing it ..."
  echo "       It will ask for your Mac password and may install Apple command line tools first."
  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)" || return 1
  load_brew
}

find_python() {
  PY=""
  local c
  for c in python3.14 python3.13 python3.12 python3.11 python3.10 python3 \
           /Library/Frameworks/Python.framework/Versions/Current/bin/python3 \
           /opt/homebrew/bin/python3.12 /opt/homebrew/bin/python3 /usr/local/bin/python3.12 /usr/local/bin/python3; do
    if command -v "$c" >/dev/null 2>&1 && \
       "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1; then
      PY="$c"; return 0
    fi
  done
  return 1
}

find_tess() {
  command -v tesseract >/dev/null 2>&1 || [ -x /opt/homebrew/bin/tesseract ] || [ -x /usr/local/bin/tesseract ]
}

LANGFAIL=0
get_lang() {
  [ -s "app/tessdata/$1.traineddata" ] && return 0
  echo "       downloading language $1 ..."
  if curl -L -f -sS -o "app/tessdata/$1.traineddata.part" \
       "https://github.com/tesseract-ocr/tessdata_fast/raw/main/$1.traineddata"; then
    mv "app/tessdata/$1.traineddata.part" "app/tessdata/$1.traineddata"
  else
    rm -f "app/tessdata/$1.traineddata.part"
    echo "       FAILED to download language $1"
    LANGFAIL=1
  fi
}

# ---- 1. Python 3.10 or newer (install it if missing) ------------------------
if ! find_python; then
  echo " [1/5] Python 3.10 or newer not found - installing Python 3.12 ..."
  if ensure_brew && brew install python@3.12; then
    find_python
  fi
fi
if [ -z "$PY" ]; then
  echo
  echo " Python could not be installed automatically."
  echo " Please install it by hand:"
  echo "   1. The download page will open now: https://www.python.org/downloads/"
  echo "   2. Download the macOS installer and run it (all default options)."
  echo "   3. When it is finished, double-click 1-SETUP-Mac.command again."
  open "https://www.python.org/downloads/" 2>/dev/null
  finish 1
fi
echo " [1/5] Python $("$PY" -c 'import platform; print(platform.python_version())') found ($PY)."

# ---- 2. Private Python environment inside app/.venv -----------------------
if [ -x "app/.venv/bin/python" ]; then
  echo " [2/5] Private environment already exists - reusing it."
else
  echo " [2/5] Creating a private Python environment in app/.venv ..."
  "$PY" -m venv "app/.venv" || { echo; echo " SETUP FAILED (could not create the environment)."; finish 1; }
fi

# ---- 3. Install the PDF library --------------------------------------------
echo " [3/5] Installing the PDF library PyMuPDF - needs internet, about 1 minute ..."
if ! "app/.venv/bin/python" -m pip install --disable-pip-version-check -q -r "app/requirements.txt"; then
  echo
  echo " SETUP FAILED. Read the error lines above."
  echo " Common causes: no internet connection, or a company firewall blocking pypi.org."
  echo " See \"START HERE.txt\", section \"If something goes wrong\"."
  finish 1
fi

# ---- 4. Tesseract OCR (install it if missing) -------------------------------
TESSFAIL=0
if find_tess; then
  echo " [4/5] Tesseract OCR found."
else
  echo " [4/5] Tesseract OCR not found - installing it ..."
  if ensure_brew; then brew install tesseract; fi
  if ! find_tess; then
    TESSFAIL=1
    echo "       Tesseract could NOT be installed automatically."
  fi
fi

# ---- 5. OCR language data into app/tessdata -----------------------------------
echo " [5/5] English OCR language data ..."
mkdir -p "app/tessdata"
get_lang eng

# Make the run script double-clickable too (zip tools sometimes drop this flag).
chmod +x "2-RUN-Mac.command" 2>/dev/null

echo
"app/.venv/bin/python" "app/launcher.py" check
echo
if [ "$TESSFAIL" = 1 ] || [ "$LANGFAIL" = 1 ]; then
  echo " SETUP INCOMPLETE - scanned PDFs will NOT work yet."
  [ "$TESSFAIL" = 1 ] && echo "   Tesseract: install Homebrew from https://brew.sh, then run   brew install tesseract   and run this setup again."
  [ "$LANGFAIL" = 1 ] && echo "   Language data: check the internet connection and run this setup again."
  finish 1
fi
echo " SETUP FINISHED."
echo " Next: put PDF files into the \"input\" folder and double-click 2-RUN-Mac.command"
finish 0
