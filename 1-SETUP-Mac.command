#!/bin/bash
# PDF Anonymizer - one-time setup for Mac. Installs the tool into the "app" folder only.
cd "$(dirname "$0")" || exit 1
echo "========================================================================"
echo " PDF Anonymizer - one-time setup"
echo " This installs the tool into the \"app\" folder. Nothing else is changed."
echo "========================================================================"
echo

finish() { echo; read -n 1 -s -r -p " Press any key to close this window."; echo; exit "$1"; }

# ---- 1. Find Python 3.10 or newer ----------------------------------------
PY=""
for c in python3.14 python3.13 python3.12 python3.11 python3.10 python3 \
         /Library/Frameworks/Python.framework/Versions/Current/bin/python3 \
         /opt/homebrew/bin/python3 /usr/local/bin/python3; do
  if command -v "$c" >/dev/null 2>&1 && \
     "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1; then
    PY="$c"; break
  fi
done
if [ -z "$PY" ]; then
  echo " Python 3.10 or newer was NOT found on this Mac."
  echo
  echo " Please install it:"
  echo "   1. The download page will open now: https://www.python.org/downloads/"
  echo "   2. Download the macOS installer and run it (all default options)."
  echo "   3. When it is finished, double-click 1-SETUP-Mac.command again."
  open "https://www.python.org/downloads/" 2>/dev/null
  finish 1
fi
echo " [1/3] Python $("$PY" -c 'import platform; print(platform.python_version())') found ($PY)."

# ---- 2. Private Python environment inside app/.venv -----------------------
if [ -x "app/.venv/bin/python" ]; then
  echo " [2/3] Private environment already exists - reusing it."
else
  echo " [2/3] Creating a private Python environment in app/.venv ..."
  "$PY" -m venv "app/.venv" || { echo; echo " SETUP FAILED (could not create the environment)."; finish 1; }
fi

# ---- 3. Install the PDF library --------------------------------------------
echo " [3/3] Installing the PDF library PyMuPDF - needs internet, about 1 minute ..."
if ! "app/.venv/bin/python" -m pip install --disable-pip-version-check -q -r "app/requirements.txt"; then
  echo
  echo " SETUP FAILED. Read the error lines above."
  echo " Common causes: no internet connection, or a company firewall blocking pypi.org."
  echo " See \"START HERE.txt\", section \"If something goes wrong\"."
  finish 1
fi

# Make the run script double-clickable too (zip tools sometimes drop this flag).
chmod +x "2-RUN-Mac.command" 2>/dev/null

echo
"app/.venv/bin/python" "app/launcher.py" check
echo
echo " SETUP FINISHED."
echo " Next: put PDF files into the \"input\" folder and double-click 2-RUN-Mac.command"
finish 0
